"""Mandatory HA write barrier for CM10 preview and local control.

Independent of demo/test-mode settings. Only the exact Nord Pool price-read
service may use POST. Other service calls are recorded locally, never sent.
Local inverter commands use a separate preview/execute Unix socket contract.
"""

import json
import math
import os
import threading
from time import monotonic
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from requests.exceptions import RequestException

from core.bess import time_utils
from core.bess.exceptions import SystemConfigurationError
from core.bess.ha_api_controller import HomeAssistantAPIController
from cm10.direct_solcast import DirectSolcast, SolarForecastUnavailable
from cm10.rs485_snapshot import DIRECT_KEYS, UNITS, SnapshotReader, TelemetryUnavailable
from cm10.extended_profile import EXTRA_UNITS
from cm10.local_control import LocalControlMixin
from cm10.rtu_rpc import CommandClient
from cm10.soc_filter import require_filtered_soc
from cm10.status_indicator import StatusIndicator
from cm10.idle_standby import IdleStandby

TOU_READ_KEYS = frozenset(f'tou_time_{i}_{field}' for i in range(1, 10)
                          for field in ('begin', 'end', 'mode', 'enabled'))
LOCAL_SENSOR_KEYS = DIRECT_KEYS | EXTRA_UNITS.keys() | TOU_READ_KEYS | {'battery_soc'}


def local_sensor_mapping():
    return {key: f"sensor.cm10_{key}" for key in sorted(LOCAL_SENSOR_KEYS)}


def configure_local_settings(store):
    """Replace imported HA bindings with the installed CM10 hardware profile."""
    data = dict(store.data)
    inverter = store.get_section("inverter")
    platform = "solax_modbus_growatt_min"
    if inverter.get("platform") != platform or inverter.get("control_mode", "tou") != "tou":
        raise ValueError("CM10 requires the verified Growatt RS485 profile")
    sensors = local_sensor_mapping()
    shared = {key: sensors.pop(key) for key in ("current_l1", "current_l2", "current_l3")}
    data.update(sensors={"platform": platform, platform: sensors, "shared": shared},
                inverter={"platform": platform, "control_mode": "tou"},
                energy_provider={"provider": "nordpool_official"}, growatt={})
    home = store.get_section("home")
    home.pop("managed_load_sensors", None)
    data["home"] = home
    battery = store.get_section("battery")
    battery.pop("temperature_derating", None)
    battery.pop("awake_modules_entity", None)
    data["battery"] = battery
    if data != store.data:
        store.save_all(data)


def _scrub(value):
    if isinstance(value, dict):
        return {k: ("<redacted>" if any(word in k.lower() for word in
                                      ("token", "password", "secret", "authorization", "api_key"))
                    else _scrub(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def allowed_shadow_request(method, path):
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.fragment or not path.startswith("/"):
        return False
    if method.lower() in ("get", "head", "options"):
        return True
    return (method.lower() == "post"
            and parsed.path == "/api/services/nordpool/get_prices_for_date"
            and parse_qs(parsed.query) == {"return_response": ["true"]})


class ShadowHomeAssistantController(LocalControlMixin, HomeAssistantAPIController):
    shadow_mode = True
    cm10_transport = True
    standalone = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._shadow_lock = threading.Lock()
        self._shadow_audit = Path(os.environ.get("BESS_SHADOW_AUDIT", "/data/cm10-shadow-intents.jsonl"))
        snapshot_path = os.environ.get("BESS_RS485_SNAPSHOT")
        self._rs485_reader = SnapshotReader(snapshot_path) if snapshot_path else None
        socket_path = os.environ.get('BESS_RS485_COMMAND_SOCKET')
        mode = os.environ.get('BESS_RS485_COMMAND_MODE','preview')
        if mode not in ('preview','execute'):
            raise ValueError('Invalid CM10 command mode')
        self._rtu_client = CommandClient(socket_path,mode) if socket_path else None
        if self._rtu_client and self._rs485_reader is None:
            raise ValueError('Local control requires direct fresh telemetry')
        self.shadow_mode = not (self._rtu_client and mode == 'execute')
        self._direct_price_sources = {}
        self._direct_solar = DirectSolcast() if self.standalone or os.environ.get("BESS_DIRECT_SOLCAST") == "1" else None
        self._saver_forecast = None
        self.idle_standby = (
            IdleStandby(self, "/data/cm10-idle-bdc.json")
            if os.environ.get("BESS_IDLE_BDC") == "1" and not self.shadow_mode else None
        )
        self.status_indicator = None
        if os.environ.get("BESS_STATUS_INDICATOR") == "1":
            boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            self.status_indicator = StatusIndicator(Path("/data/cm10-indicator.json"), boot_id)

    def get_method_sensor_info(self, method_name):
        if method_name == 'get_local_consumption_forecast':
            return {'method_name': method_name, 'name': 'Förbrukningsprognos · CM10',
                    'sensor_key': 'local_consumption_forecast', 'entity_id': None, 'status': 'ok'}
        if self._direct_solar is not None and method_name in ("get_solar_forecast", "get_solar_forecast_tomorrow"):
            return {"method_name": method_name, "name": "Solcast direkt",
                    "sensor_key": self.METHOD_SENSOR_MAP[method_name]["sensor_key"],
                    "entity_id": None, "status": "ok"}
        return super().get_method_sensor_info(method_name)

    def get_local_consumption_forecast(self, day=None):
        from cm10.consumption_forecast import read_day
        return read_day(day)

    def _local_solar_forecast(self, day):
        try:
            return self._direct_solar.day(day, time_utils.now()).quarterly_kwh
        except SolarForecastUnavailable as exc:
            raise SystemConfigurationError(component="Solcast", message=str(exc)) from exc

    def get_solar_forecast(self):
        if self._direct_solar is not None:
            return self._local_solar_forecast(time_utils.today())
        return super().get_solar_forecast()

    def get_solar_forecast_tomorrow(self):
        if self._direct_solar is not None:
            return self._local_solar_forecast(time_utils.today() + timedelta(days=1))
        return super().get_solar_forecast_tomorrow()

    def solar_forecast_status(self, now=None):
        return self._direct_solar.status(now) if self._direct_solar is not None else None

    def get_awake_module_count(self):
        if self._rs485_reader is None:
            return None
        try:
            return self._rs485_reader.read_extended()["extended"]["values"]["battery_awake_modules"]
        except TelemetryUnavailable:
            return None

    def battery_saver_active(self, day, modes):
        if not modes or any(mode != 'load_first' for mode in modes):
            return False
        telemetry = self.inverter_telemetry_status()
        values = telemetry.get('values', {})
        if (telemetry.get('soc_status') != 'held'
                or values.get('battery_charge_power') != 0
                or values.get('battery_discharge_power') != 0):
            return False

        now = monotonic()
        cached = self._saver_forecast
        if cached is not None and cached[0] == day and now - cached[1] < 300:
            return cached[2]
        active = self._small_solcast_day(day)
        self._saver_forecast = day, now, active
        return active

    def _small_solcast_day(self, day):
        if self._direct_solar is not None:
            try:
                forecast = self._direct_solar.day(day, time_utils.now())
                return forecast.complete and forecast.total_kwh < 3 and forecast.peak_kw < 1
            except SolarForecastUnavailable:
                return False
        total_entity = self.sensors.get('solar_forecast_today')
        suffix = '_forecast_today'
        if not total_entity or not total_entity.endswith(suffix):
            return False
        peak_entity = total_entity.removesuffix(suffix) + '_peak_forecast_today'
        try:
            total = self._api_request('get', '/api/states/' + total_entity, optional=True)
            attrs = total['attributes']
            if (attrs.get('unit_of_measurement') != 'kWh' or attrs.get('dataCorrect') is not True
                    or not any(row['period_start'][:10] == day.isoformat()
                               for row in attrs.get('detailedForecast', []))):
                return False
            production = float(total['state'])
            if not math.isfinite(production) or not 0 <= production < 3:
                return False
            peak = self._api_request('get', '/api/states/' + peak_entity, optional=True)
            return peak['attributes'].get('unit_of_measurement') == 'W' and 0 <= float(peak['state']) < 1000
        except (KeyError, TypeError, ValueError, RequestException):
            return False

    def create_cm10_price_source(self,area,currency):
        if not self.standalone and os.environ.get('BESS_DIRECT_NORDPOOL')!='1':
            return None
        from cm10.direct_nordpool import DirectNordpoolSource
        # BSM constructs its first source before applying persisted settings.
        # Read actual configured values rather than initial dataclass defaults.
        area=self._settings_store.get_section('electricity_price').get('area',area)
        currency=self._settings_store.get_section('home').get('currency',currency)
        key=(area,currency)
        if key not in self._direct_price_sources:
            self._direct_price_sources[key]=DirectNordpoolSource(
                area,currency,os.environ.get('BESS_NORDPOOL_CACHE_DIR','/data/nordpool'))
        return self._direct_price_sources[key]

    def electricity_price_status(self):
        if not self.standalone and os.environ.get('BESS_DIRECT_NORDPOOL')!='1':
            return {'source':'ha_nordpool','ha_dependency':True}
        price=self._settings_store.get_section('electricity_price')
        home=self._settings_store.get_section('home')
        return self.create_cm10_price_source(price.get('area'),home.get('currency')).status()

    def _record_local_intent(self, response, arguments):
        event = dict(response,timestamp=datetime.now(timezone.utc).isoformat(),
                     domain='cm10',service=response['operation'],arguments=_scrub(arguments))
        with self._shadow_lock:
            self._shadow_audit.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with open(self._shadow_audit,'a',encoding='utf-8',
                      opener=lambda path,flags:os.open(path,flags,0o600)) as stream:
                stream.write(json.dumps(event)+'\n')

    def rs485_history(self):
        if self._rs485_reader is None:
            return None
        path = Path(os.environ.get("BESS_RS485_SNAPSHOT", "/run/rs485/current.json"))
        try:
            return json.loads(path.with_name("history.json").read_text())
        except (OSError, ValueError):
            return None

    def inverter_telemetry_status(self):
        if self._rs485_reader is None:
            return {"source": "unavailable", "direct_keys": [], "soc_source": "cm10_filtered"}
        try:
            snapshot = (self._rs485_reader.read_extended() if self._rtu_client else self._rs485_reader.read())
            try:
                soc=require_filtered_soc(snapshot)
                soc_status=snapshot['soc_filter']['status']
            except ValueError:
                soc=None
                soc_status='unavailable'
            return {"source": "rs485", "status": "ok", "age_s": snapshot["age_s"],
                    "timestamp": snapshot["timestamp"], "sequence": snapshot["sequence"],
                    "read_only": True, "direct_keys": sorted(DIRECT_KEYS),
                    "soc_source": "cm10_filtered", "raw_soc_comparison": snapshot["values"]["battery_soc"],
                    "soc_status":soc_status,"soc_filter":snapshot.get('soc_filter'),
                    "extended_keys": sorted(EXTRA_UNITS) if self._rtu_client else [],
                    "tou_slots": len(snapshot.get('extended',{}).get('segments',[])),
                    "command_mode":self._rtu_client.mode if self._rtu_client else 'ha_audit',
                    "modbus_writes_enabled":not self.shadow_mode and snapshot.get('writes_armed') is True,
                    "values":dict({key:snapshot['values'][key] for key in DIRECT_KEYS},battery_soc=soc,
                                  **snapshot.get('extended',{}).get('values',{})),
                    "tou_segments":snapshot.get('extended',{}).get('segments',[])}
        except TelemetryUnavailable as exc:
            return {"source": "rs485", "status": "unavailable", "error": str(exc),
                    "read_only": True, "direct_keys": sorted(DIRECT_KEYS), "soc_source": "cm10_filtered", "soc_status":"unavailable"}

    def _api_request(self, method, path, *args, **kwargs):
        if ((self.standalone or os.environ.get('BESS_DIRECT_NORDPOOL')=='1') and method.lower()=='post'
                and urlsplit(path).path=='/api/services/nordpool/get_prices_for_date'):
            raise PermissionError('CM10 prices use direct Nord Pool; HA price requests are disabled')
        if not allowed_shadow_request(method, path):
            raise PermissionError("CM10 shadow mode blocks mutating HA requests")
        # Serve the current local snapshot through the shared sensor interface.
        if (method.lower()=='get' and urlsplit(path).path=='/api/states/'+str(self.sensors.get('battery_soc'))
                and self._rs485_reader is None):
            return {'entity_id':self.sensors.get('battery_soc'),'state':'unavailable',
                    'attributes':{'source':'cm10_rs485','error':'Local SOC reader is not configured'}}
        if self._rs485_reader is not None and method.lower() == "get":
            prefix = "/api/states/"
            parsed = urlsplit(path)
            if parsed.path.startswith(prefix):
                entity_id = parsed.path[len(prefix):]
                extra_keys = set(EXTRA_UNITS) if self._rtu_client else set()
                tou_keys = TOU_READ_KEYS if self._rtu_client else set()
                matches = [key for key in set(DIRECT_KEYS)|{'battery_soc'}|extra_keys|tou_keys if self.sensors.get(key) == entity_id]
                if matches:
                    key = matches[0]
                    try:
                        if (len(matches) != 1 or self._settings_store.get_section("inverter").get("platform") != "solax_modbus_growatt_min"):
                            raise TelemetryUnavailable("Direct telemetry requires the verified Growatt GEN4 profile")
                        snapshot = self._rs485_reader.read_extended() if self._rtu_client else self._rs485_reader.read()
                        if key=='battery_soc':
                            try:value=require_filtered_soc(snapshot)
                            except ValueError as error:raise TelemetryUnavailable(str(error)) from error
                        elif key in tou_keys:
                            parts = key.split('_')
                            segment = snapshot['extended']['segments'][int(parts[2])-1]
                            fields = {'begin':segment['start_time'],'end':segment['end_time'],
                                      'enabled':'Enabled' if segment['enabled'] else 'Disabled',
                                      'mode':segment['batt_mode'].replace('_',' ').title()}
                            value = fields[parts[3]]
                        else:
                            value = (snapshot['values'] if key in DIRECT_KEYS else snapshot['extended']['values'])[key]
                        if self.failure_tracker:
                            self.failure_tracker.dismiss_by_category("RS485_TELEMETRY")
                        return {"entity_id": entity_id, "state": str(value),
                                "last_updated": snapshot["timestamp"],
                                "attributes": {"unit_of_measurement": (UNITS|EXTRA_UNITS).get(key), "source": "cm10_rs485"}}
                    except TelemetryUnavailable as exc:
                        if self.failure_tracker:
                            self.failure_tracker.record_failure_once(
                                category="RS485_TELEMETRY", operation="Read inverter telemetry", error=exc)
                        return {"entity_id": entity_id, "state": "unavailable",
                                "attributes": {"unit_of_measurement": (UNITS|EXTRA_UNITS).get(key), "source": "cm10_rs485",
                                               "error": str(exc)}}
        if self.standalone:
            return None
        return super()._api_request(method, path, *args, **kwargs)

    def _service_call_with_retry(self, service_domain, service_name,
                                 operation=None, category=None,
                                 suppress_retry_warnings=False, **kwargs):
        if (service_domain, service_name) == ("nordpool", "get_prices_for_date"):
            if self.standalone or os.environ.get('BESS_DIRECT_NORDPOOL')=='1':
                raise PermissionError('CM10 prices use direct Nord Pool; no HA fallback')
            return super()._service_call_with_retry(
                service_domain, service_name, operation=operation, category=category,
                suppress_retry_warnings=suppress_retry_warnings, **kwargs)
        # Audit failure must fail the operation, not quietly permit a write.
        event = {"timestamp": datetime.now(timezone.utc).isoformat(),
                 "mode": "shadow", "sent": False, "domain": service_domain,
                 "service": service_name, "arguments": _scrub(kwargs)}
        with self._shadow_lock:
            self._shadow_audit.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with open(self._shadow_audit, "a", encoding="utf-8",
                      opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        return None


class CM10LocalController(ShadowHomeAssistantController):
    standalone = True

    def __init__(self, *, settings_store):
        super().__init__(ha_url=None, token=None, settings_store=settings_store)

    @property
    def sensors(self):
        return local_sensor_mapping()

    def get_device_maps(self, ttl_seconds=900):
        return {}, {}

    def is_load_forecast_learning(self):
        from cm10.load_forecast_status import LEARNING_STATUSES, read_status

        return read_status().get("status") in LEARNING_STATUSES
