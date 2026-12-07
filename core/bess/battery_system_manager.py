"""
Complete replacement for battery_system.py that preserves ALL functionality.

"""

import json
import logging
import math
import os
import traceback
from threading import Lock, Thread
from time import perf_counter
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any, ClassVar

import requests

from core.bess.solar_planning import build_solar_reserves

from . import time_utils
from .consumption_overlay import apply_overlay, period_starts_from
from .forecast_smoothing import smooth_consumption_day
from .daily_view_builder import DailyView, DailyViewBuilder
from .daily_view_store import DailyViewStore
from .dp_battery_algorithm import (
    OptimizationResult,
    optimize_battery_schedule,
    print_optimization_results,
)
from .dp_schedule import DPSchedule
from .entsoe_source import EntsoeSource
from .exceptions import (
    ConsumptionOverlayError,
    HAStatisticsUnavailableError,
    HistoricalDataUnavailableError,
    ManagedLoadsError,
    SystemConfigurationError,
)
from .execution_model import PlatformCapabilities, intra_period_discharge_gate
from .growatt_min_controller import GrowattMinController
from .growatt_sph_controller import GrowattSphController
from .ha_api_controller import HomeAssistantAPIController
from .ha_recorder_helper import get_power_sensor_data_batch
from .health_check import (
    resolve_component_device,
    run_system_health_checks,
)
from .health_recovery_tracker import HealthRecovery, HealthRecoveryTracker
from .historical_data_store import HistoricalDataStore
from .huawei_controller import HuaweiController
from .inverter_controller import InverterController
from .managed_loads import subtract_managed_loads
from .models import (
    ConsumptionBreakdown,
    DecisionData,
    EconomicData,
    EconomicSummary,
    PeriodData,
    apply_export_curtailment_to_period_data,
    infer_intent_from_flows,
)
from .octopus_energy_source import OctopusEnergySource
from .official_nordpool_source import OfficialNordpoolSource
from .power_monitor import HomePowerMonitor
from .prediction_snapshot import PredictionSnapshotStore, _period_data_from_dict
from .price_manager import HomeAssistantSource, PriceManager, PriceSource
from .runtime_failure_tracker import RuntimeFailureTracker
from .schedule_store import ScheduleStore
from .sensor_collector import SensorCollector
from .settings import (
    BatterySettings,
    HomeSettings,
    PriceSettings,
    TemperatureDeratingSettings,
)
from .solax_controller import SolaxController
from .solax_modbus_growatt_controller import SolaxModbusGrowattController
from .solis_modbus_controller import SolisModbusController
from .terminal_value import TerminalValueCurve, calculate_terminal_curve
from .time_utils import (
    format_period,
    get_period_count,
    period_index_to_timestamp,
)

logger = logging.getLogger(__name__)


class BatterySystemManager:
    """
    Complete replacement for the original BatterySystemManager.

    This implementation:
    - Preserves ALL original functionality
    - Maintains the exact same API and interface
    - Implements proper component separation
    - Fixes all broken functionality in minimal implementations
    - Can be used as a drop-in replacement
    """

    def __init__(
        self,
        controller: HomeAssistantAPIController | None = None,
        price_source: PriceSource | None = None,
        energy_provider_config: dict | None = None,
        addon_options: dict | None = None,
    ):
        """Initialize with same interface as original BatterySystemManager."""

        # Initialize settings (preserve original defaults)
        self._schedule_update_lock = Lock()
        self.optimizer_runner = None
        self.battery_settings = BatterySettings()
        self.home_settings = HomeSettings()
        self.price_settings = PriceSettings()
        self._energy_provider_config = energy_provider_config or {}

        # Initialize temperature derating (opt-in, disabled by default)
        self.temperature_derating = TemperatureDeratingSettings()
        self.temperature_derating.from_ha_config(addon_options or {})

        # Store controller reference
        self._controller = controller

        # Initialize core data stores with proper component separation
        self.historical_store = HistoricalDataStore(self.battery_settings)
        self.schedule_store = ScheduleStore()
        self.prediction_snapshot_store = PredictionSnapshotStore()
        self.daily_view_store = DailyViewStore()

        # Initialize specialized components
        self.sensor_collector = SensorCollector(controller, self.battery_settings)

        # Initialize view builder
        self.daily_view_builder = DailyViewBuilder(
            self.historical_store,
            self.schedule_store,
            self.battery_settings,
        )

        # Resolve initial inverter platform from config.
        # On a fresh install no inverter platform is configured yet — the
        # controller stays None until the user completes the setup wizard.
        self.inverter_platform: str | None = self._resolve_initial_platform(
            addon_options or {}
        )
        self.sensor_collector.comparison_auxiliary_in_load = (
            self.inverter_platform == "solax_modbus_growatt_min"
        )
        self.control_mode: str = self._resolve_control_mode(
            addon_options or {}, self.inverter_platform
        )
        self._inverter_controller: InverterController | None = (
            self._create_inverter_controller()
        )

        # Initialize price manager
        if not price_source:
            price_source = self._create_price_source(controller)

        self._price_manager = PriceManager(
            price_source=price_source,
            markup_rate=self.price_settings.markup_rate,
            vat_multiplier=self.price_settings.vat_multiplier,
            additional_costs=self.price_settings.additional_costs,
            tax_reduction=self.price_settings.tax_reduction,
            area=self.price_settings.area,
            spot_multiplier=self.price_settings.spot_multiplier,
            export_spot_multiplier=self.price_settings.export_spot_multiplier,
        )

        # Initialize monitors (created in start() if controller available)
        self._power_monitor = None

        # Current schedule tracking
        self._current_schedule = None
        self._initial_soc_pct = None  # SOC at midnight (%), set at period 0

        # Discharge inhibit tracking
        self._desired_discharge_rate: int = 0  # Rate from schedule before inhibit
        self._desired_grid_charge: bool = False  # grid_charge alongside the rate above
        self._desired_block_passive_charging: bool = False  # alongside the rate above
        self._desired_strategic_intent: str = ""  # alongside the rate above
        self._desired_charge_rate: int = (
            100  # GRID_CHARGING rate (#754) alongside the rate above
        )
        self._last_applied_discharge_rate: int = 0  # Last rate written to inverter

        # Export-limit curtailment state (#269) — tracks whether the hardware
        # is currently curtailed so release can fire even on a period whose
        # own plan doesn't call for export (see _apply_period_schedule).
        self._export_limit_curtailed: bool = False

        # Latest locally generated profile, retained for diagnostics.
        self._consumption_predictions: list[float] | None = None
        self._consumption_predictions_date: date | None = None
        self._consumption_predictions_strategy: str | None = None

        # Critical sensor failure tracking for graceful degradation
        self._critical_sensor_failures = []

        # Hardware write retry: when a write fails, force re-apply next cycle
        self._hardware_write_pending = False

        # Scheduler reference for one-shot retry jobs (set via set_scheduler)
        self._scheduler = None

        self._runtime_failure_tracker = RuntimeFailureTracker()
        self._health_recovery_tracker = HealthRecoveryTracker()

        # Historical-data-incomplete warning dismissal, keyed to the day and
        # the exact set of missing hours so a new gap (or the same gap
        # recurring on a later day) still surfaces the banner.
        self._dismissed_historical_warning_signature: (
            tuple[str, tuple[int, ...]] | None
        ) = None

        # Inject failure tracker into controller if available
        if self._controller:
            self._controller.failure_tracker = self._runtime_failure_tracker

        logger.debug("BatterySystemManager initialized")

    def set_scheduler(self, scheduler):
        """Set the APScheduler instance for one-shot retry jobs."""
        self._scheduler = scheduler

    @property
    def is_configured(self) -> bool:
        """True when the system has a valid inverter platform and can operate."""
        return self._inverter_controller is not None

    @property
    def controller(self) -> HomeAssistantAPIController:
        """Get the Home Assistant controller."""
        if self._controller is None:
            raise RuntimeError("Controller not initialized - system not started")
        return self._controller

    VALID_PLATFORMS: ClassVar[set[str]] = {
        "growatt_server_min",
        "growatt_server_sph",
        "solax_modbus_growatt_min",
        "solax_modbus_growatt_sph",
        "solax_modbus_native",
        "solis_modbus",
        "huawei_solar_luna2000",
    }

    @staticmethod
    def _resolve_initial_platform(options: dict) -> str | None:
        """Determine inverter platform from startup config.

        ``inverter.platform`` is the source of truth; installs predating it are
        rewritten by ``SettingsStore._migrate_schema()`` before this runs.
        Returns None on a fresh install.
        """
        platform = options.get("inverter", {}).get("platform")
        if not platform:
            logger.info(
                "No inverter platform configured — "
                "system will start in unconfigured mode"
            )
            return None

        assert platform in BatterySystemManager.VALID_PLATFORMS, (
            f"Unknown inverter platform '{platform}', "
            f"expected one of {sorted(BatterySystemManager.VALID_PLATFORMS)}"
        )
        return platform

    VALID_CONTROL_MODES: ClassVar[set[str]] = {"tou", "vpp"}

    @staticmethod
    def _resolve_control_mode(options: dict, platform: str | None) -> str:
        """Determine control_mode for solax_modbus_growatt_min/_sph platforms.

        GEN3 (solax_modbus_growatt_sph) has no working TOU path — it always
        runs "vpp" regardless of what's stored. GEN4 (solax_modbus_growatt_min)
        reads ``inverter.control_mode``, defaulting to "tou" (existing
        behaviour, unchanged for current installs). Other platforms don't use
        this setting at all; it's returned as "tou" but ignored by their
        controllers.
        """
        if platform == "solax_modbus_growatt_sph":
            return "vpp"
        mode = options.get("inverter", {}).get("control_mode", "tou")
        assert mode in BatterySystemManager.VALID_CONTROL_MODES, (
            f"Unknown control_mode '{mode}', "
            f"expected one of {sorted(BatterySystemManager.VALID_CONTROL_MODES)}"
        )
        return mode

    @property
    def _supports_charge_rate_control(self) -> bool:
        if not self._inverter_controller:
            return False
        return self._inverter_controller.supports_charge_rate_control

    @property
    def platform_capabilities(self) -> PlatformCapabilities:
        """What the active platform can express (Phase 4a, D2).

        The single place these facts are read off the controller, so the
        planner and the hardware-write path cannot answer the same question
        two different ways -- the drift shape #282/#497/#511/#537 are all
        instances of. Without a controller the defaults describe the
        TOU-register platform the DP has always assumed, which is what the
        pre-4a `discharge_resolution_kw=None` meant.
        """
        if self._inverter_controller is None:
            return PlatformCapabilities()
        return PlatformCapabilities.from_controller(
            self._inverter_controller, self.battery_settings
        )

    @property
    def export_curtailment_active(self) -> bool:
        """Whether export curtailment is actually in effect for planning.

        Capability-aware, not just the raw user setting (#459 review):
        planning for curtailment on a platform that can't actually do it
        makes outcomes worse than leaving the feature off (see
        optimize_battery_schedule's export_curtailment_active docstring).
        Entity misconfiguration on a supported platform is a separate,
        self-correcting case surfaced by the runtime failure banner in
        _apply_period_schedule, not checked here.
        """
        return (
            self.battery_settings.export_curtailment_enabled
            and self._inverter_controller is not None
            and self._inverter_controller.supports_export_limit_control
        )

    def _create_inverter_controller(self) -> InverterController | None:
        """Create an inverter controller for ``self.inverter_platform``.

        Returns None when no platform is configured (fresh install).
        """
        if not self.inverter_platform:
            return None

        if self.inverter_platform == "growatt_server_sph":
            return GrowattSphController(battery_settings=self.battery_settings)
        if self.inverter_platform == "solax_modbus_native":
            return SolaxController(battery_settings=self.battery_settings)
        if self.inverter_platform == "solis_modbus":
            return SolisModbusController(battery_settings=self.battery_settings)
        if self.inverter_platform == "huawei_solar_luna2000":
            return HuaweiController(battery_settings=self.battery_settings)
        if self.inverter_platform in (
            "solax_modbus_growatt_min",
            "solax_modbus_growatt_sph",
        ):
            return SolaxModbusGrowattController(
                battery_settings=self.battery_settings,
                control_mode=self.control_mode,
            )
        return GrowattMinController(battery_settings=self.battery_settings)

    def switch_inverter_platform(self, platform: str) -> None:
        """Switch the inverter controller to a different platform at runtime.

        Called when the user changes the inverter platform in Settings.
        Recreates the inverter controller if the platform actually changed.

        Args:
            platform: Target platform string (one of VALID_PLATFORMS)

        Raises:
            SystemConfigurationError: If platform is not a recognised value.
        """
        if platform not in self.VALID_PLATFORMS:
            raise SystemConfigurationError(
                message=f"Unknown inverter platform '{platform}', "
                f"expected one of {sorted(self.VALID_PLATFORMS)}"
            )

        if platform == self.inverter_platform:
            return

        logger.info(
            "Switching inverter platform: %s → %s",
            self.inverter_platform,
            platform,
        )

        if self._inverter_controller is not None:
            self._inverter_controller.leave_control_mode(self._controller)
        self.inverter_platform = platform
        self.sensor_collector.comparison_auxiliary_in_load = (
            platform == "solax_modbus_growatt_min"
        )
        self.control_mode = self._resolve_control_mode({}, platform)
        self._inverter_controller = self._create_inverter_controller()
        logger.info(
            "Inverter controller recreated: %s",
            type(self._inverter_controller).__name__,
        )

    def switch_control_mode(self, control_mode: str) -> None:
        """Switch control_mode (tou/vpp) for the current Growatt-modbus platform.

        Only meaningful for ``solax_modbus_growatt_min`` (GEN4) — GEN3
        (``solax_modbus_growatt_sph``) always runs "vpp" and rejects any
        other value, since it has no working TOU path.

        Args:
            control_mode: "tou" or "vpp"

        Raises:
            SystemConfigurationError: If control_mode is invalid, or the
                current platform doesn't use this setting.
        """
        if control_mode not in self.VALID_CONTROL_MODES:
            raise SystemConfigurationError(
                message=f"Unknown control_mode '{control_mode}', "
                f"expected one of {sorted(self.VALID_CONTROL_MODES)}"
            )
        if self.inverter_platform not in (
            "solax_modbus_growatt_min",
            "solax_modbus_growatt_sph",
        ):
            raise SystemConfigurationError(
                message=f"control_mode is not applicable to platform "
                f"'{self.inverter_platform}'"
            )
        if (
            self.inverter_platform == "solax_modbus_growatt_sph"
            and control_mode != "vpp"
        ):
            raise SystemConfigurationError(
                message="solax_modbus_growatt_sph (GEN3) has no working TOU "
                "path — control_mode must be 'vpp'"
            )

        if control_mode == self.control_mode:
            return

        logger.info(
            "Switching Growatt-modbus control_mode: %s -> %s",
            self.control_mode,
            control_mode,
        )
        self._inverter_controller.leave_control_mode(self._controller)
        self.control_mode = control_mode
        self._inverter_controller = self._create_inverter_controller()
        logger.info(
            "Inverter controller recreated: %s",
            type(self._inverter_controller).__name__,
        )

    def _create_price_source(self, controller) -> PriceSource:
        """Create the appropriate price source based on energy_provider config.

        Supports four price providers:
        - "nordpool_hacs": Custom Nordpool sensor component (HACS)
        - "nordpool_official": Official HA Nordpool integration via service calls
        - "octopus": Octopus Energy Agile tariff via HA event entities
        - "entsoe": ENTSO-e Transparency Platform sensor (e.g. Belpex)

        Args:
            controller: HomeAssistantAPIController instance

        Returns:
            Configured PriceSource instance
        """
        config = self._energy_provider_config
        if getattr(controller, "standalone", False) is True:
            return controller.create_cm10_price_source(
                area=self.price_settings.area, currency=self.home_settings.currency)
        provider = config["provider"]

        if provider == "octopus":
            octopus_config = config["octopus"]
            price_source = OctopusEnergySource(
                ha_controller=controller,
                import_today_entity=octopus_config["import_today_entity"],
                import_tomorrow_entity=octopus_config["import_tomorrow_entity"],
                export_today_entity=octopus_config["export_today_entity"],
                export_tomorrow_entity=octopus_config["export_tomorrow_entity"],
            )
            logger.info("Using Octopus Energy Agile tariff price source")
            return price_source

        if provider == "nordpool_official":
            if getattr(controller,'cm10_transport',False) is True:
                source=controller.create_cm10_price_source(
                    area=self.price_settings.area,currency=self.home_settings.currency)
                if source is not None:
                    logger.info('Using direct Nord Pool on CM10 (no HA price dependency)')
                    return source
            nordpool_official_config = config["nordpool_official"]
            config_entry_id = nordpool_official_config["config_entry_id"]
            price_source = OfficialNordpoolSource(
                controller,
                config_entry_id,
                vat_multiplier=self.price_settings.vat_multiplier,
                area=self.price_settings.area,
            )
            logger.info("Using official Home Assistant Nordpool integration")
            return price_source

        if provider == "nordpool_hacs":
            hacs_config = config["nordpool_hacs"]
            logger.info("Using HACS custom Nordpool sensor integration")
            return HomeAssistantSource(
                controller,
                vat_multiplier=self.price_settings.vat_multiplier,
                entity=hacs_config["entity"],
            )

        if provider == "entsoe":
            entsoe_config = config["entsoe"]
            logger.info("Using ENTSO-e Transparency Platform price source")
            return EntsoeSource(
                ha_controller=controller,
                entity=entsoe_config["entity"],
            )

        raise SystemConfigurationError(
            message=f"Unknown energy provider: {provider!r}. Must be 'nordpool_hacs', 'nordpool_official', 'octopus', or 'entsoe'."
        )

    def start(self, status_callback=None) -> None:
        """Start the system - preserves original functionality.

        On a fresh install where no inverter is configured the system starts
        in an unconfigured state.  The web UI is still reachable so the user
        can complete the setup wizard, which will call
        ``switch_inverter_platform()`` to finish initialization.

        Args:
            status_callback: Optional callable(str) invoked with a human-readable
                description before each startup step, for live UI progress.
        """

        def _status(msg: str) -> None:
            if status_callback:
                status_callback(msg)

        if not self.is_configured:
            logger.info(
                "System is unconfigured — skipping hardware initialization. "
                "Complete the setup wizard to begin operation."
            )
            return

        try:
            if self._controller:
                # Warm the price cache once, synchronously, before the first
                # optimization runs — the quarterly cycle reads cache-only and
                # never fetches on the scheduler thread (#709). The recurring
                # refresh is a dedicated scheduler job (app.py).
                _status("Fetching electricity prices...")
                self._price_manager.refresh_cache()

                # Initialize power monitor only when feature is enabled and
                # the platform has per-period charge rate control
                if (
                    self.home_settings.power_monitoring_enabled
                    and self._supports_charge_rate_control
                ):
                    self._power_monitor = HomePowerMonitor(
                        self._controller,
                        home_settings=self.home_settings,
                        battery_settings=self.battery_settings,
                    )

                # Run health check before we start using sensors
                _status("Checking sensor health...")
                self._run_health_check()

                # Initialize schedule from inverter before SOC sync so cached
                # periods are available (required for SPH write-back)
                _status("Reading inverter schedule...")
                self._initialize_tou_schedule_from_inverter()

                # Write initial hardware config (SOC limits, legacy slot cleanup, etc.)
                _status("Syncing battery limits...")
                try:
                    self._inverter_controller.initialize_hardware(self._controller)
                except Exception as e:
                    logger.warning(
                        "Could not complete hardware initialization at startup "
                        "(inverter may be temporarily unreachable): %s. "
                        "Inverter will retain its current settings. System startup will continue.",
                        e,
                    )

                # Initialize historical data - using improved sensor collector
                _status("Fetching historical data...")
                self._fetch_and_initialize_historical_data(
                    status_callback=status_callback
                )

                # Fetch predictions
                _status("Almost there — fetching predictions...")
                self._fetch_predictions()

            self.log_system_startup()
            logger.info("BatterySystemManager started successfully")

        except Exception as e:
            logger.error(f"Failed to start BatterySystemManager: {e}")
            raise

    def set_demo_mode(self, enabled: bool) -> None:
        """Switch between demo and live mode.

        Sets the HA controller's test mode flag. When going live, mirrors the
        startup sequence: read current inverter state first (required by some
        controllers before they can write SOC limits), then run hardware init.
        """
        if getattr(self._controller, 'cm10_transport', False) is True:
            raise PermissionError('Demoläge finns inte i CM10')
        self._controller.set_test_mode(enabled)
        if not enabled and self._inverter_controller is not None:
            try:
                self._initialize_tou_schedule_from_inverter()
                self._inverter_controller.initialize_hardware(self._controller)
            except Exception as e:
                logger.warning(
                    "Could not complete hardware initialization on transition to live "
                    "(inverter may be temporarily unreachable): %s. "
                    "Inverter will retain its current settings.",
                    e,
                )

    def reinitialize_historical_data(self) -> None:
        """Re-run the historical recorder backfill.

        Called after the setup wizard configures sensors so that today's
        history is available for the first optimization run.
        Re-resolves sensor entity IDs first (they were empty at startup
        before the wizard ran), then clears and refills the historical store.
        """
        logger.info("Re-initializing historical data after wizard setup")
        self.sensor_collector.re_resolve_sensors()
        self.historical_store.clear()
        self._fetch_and_initialize_historical_data()

    def update_battery_schedule(
        self, current_period: int, prepare_next_day: bool = False
    ) -> bool:
        """Serialize builds without blocking hardware jobs or queuing stale requests."""
        if not self._schedule_update_lock.acquire(blocking=False):
            logger.info("Schedule calculation already running; skipping overlapping request")
            return False
        try:
            run_date = time_utils.today()
            result = self._update_battery_schedule(current_period, prepare_next_day)
            if getattr(self._controller, "cm10_transport", False) is True:
                indicator = getattr(self._controller, "status_indicator", None)
                if indicator is not None and self.is_configured and time_utils.today() == run_date:
                    if (getattr(self._controller, "standalone", False) is True
                            and self._controller.is_load_forecast_learning()
                            and (prepare_next_day or self._self_consumption_applied)):
                        indicator.observe_schedule(run_date + timedelta(days=int(prepare_next_day)), True)
                        return result
                    if prepare_next_day and not self._price_manager.get_cached_tomorrow_prices():
                        return result
                    day = run_date + timedelta(days=int(prepare_next_day))
                    first_period = 0 if prepare_next_day else time_utils.period_index_in_day(time_utils.now())
                    covered = result or all(
                        self.schedule_store.get_period_data_at(time_utils.period_start(day, period)) is not None
                        for period in range(first_period, time_utils.get_period_count(day))
                    )
                    indicator.observe_schedule(day, covered)
            return result
        finally:
            self._schedule_update_lock.release()

    def _update_battery_schedule(self, current_period: int, prepare_next_day: bool = False) -> bool:
        """Main schedule update method for quarterly resolution."""
        self._self_consumption_applied = False
        if not self.is_configured:
            logger.warning(
                "update_battery_schedule called on unconfigured system — skipping"
            )
            return False

        # Input validation (no upper bound due to DST transitions)
        if current_period < 0:
            logger.error("Invalid period: %d (must be non-negative)", current_period)
            raise SystemConfigurationError(
                message=f"Invalid period: {current_period} (must be non-negative)"
            )

        if prepare_next_day:
            logger.info(
                "Preparing schedule for next day at period %d (%s)",
                current_period,
                format_period(current_period),
            )
        else:
            logger.info(
                "Updating battery schedule for period %d (%s)",
                current_period,
                format_period(current_period),
            )

        calculation_clock = time_utils.now()
        is_first_run = self._current_schedule is None
        schedule_updated = False

        try:
            # Handle special cases (midnight, next day prep)
            self._handle_special_cases(current_period, prepare_next_day, is_first_run)

            # Actuals collection must not depend on optimization or price availability.
            self._update_energy_data(current_period, is_first_run, prepare_next_day)

            if (getattr(self._controller, "standalone", False) is True
                    and self._controller.is_load_forecast_learning()):
                logger.info("Local load forecast is learning; using Load First for the current day")
                return False

            # Get price data
            prices, price_entries = self._get_price_data(prepare_next_day)
            if not prices:
                logger.warning("Schedule update aborted: No price data available")
                return False

            # Get current battery state
            current_soc = self._get_current_battery_soc()
            if current_soc is None:
                logger.error("Failed to get battery SOC")
                return False

            # Gather optimization data
            optimization_data_result = self._gather_optimization_data(
                current_period, current_soc, prepare_next_day, len(prices)
            )

            if optimization_data_result is None:
                logger.error("Failed to gather optimization data")
                return False

            optimization_period, optimization_data = optimization_data_result

            calculation_settings = repr((self.battery_settings, self.home_settings, self.price_settings))
            # Run optimization using DP algorithm
            optimization_result = self._run_optimization(
                optimization_period,
                optimization_data,
                prices,
                price_entries,
                prepare_next_day,
            )

            if optimization_result is None:
                logger.error("Failed to optimize battery schedule")
                return False

            if self.optimizer_runner is not None:
                finished = time_utils.now()
                if (
                    finished.date() != calculation_clock.date()
                    or time_utils.period_index_in_day(finished) != time_utils.period_index_in_day(calculation_clock)
                    or repr((self.battery_settings, self.home_settings, self.price_settings)) != calculation_settings
                ):
                    logger.warning("Discarding completed optimization: period or settings changed while calculating; existing schedule retained")
                    return False

            # Logging retains the horizon scope; the schedule has its own daily summary.
            full_horizon_summary = optimization_result.economic_summary

            # Create new schedule
            temp_schedule = self._create_updated_schedule(
                optimization_period,
                optimization_result,
                prices,
                optimization_data,
                is_first_run,
                prepare_next_day,
            )

            if temp_schedule is None:
                logger.error("Failed to create updated schedule")
                return False

            # Determine if we should apply the new schedule
            should_apply, reason = self._should_apply_schedule(
                is_first_run,
                current_period,
                prepare_next_day,
                optimization_period,
                temp_schedule,
            )

            # Apply schedule if needed
            if should_apply:
                self._apply_schedule(
                    current_period,
                    temp_schedule,
                    reason,
                    prepare_next_day,
                )
            else:
                # Update display data even when nothing changes on hardware.
                # Applied TOU/VPP state on self._inverter_controller is left
                # untouched — there's only ever one instance now (#369), so
                # there's nothing to carry forward or swap in. current_schedule
                # IS refreshed here (unlike TOU/VPP state) because
                # _apply_period_schedule reads current_schedule.actions for
                # every per-period hardware write, even on a not-apply cycle
                # where the DP re-optimized battery-action magnitudes without
                # changing which TOU/VPP mode is active.
                # Nothing in the plan changed, but the inverter may still have
                # lost a segment we programmed or restored one we did not
                # (issue #551). Since #554 the write path is skipped on cycles
                # like this one, so without re-asserting here nothing would
                # look at the inverter again until the plan itself changed.
                # A no-op on platforms that rewrite everything anyway, and a
                # no-op here too when the inverter already agrees.
                if self._controller is not None and not prepare_next_day:
                    try:
                        self._inverter_controller.reconcile_hardware(
                            self._controller, current_period
                        )
                    except Exception as e:
                        # Same handling as a failed apply: record it so the
                        # next cycle retries, and let the optimization stand —
                        # it needs no inverter at all.
                        self._hardware_write_pending = True
                        logger.error(
                            "Could not re-assert the schedule on the inverter: "
                            "%s — will retry next cycle",
                            e,
                        )

                self._current_schedule = temp_schedule
                self._inverter_controller.strategic_intents = (
                    temp_schedule.strategic_intents
                )
                self._inverter_controller.current_schedule = temp_schedule

            # Capture prediction snapshot after schedule is applied
            if not prepare_next_day:
                self._capture_prediction_snapshot(
                    optimization_period=optimization_period,
                    optimization_result=optimization_result,
                )

            # Apply current period settings
            if not prepare_next_day:
                self._apply_period_schedule(current_period)
                logger.info(
                    "Applied period settings for period %d (%s)",
                    current_period,
                    format_period(current_period),
                )

            # Log the applied schedule tables and the DP results table only
            # when the schedule actually changed. On quiet keep cycles both
            # are byte-identical to what was already logged, and re-dumping
            # them every 15 minutes is what grew the daily log to 2.3MB.
            if should_apply:
                # Reaching here means prices were non-empty (guarded above),
                # and prices are derived from price_entries — so it is safe.
                assert price_entries is not None
                remaining_entries = price_entries[optimization_period:]
                buy_prices, sell_prices = self._extract_buy_sell_prices(
                    remaining_entries
                )
                print_optimization_results(
                    optimization_result,
                    buy_prices,
                    sell_prices,
                    economic_summary=full_horizon_summary,
                )
                self.log_battery_schedule(current_period)

            schedule_updated = True
            return True

        except Exception as e:
            logger.error(f"Failed to update battery schedule: {e}")
            return False

        finally:
            if not prepare_next_day and not schedule_updated:
                self._apply_self_consumption(current_period)

    def _apply_self_consumption(self, period: int) -> None:
        """Release Growatt TOU to self-use after a failed schedule update."""
        standby = (getattr(self.controller, "idle_standby", None)
                   if getattr(self.controller, "cm10_transport", False) is True else None)
        if standby is not None:
            standby.wake()
        inverter = self._inverter_controller
        if (
            not isinstance(inverter, SolaxModbusGrowattController)
            or inverter.control_mode != "tou"
        ):
            return
        logger.warning(
            "No valid updated schedule: using Load First, TOU disabled, charge/discharge 100%"
        )
        self._current_schedule = None
        inverter.current_schedule = None
        inverter.strategic_intents = []
        try:
            inverter.sync_to_hardware(self.controller, period)
            discharge_rate = (
                0 if self.controller.get_discharge_inhibit_active() else 100
            )
            success, error = inverter.apply_period(
                self.controller,
                grid_charge=False,
                discharge_rate=discharge_rate,
                block_passive_charging=False,
                strategic_intent="SOLAR_STORAGE",
                at_reserve_floor=self._at_reserve_floor(),
                charge_rate=100,
            )
            if not success:
                raise RuntimeError(error)
            inverter.write_charge_rate_if_changed(self.controller, 100)
            self._desired_discharge_rate = 100
            self._desired_grid_charge = False
            self._desired_block_passive_charging = False
            self._desired_strategic_intent = "SOLAR_STORAGE"
            self._desired_charge_rate = 100
            self._last_applied_discharge_rate = discharge_rate
            self._self_consumption_applied = True
        except Exception as error:
            self._hardware_write_pending = True
            self._runtime_failure_tracker.record_failure(
                category="period_apply",
                operation="Could not activate Load First without a schedule",
                error=error,
            )
            logger.error("Self-consumption command failed: %s", error)

    def log_battery_schedule(self, current_period: int) -> None:
        """Log the current battery schedule."""
        if not self.is_configured:
            return
        if not self._current_schedule:
            logger.warning("No current schedule available for reporting")
            return

        # Log Growatt TOU schedule and detailed schedule
        self._inverter_controller.log_current_TOU_schedule(
            "=== GROWATT TOU SCHEDULE ==="
        )
        self._inverter_controller.log_detailed_schedule(
            "=== GROWATT DETAILED SCHEDULE ==="
        )

    def _capture_prediction_snapshot(
        self,
        optimization_period: int,
        optimization_result: OptimizationResult,
    ) -> None:
        """Capture snapshot of predictions and actuals using DailyView.

        Args:
            optimization_period: Period when optimization ran (0-95)
            optimization_result: Result from DP optimization
        """
        try:
            # Build daily view (merges actuals + predictions)
            daily_view = self.daily_view_builder.build_daily_view(
                optimization_period, self.export_curtailment_active
            )

            # Get current Growatt schedule
            growatt_schedule = self._inverter_controller.tou_intervals.copy()

            # Store snapshot
            self.prediction_snapshot_store.store_snapshot(
                snapshot_timestamp=time_utils.now(),
                optimization_period=optimization_period,
                daily_view=daily_view,
                growatt_schedule=growatt_schedule,
                consumption_strategy=optimization_result.input_data.get(
                    "consumption_strategy"
                ),
                predicted_daily_savings=daily_view.total_savings,
            )

            logger.debug(
                "Captured prediction snapshot at period %d with %d TOU intervals",
                optimization_period,
                len(growatt_schedule),
            )

        except Exception as e:
            logger.warning(f"Failed to capture prediction snapshot: {e}")

    def _initialize_tou_schedule_from_inverter(self) -> None:
        """Initialize schedule from current inverter settings."""
        try:
            logger.info("Reading current TOU schedule from inverter")

            if self._controller is None:
                logger.error(
                    "Controller is not available for reading inverter segments"
                )
                return

            current_hour = time_utils.now().hour
            self._inverter_controller.read_and_initialize_from_hardware(
                self._controller, current_hour
            )

        except Exception as e:
            logger.error(f"Failed to read current inverter schedule: {e}")

    def _load_historical_seed(self, current_period: int) -> bool:
        """Seed the historical store from BESS_HISTORICAL_SEED_FILE if set.

        Returns True if seeding succeeded and the recorder backfill should be skipped.
        """
        seed_file = os.environ.get("BESS_HISTORICAL_SEED_FILE", "")
        if not seed_file:
            return False

        try:
            with open(seed_file, encoding="utf-8") as f:
                periods: list = json.load(f)
        except Exception as e:
            logger.warning("Failed to load historical seed file '%s': %s", seed_file, e)
            return False

        loaded = 0
        for entry in periods:
            if entry is None:
                continue
            try:
                period_data = _period_data_from_dict(entry)
                if period_data.period < current_period:
                    self.historical_store.record_period(period_data.period, period_data)
                    loaded += 1
            except Exception as e:
                logger.warning("Skipping malformed seed period: %s", e)

        logger.info("Historical seed loaded: %d periods from '%s'", loaded, seed_file)
        return loaded > 0

    def _load_today_from_disk(self, current_period: int) -> None:
        """Seed historical_store from today's persisted DailyView, if any.

        Only periods marked data_source == "actual" are trusted as real
        recovered data. Periods the file marked "predicted" or "missing"
        (e.g. a period a scheduler tick never got around to recording, see
        issue #403) are deliberately left unseeded so the recorder backfill
        that runs after this can still attempt them.
        """
        view = self.daily_view_store.load_day(time_utils.today())
        if view is None:
            return

        seeded = 0
        for period_data in view.periods:
            if period_data.data_source != "actual":
                continue
            if not 0 <= period_data.period < current_period:
                continue
            try:
                self.historical_store.record_period(period_data.period, period_data)
                seeded += 1
            except ValueError as e:
                logger.warning(
                    "Could not seed period %d from disk: %s", period_data.period, e
                )

        if seeded:
            logger.info("Seeded %d period(s) from today's persisted file", seeded)

    def _fetch_and_initialize_historical_data(self, status_callback=None) -> None:
        """Fetch and initialize historical data using quarterly resolution."""
        try:
            now = time_utils.now()
            current_period = time_utils.period_index_in_day(now)

            logger.info(
                f"Fetching historical data - current period: {current_period} ({format_period(current_period)})"
            )

            if current_period > 0 and self._load_historical_seed(current_period):
                self.sensor_collector.warm_readings_cache()
                return

            if current_period > 0:
                self._load_today_from_disk(current_period)

            if current_period > 0:
                # Historical periods only need prices for today.
                try:
                    today_prices = self.price_manager.get_today_prices()
                except Exception as e:
                    logger.warning(f"Could not get prices for historical data: {e}")
                    today_prices = []

                # Collect quarterly data for all completed periods
                for period in range(0, current_period):
                    # Report progress at each hour boundary (every 4th period)
                    if status_callback and period % 4 == 0:
                        hour = period // 4
                        total_hours = current_period // 4
                        status_callback(
                            f"Fetching historical data ({hour}/{total_hours}h)..."
                        )
                    if self.historical_store.get_period(period) is not None:
                        continue
                    try:
                        # Collect cumulative sensor readings at period boundary (calculate deltas for energy flows)
                        period_energy_data = self.sensor_collector.collect_energy_data(
                            period
                        )

                        # Calculate economic data using pre-fetched prices
                        if period < len(today_prices):
                            buy_price = today_prices[period]["buyPrice"]
                            sell_price = today_prices[period]["sellPrice"]

                            # Use standard economic calculation from EconomicData
                            economic_data = EconomicData.from_energy_data(
                                energy_data=period_energy_data,
                                buy_price=buy_price,
                                sell_price=sell_price,
                                battery_cycle_cost=0.0,  # Actual financial reporting excludes wear.
                            )
                        else:
                            # Period beyond available prices
                            economic_data = EconomicData(
                                buy_price=0.0,
                                sell_price=0.0,
                                hourly_savings=0.0,
                                price_status="missing",
                            )

                        if economic_data.price_status == "known":
                            (
                                economic_data.electricity_unit_price,
                                economic_data.network_tax_unit_price,
                            ) = self.price_manager.import_price_components(buy_price)

                        # Store period data with both planned and observed intents
                        # Get DP-planned intent (authoritative) if available
                        planned_intent = self._get_planned_intent_for_period(period)
                        # Infer observed intent from actual flows
                        battery_power = period_energy_data.battery_net_change
                        observed = infer_intent_from_flows(
                            battery_power, period_energy_data
                        )

                        period_data = PeriodData(
                            period=period,  # For backward compatibility, still called 'hour'
                            energy=period_energy_data,
                            timestamp=time_utils.period_start(
                                time_utils.today(), period
                            ),
                            data_source="actual",
                            economic=economic_data,
                            decision=DecisionData(
                                strategic_intent=planned_intent or "IDLE",
                                observed_intent=observed,
                            ),
                        )
                        self.historical_store.record_period(period, period_data)

                        logger.debug(
                            f"Stored period {period} ({format_period(period)}): Solar={period_energy_data.solar_production:.3f} kWh, "
                            f"SOC={period_energy_data.battery_soe_start:.1f}%→{period_energy_data.battery_soe_end:.1f}%"
                        )

                    except HistoricalDataUnavailableError as e:
                        # Expected on a cold start before the recorder has
                        # history for this period (fresh install part-way
                        # through the day, or recorder retention shorter than
                        # the gap). The period stays predicted and fills in
                        # once data exists — not a warning-level event.
                        logger.debug(
                            f"No recorder history yet for period {period} "
                            f"({format_period(period)}): {e}"
                        )
                    except Exception as e:
                        logger.warning(
                            f"Failed to collect/store data for period {period} ({format_period(period)}): {e}"
                        )

                # Verify storage using period-based API
                completed_periods = [
                    p
                    for p in range(current_period)
                    if self.historical_store.get_period(p) is not None
                ]

                if completed_periods:
                    # Show the time range covered (start of first period to end of last period)
                    first_period = completed_periods[0]
                    last_period = completed_periods[-1]
                    # Last period END time is 15 minutes after its start
                    last_period_end = last_period + 1
                    logger.info(
                        f"Historical store now contains {len(completed_periods)} periods: "
                        f"{format_period(first_period)} to {format_period(last_period_end)}"
                    )
                else:
                    logger.info("No periods stored in historical store")
            else:
                logger.info("No completed periods, no historical data to fetch")

        except Exception as e:
            logger.error(f"Failed to initialize historical data: {e}")

    def _fetch_predictions(self) -> None:
        """Fetch the consumption forecast and store it.

        Solar has no cache to warm here — _gather_optimization_data fetches
        it live via controller.get_solar_forecast() on every quarterly run.
        """
        try:
            if self._controller is None:
                logger.warning("Cannot fetch predictions: controller is not available")
                return

            consumption_predictions = self._get_consumption_forecast()

            # Store the predictions (this was missing!)
            if consumption_predictions:
                self._consumption_predictions = consumption_predictions
                self._consumption_predictions_date = time_utils.today()
                self._consumption_predictions_strategy = (
                    self.home_settings.consumption_strategy
                )
                logger.debug(
                    "Fetched consumption predictions: %s",
                    [round(value, 1) for value in consumption_predictions],
                )
            else:
                logger.warning(
                    "Invalid consumption predictions format, keeping defaults"
                )

        except Exception as e:
            logger.warning(f"Failed to fetch predictions: {e}")

    def _get_consumption_forecast(self, target_date=None) -> list[float]:
        """Use only the locally generated, weather-aware forecast for this date."""
        if self.home_settings.consumption_strategy != 'weather_local':
            raise ValueError('Only the local weather forecast is supported')
        return self.controller.get_local_consumption_forecast(target_date or time_utils.today())

    def _handle_special_cases(
        self, period: int, prepare_next_day: bool, is_first_run: bool
    ) -> None:
        """Handle special cases like midnight transition."""
        if period == 0 and not prepare_next_day:
            # Actual midnight rollover (the 00:00 quarterly job) - clear
            # yesterday's actuals now that a new day has genuinely started.
            # This must NOT happen during the 23:55 prepare_next_day run
            # (see below): that fires 5 minutes before midnight, while today's
            # dashboard is still showing today, and clearing there wiped
            # today's real sensor data early (issue #380 follow-up).
            self.historical_store.clear()
            try:
                if self._controller is not None:
                    current_soc = self._controller.get_battery_soc()
                    self._initial_soc_pct = current_soc
                    logger.info(
                        f"Setting initial SOC for day: {self._initial_soc_pct}%"
                    )
                else:
                    logger.warning(
                        "Cannot get initial SOC: controller is not available"
                    )
            except Exception as e:
                logger.warning(f"Failed to get initial SOC: {e}")

        if prepare_next_day:
            # Today's file is already current — _persist_today_view() (called
            # from _update_energy_data on every tick, including this one) has
            # been keeping it up to date all day. Nothing to save here.
            logger.info("Preparing for next day - refreshing predictions")
            self.prediction_snapshot_store.clear()
            self._fetch_predictions()

    def _get_price_data(
        self, prepare_next_day: bool
    ) -> tuple[list[float] | None, list[dict[str, Any]] | None]:
        """Get price data in 15-minute (quarterly) resolution.

        All price sources return 92-100 quarterly periods per local day. Sources with
        coarser raw data (e.g. Octopus 30-min) expand internally.

        When prepare_next_day=False, attempts to extend today's prices with
        tomorrow's data for improved end-of-day optimization. The extended
        horizon is capped at two local calendar days.
        """
        # Cache-only reads: the quarterly cycle must never fetch prices on the
        # scheduler thread (#709). The cache is kept warm by the dedicated
        # refresh job (app.py) and the startup warm-up in start().
        try:
            if prepare_next_day:
                price_entries = self._price_manager.get_cached_tomorrow_prices()
                logger.info("Using cached tomorrow price data")
            else:
                price_entries = self._price_manager.get_cached_today_prices()

                # Extend with tomorrow's prices when available
                tomorrow_entries = self._price_manager.get_cached_tomorrow_prices()
                if tomorrow_entries:
                    price_entries = price_entries + tomorrow_entries
                    logger.info(
                        "Extended price horizon with %d tomorrow entries (total: %d)",
                        len(tomorrow_entries),
                        len(price_entries),
                    )

            if not price_entries:
                logger.warning("No prices available")
                return None, None

            # Two local calendar days can contain 188, 192 or 196 quarters.
            first_day = time_utils.today() + timedelta(days=int(prepare_next_day))
            max_periods = get_period_count(first_day) + get_period_count(
                first_day + timedelta(days=1)
            )
            if len(price_entries) > max_periods:
                price_entries = price_entries[:max_periods]
                logger.info(
                    "Capped price entries at %d periods (2 local days)", max_periods
                )

            prices = [entry["price"] for entry in price_entries]

            # Validate quarterly period count (handles DST: 92, 96, or 100)
            today_period_count = get_period_count(time_utils.today())
            if not prepare_next_day and len(prices) > today_period_count:
                logger.info(
                    "Extended horizon: %d periods (%d today + %d tomorrow)",
                    len(prices),
                    today_period_count,
                    len(prices) - today_period_count,
                )
            elif len(prices) == 92:
                logger.info(
                    "Detected DST spring forward transition (92 quarterly periods)"
                )
            elif len(prices) == 100:
                logger.info("Detected DST fall back transition (100 quarterly periods)")
            elif len(prices) != 96:
                logger.warning(f"Expected 96 quarterly prices but got {len(prices)}")

            return prices, price_entries

        except Exception as e:
            logger.error(f"Failed to fetch price data: {e}")
            return None, None

    def _update_energy_data(
        self, period: int, is_first_run: bool, prepare_next_day: bool
    ) -> None:
        """Track energy data collection with strategic intent."""
        logger.info(
            f"Period: {period} ({format_period(period)}), is_first_run: {is_first_run}, prepare_next_day: {prepare_next_day}"
        )

        if period > 0 and not prepare_next_day:
            prev_period = period - 1
            existing = self.historical_store.get_period(prev_period)
            if isinstance(existing, PeriodData) and existing.data_source == "actual":
                return
            logger.info(
                f"Collecting data for previous period: {prev_period} ({format_period(prev_period)})"
            )

            # Use sensor collector to get complete energy data with detailed flows.
            # Uses live sensors for current data; reconstructs from the HA
            # recorder during startup/restart backfill. Recorder reconstruction is an
            # optional enhancement (it only backfills the actuals/savings view) —
            # if it is unavailable we surface it and skip this period's actuals,
            # because the optimization itself runs on live SOC + the configured
            # forecast (see _gather_optimization_data, which falls back to
            # predictions for any period without recorded actuals).
            try:
                energy_data = self.sensor_collector.collect_energy_data(prev_period)

                logger.info(
                    f"Collected energy data for period {prev_period} ({format_period(prev_period)}) - "
                    f"Solar: {energy_data.solar_production:.3f} kWh, "
                    f"Load: {energy_data.home_consumption:.3f} kWh, "
                    f"SOC: {energy_data.battery_soe_start:.1f}% → {energy_data.battery_soe_end:.1f}%"
                )

                today_prices = self.price_manager.get_today_prices()
                if prev_period < len(today_prices):
                    buy_price = today_prices[prev_period]["buyPrice"]
                    sell_price = today_prices[prev_period]["sellPrice"]

                    # Calculate economic data from actual energy flows
                    economic_data = EconomicData.from_energy_data(
                        energy_data=energy_data,
                        buy_price=buy_price,
                        sell_price=sell_price,
                        battery_cycle_cost=0.0,  # Actual financial reporting excludes wear.
                    )
                else:
                    # Period beyond available prices
                    economic_data = EconomicData(
                        buy_price=0.0,
                        sell_price=0.0,
                        hourly_savings=0.0,
                        price_status="missing",
                    )

                if economic_data.price_status == "known":
                    (
                        economic_data.electricity_unit_price,
                        economic_data.network_tax_unit_price,
                    ) = self.price_manager.import_price_components(buy_price)

                # Store using period-based API with both planned and observed intents
                # Get DP-planned intent (authoritative) if available
                planned_intent = self._get_planned_intent_for_period(prev_period)
                # Infer observed intent from actual flows
                battery_power = energy_data.battery_net_change
                observed = infer_intent_from_flows(battery_power, energy_data)

                period_data = PeriodData(
                    period=prev_period,
                    energy=energy_data,
                    timestamp=time_utils.period_start(time_utils.today(), prev_period),
                    data_source="actual",
                    economic=economic_data,
                    decision=DecisionData(
                        strategic_intent=planned_intent or "IDLE",
                        observed_intent=observed,
                    ),
                )
                self.historical_store.record_period(prev_period, period_data)
                logger.info(
                    f"Recorded energy data for period {prev_period} ({format_period(prev_period)})"
                )

                # Verify storage
                stored_data = self.historical_store.get_period(prev_period)
                if stored_data:
                    logger.info(
                        f"Verified: Period {prev_period} stored with intent {stored_data.decision.strategic_intent}"
                    )
                else:
                    raise RuntimeError(
                        f"Failed to store energy data for period {prev_period}"
                    )
            except HistoricalDataUnavailableError as e:
                # Optional dependency: keep optimizing on live SOC + forecast.
                # The gap is already surfaced to the user by the dedicated
                # "Incomplete Historical Data" dashboard banner, so we do not
                # also raise a runtime-error alert here — that panel is reserved
                # for unexpected, actionable failures.
                logger.warning(
                    "Historical data unavailable for period %d (%s): %s — "
                    "skipping actuals, optimization continues",
                    prev_period,
                    format_period(prev_period),
                    e,
                )

        else:
            logger.info(
                f"Skipping data collection: is_first_run={is_first_run}, period={period}, prepare_next_day={prepare_next_day}"
            )

        # Log energy balance
        if not prepare_next_day:
            self._log_energy_balance()

        # Final check: what periods do we have stored?
        today_periods = self.historical_store.get_today_periods()
        completed_periods = [i for i, p in enumerate(today_periods) if p is not None]
        if completed_periods:
            first_period = completed_periods[0]
            last_period = completed_periods[-1]
            # Last period END time is 15 minutes after its start
            last_period_end = last_period + 1
            logger.info(
                f"Historical store: {len(completed_periods)} periods "
                f"({format_period(first_period)} to {format_period(last_period_end)})"
            )
        else:
            logger.info("Historical store: no periods stored yet")

        self._persist_today_view()

    def _get_planned_intent_for_period(self, period: int) -> str | None:
        """Get the DP-planned strategic intent for a period.

        First checks in-memory schedule store, then falls back to persisted intents
        (for restart recovery when schedule store is empty but disk has data).

        Args:
            period: Period index (0-95)

        Returns:
            Strategic intent string if available, None otherwise
        """
        # First try the in-memory schedule store, resolved by exact
        # timestamp (not positional index - optimization_period) so the
        # standalone next-day schedule (period_data[0] anchored to tomorrow
        # 00:00 despite optimization_period=0) is never misread as today's
        # period at the same positional index.
        target_timestamp = time_utils.period_index_to_timestamp(period)
        period_data = self.schedule_store.get_period_data_at(target_timestamp)
        if period_data is not None:
            return period_data.decision.strategic_intent

        # Fall back to persisted intents (loaded from disk on startup)
        return self.schedule_store.get_persisted_intent(period)

    def _get_current_battery_soc(self) -> float | None:
        """Get current battery SOC with validation."""
        try:
            if self._controller:
                soc = self._controller.get_battery_soc()
                if soc is not None and 0 <= soc <= 100:
                    return soc
                else:
                    logger.warning(f"Invalid SOC from controller: {soc}")

            # TODO: Remove this fallback - it appears to never be used in practice
            # If we reach here, the controller failed to provide valid SOC
            logger.warning(
                "Controller failed to provide valid SOC. This fallback code path "
                "should be investigated and potentially removed if never used."
            )
            return None  # Return None to indicate failure rather than using unreliable fallback

        except Exception as e:
            logger.error(f"Failed to get battery SOC: {e}")
            return None

    def _fetch_tomorrow_solar_forecast(self) -> list[float]:
        """Fetch tomorrow's solar forecast, falling back to zeros if unavailable."""
        try:
            return self.controller.get_solar_forecast_tomorrow()
        except SystemConfigurationError:
            tomorrow_date = time_utils.today() + timedelta(days=1)
            forecast = [0.0] * get_period_count(tomorrow_date)
            logger.warning(
                "Tomorrow's solar forecast unavailable (no solar sensor configured), using zeros"
            )
            return forecast

    def _gather_optimization_data(
        self, period: int, current_soc: float, prepare_next_day: bool, period_count: int
    ) -> tuple[int, dict[str, Any]] | None:
        """Always return full period data combining actuals + predictions with correct SOC progression.

        Args:
            period: Current period index
            current_soc: Current state of charge (%)
            prepare_next_day: Whether preparing for next day
            period_count: Number of periods in the day (handles DST: 92, 96, or 100)
        """

        if period < 0:
            logger.error(f"Invalid period: {period} (must be non-negative)")
            return None

        current_soe = current_soc / 100.0 * self.battery_settings.total_capacity

        forecast_day = time_utils.today() + timedelta(days=int(prepare_next_day))
        consumption_predictions = self._get_consumption_forecast(forecast_day)
        solar_predictions = time_utils.align_daily_profile(
            self._fetch_tomorrow_solar_forecast() if prepare_next_day else self.controller.get_solar_forecast(),
            forecast_day,
        )
        if period_count > len(consumption_predictions):
            following_day = forecast_day + timedelta(days=1)
            consumption_predictions += self._get_consumption_forecast(following_day)
            solar_predictions += time_utils.align_daily_profile(self._fetch_tomorrow_solar_forecast(), following_day)
        if len(consumption_predictions) < period_count:
            raise ValueError("Incomplete local consumption forecast for planning horizon")
        residual_consumption = list(consumption_predictions)

        # --- Home-load forecast split (issue #749) ---
        # residual is the forecast before Planned Consumption Changes (already
        # post Managed Loads); planned is the net the overlay applied for the
        # period (post-clamp); total is what the optimizer plans against. The
        # invariant residual + planned == total holds by construction, so the
        # dashboard can stack the two and land on the same curve it draws today.
        # residual_consumption was captured from the pre-overlay array, which is
        # always at least as long as this loop's bound.
        consumption_breakdown_full = [
            ConsumptionBreakdown(
                residual=residual_consumption[i],
                planned=consumption_predictions[i] - residual_consumption[i],
                total=consumption_predictions[i],
            )
            for i in range(min(period_count, len(consumption_predictions)))
        ]

        # --- Build data arrays ---
        consumption_data = [0.0] * period_count
        solar_data = [0.0] * period_count
        combined_soe = [0.0] * period_count
        combined_actions = [0.0] * period_count
        solar_charged = [0.0] * period_count

        if prepare_next_day:
            # Next-day plan: all periods are predictions (no actuals for tomorrow).
            # Seed from real current SOC — at 23:55, current SOC ≈ tomorrow's starting SOC.
            consumption_data = list(consumption_predictions[:period_count])
            solar_data = list(solar_predictions[:period_count])
            combined_soe = [current_soe] * period_count
            optimization_period = 0

        else:
            # Regular run: use actuals for past periods, predictions for current + future
            today_periods = self.historical_store.get_today_periods()
            completed_periods = [
                i for i, p in enumerate(today_periods) if p is not None
            ]

            # Track running SOC for proper SOE progression
            running_soe = current_soe

            for p in range(period_count):
                if p in completed_periods and p < period:
                    # Use actual data for past periods
                    event = self.historical_store.get_period(p)
                    if event:
                        consumption_data[p] = event.energy.home_consumption
                        solar_data[p] = event.energy.solar_production
                        combined_soe[p] = event.energy.battery_soe_end
                        combined_actions[p] = (
                            event.energy.battery_charged
                            - event.energy.battery_discharged
                        )
                        solar_charged[p] = min(
                            event.energy.battery_charged, event.energy.solar_production
                        )
                        # Update running SOE to the end state of this period
                        running_soe = combined_soe[p]
                    else:
                        # Fallback to predictions if event missing
                        consumption_data[p] = (
                            consumption_predictions[p]
                        )
                        solar_data[p] = (
                            solar_predictions[p] if p < len(solar_predictions) else 0.0
                        )
                        # Use the last known SOE for missing data
                        combined_soe[p] = running_soe
                else:
                    # Use predictions for current and future periods
                    consumption_data[p] = (
                        consumption_predictions[p]
                    )
                    solar_data[p] = (
                        solar_predictions[p] if p < len(solar_predictions) else 0.0
                    )

                    # Set correct SOE for optimization starting point
                    if p == period:
                        # This is the optimization starting period - use current SOE
                        combined_soe[p] = current_soe
                        running_soe = current_soe
                    else:
                        # For other future periods, use running SOE (will be updated by optimization)
                        combined_soe[p] = running_soe

            optimization_period = period

        # Ensure current period has correct SOE
        if not prepare_next_day:
            combined_soe[optimization_period] = current_soe

        optimization_data: dict[str, Any] = {
            "full_consumption": consumption_data,
            "full_consumption_breakdown": consumption_breakdown_full,
            "full_solar": solar_data,
            "combined_actions": combined_actions,
            "combined_soe": combined_soe,
            "solar_charged": solar_charged,
        }

        logger.debug(f"Optimization data prepared for period {optimization_period}")
        logger.debug(
            f"SOE progression check - Period {period-1}: {combined_soe[period-1]:.1f}, Period {period}: {combined_soe[period]:.1f}"
        )

        return optimization_period, optimization_data

    def _calculate_terminal_curve(
        self,
        buy_prices: list[float],
        cap_sell_prices: list[float],
        optimization_period: int,
        terminal_day: date | None = None,
    ) -> TerminalValueCurve | None:
        """Build the concave terminal row for the DP (#602).

        The economics live in `core/bess/terminal_value.py` so that production,
        the forecast-robustness harness and the pinned scenario corpus price the
        boundary identically -- see that module for the full rationale (#126,
        #244, #246, #345, #359, #422, #602). This method owns fetching the
        inputs and reporting the result; it does not own the economics.

        The knee needs next-day consumption and solar, which is why this takes
        forecasts where its predecessor took only prices. Both are already
        fetched for the optimization itself, so nothing new is polled.

        Consumption uses the exact date after the planning horizon. Solcast
        only supplies today and tomorrow, so tomorrow PV remains the proxy
        when the terminal boundary lies after a two-day horizon.

        Args:
            buy_prices: Full buy price array (from optimization_period onwards)
            optimization_period: Current optimization starting period

        Returns:
            The terminal curve, or None when no horizon remains to value.
        """
        # A horizon with no remaining periods is an expected state here (the
        # last optimization of the day), and there is nothing left to value.
        # The shared formula deliberately raises on empty input instead of
        # defaulting, so this case is owned here rather than there.
        if not buy_prices:
            return None

        planning_battery_settings = self.battery_settings
        terminal_consumption = self._get_consumption_forecast(terminal_day or time_utils.today()+timedelta(days=1))
        curve = calculate_terminal_curve(
            buy_prices,
            cap_sell_prices,
            terminal_consumption,
            self._fetch_tomorrow_solar_forecast(),
            planning_battery_settings,
        )

        logger.info(
            "Terminal curve: %.3f/kWh up to %.2f kWh, then %.3f/kWh "
            "(median_buy=%.3f, efficiency=%.2f)",
            curve.head_rate,
            curve.knee_kwh,
            curve.tail_rate,
            curve.head_rate / self.battery_settings.efficiency_discharge,
            self.battery_settings.efficiency_discharge,
        )
        return curve

    def _extract_buy_sell_prices(
        self, entries: list[dict[str, Any]]
    ) -> tuple[list[float], list[float]]:
        """Split pre-calculated price entries into buy and sell price lists.

        Mirrors the extraction inside ``_run_optimization`` so the apply path
        can reproduce the DP results table when the schedule changes.
        """
        return (
            [entry["buyPrice"] for entry in entries],
            [entry["sellPrice"] for entry in entries],
        )

    def _get_preceding_planned_run(self, timestamp: datetime) -> list:
        """Carry the already planned part of a run across quarterly replanning."""
        run = []
        intent = None
        for offset in range(1, 97):
            previous = self.schedule_store.get_period_data_at(
                time_utils.elapsed_add(timestamp, -timedelta(minutes=15 * offset))
            )
            if previous is None:
                break
            previous_intent = previous.decision.strategic_intent
            if previous_intent not in ("IDLE", "BATTERY_EXPORT"):
                break
            if intent is not None and previous_intent != intent:
                break
            intent = previous_intent
            run.append(previous)
            if intent == "IDLE" and len(run) >= 4:
                break
            if (
                intent == "BATTERY_EXPORT"
                and sum(p.energy.battery_to_grid for p in run) >= 0.5
            ):
                break
        return list(reversed(run))

    def _run_optimization(
        self,
        optimization_period: int,
        optimization_data: dict[str, Any],
        prices: list[float],
        price_entries: list[dict[str, Any]],
        prepare_next_day: bool,
    ) -> OptimizationResult | None:
        """Run optimization - now returns OptimizationResult directly."""

        logger.info(
            "OPTIMIZATION_INPUT %s",
            json.dumps(
                {
                    "optimization_period": optimization_period,
                    "prepare_next_day": prepare_next_day,
                    "consumption_strategy": self.home_settings.consumption_strategy,
                    "consumption_smoothing": "five_quarters_15_20_30_20_15",
                    "min_soc_pct": self.battery_settings.min_soc,
                    "max_soc_pct": self.battery_settings.max_soc,
                    "capacity_kwh": self.battery_settings.total_capacity,
                    "soe_kwh": optimization_data.get("combined_soe", [])[
                        optimization_period : optimization_period + 1
                    ],
                    "load_kwh": optimization_data.get("full_consumption", [])[
                        optimization_period:
                    ],
                    "solar_kwh": optimization_data.get("full_solar", [])[
                        optimization_period:
                    ],
                    "price_entries": price_entries[optimization_period:],
                },
                default=str,
            ),
        )
        try:
            current_soe = optimization_data["combined_soe"][optimization_period]

            # Calculate initial cost basis
            if prepare_next_day:
                initial_cost_basis = self.battery_settings.cycle_cost_per_kwh
            else:
                initial_cost_basis = self._calculate_initial_cost_basis(
                    optimization_period
                )

            # Get optimization portions (slice from current period)
            remaining_prices = prices[optimization_period:]
            remaining_consumption = optimization_data["full_consumption"][
                optimization_period:
            ]
            remaining_solar = optimization_data["full_solar"][optimization_period:]

            # Ensure array lengths match
            n_periods = len(remaining_prices)
            if len(remaining_consumption) != n_periods:
                if len(remaining_consumption) < n_periods:
                    remaining_consumption.extend(
                        [1.0] * (n_periods - len(remaining_consumption))
                    )
                else:
                    remaining_consumption = remaining_consumption[:n_periods]

            if len(remaining_solar) != n_periods:
                if len(remaining_solar) < n_periods:
                    remaining_solar.extend([0.0] * (n_periods - len(remaining_solar)))
                else:
                    remaining_solar = remaining_solar[:n_periods]

            logger.info(
                f"Running optimization for {n_periods} periods from {format_period(optimization_period)}"
            )

            # Get buy and sell prices from pre-calculated price entries
            # This preserves direct sell prices from sources like Octopus Energy
            remaining_entries = price_entries[optimization_period:]
            buy_prices, sell_prices = self._extract_buy_sell_prices(remaining_entries)

            # Scope the arbitrage-consistency cap to sell prices on the
            # terminal boundary's own calendar day (#422): on a 48h-extended
            # horizon, `sell_prices` above also carries today's still-
            # remaining periods, and a near-term peak there (an opportunity
            # the plan's own schedule is already consuming) must not inflate
            # the cap for a later, economically unrelated day's terminal
            # energy. Single-day horizons are unaffected -- the terminal day
            # is the only day present, so this is identical to sell_prices.
            # Still needed after #602: the cap governs the no-PV regime, which
            # is where the concave row's knee cannot bind.
            terminal_date = remaining_entries[-1]["timestamp"][:10]
            cap_sell_prices = [
                entry["sellPrice"]
                for entry in remaining_entries
                if entry["timestamp"][:10] == terminal_date
            ]

            # Terminal valuation for end-of-horizon energy.
            terminal_curve = self._calculate_terminal_curve(
                buy_prices, cap_sell_prices, optimization_period,
                terminal_day=date.fromisoformat(terminal_date)+timedelta(days=1),
            )

            max_charge_power_per_period = None

            # Hardware limits remain physical; solar reserves constrain candidates
            # in both DP passes without changing min_soc sent to the inverter.
            planning_battery_settings = replace(
                self.battery_settings,
                grid_charge_import_limit_kw=self.controller.get_peak_import_limit_kw(),
            )
            solar_reserves = build_solar_reserves(
                remaining_solar,
                remaining_consumption,
                [entry["timestamp"][:10] for entry in remaining_entries],
                planning_battery_settings,
                0.25,
                max_charge_power_per_period,
            )

            # Run DP optimization with strategic intent capture - returns OptimizationResult directly
            optimization_started = perf_counter()
            simple_policy = (
                self.inverter_platform == "solax_modbus_growatt_min"
                and self.control_mode == "tou"
                and self.platform_capabilities.discharge_rate_is_load_following
            )
            export_history = None
            if simple_policy and self.home_settings.currency == "SEK":
                # A standalone tomorrow plan has a projected starting SOC.
                # Its initial stock stays unknown until measured or simulated.
                export_history = [] if prepare_next_day else self._export_cost_history(optimization_period)
            result = (self.optimizer_runner or optimize_battery_schedule)(
                buy_price=buy_prices,
                sell_price=sell_prices,
                home_consumption=remaining_consumption,
                solar_production=remaining_solar,
                initial_soe=current_soe,
                battery_settings=planning_battery_settings,
                initial_cost_basis=initial_cost_basis,
                period_duration_hours=0.25,  # Always quarterly after normalization in _get_price_data
                terminal_curve=terminal_curve,
                currency=self.home_settings.currency,
                max_charge_power_per_period=max_charge_power_per_period,
                capabilities=self.platform_capabilities,
                export_curtailment_active=self.export_curtailment_active,
                home_settings=self.home_settings,
                solar_reserves=solar_reserves,
                apply_simple_schedule_policy=simple_policy,
                export_history=export_history,
                preceding_periods=(
                    self._get_preceding_planned_run(
                        time_utils.period_index_to_timestamp(optimization_period)
                    )
                    if not prepare_next_day
                    else None
                ),
            )
            logger.info("Optimizer completed: %d periods in %.3f seconds", n_periods, perf_counter() - optimization_started)

            if result.input_data.get("schedule_rejected"):
                diagnostics = result.input_data.get("rejection_diagnostics", {})
                summary = {k: v for k, v in diagnostics.items() if k != "periods"}
                summary.update(
                    {
                        "optimization_period": optimization_period,
                        "prepare_next_day": prepare_next_day,
                        "consumption_strategy": self.home_settings.consumption_strategy,
                    }
                )
                logger.warning(
                    "OPTIMIZATION_REJECTED %s", json.dumps(summary, default=str)
                )
                for item in diagnostics.get("periods", []):
                    index = item["relative_period"]
                    detail = dict(item, timestamp=remaining_entries[index]["timestamp"])
                    logger.info(
                        "OPTIMIZATION_REJECTED_PERIOD %s",
                        json.dumps(detail, default=str),
                    )
                logger.info(
                    "Using returned Load First schedule: cheaper over the complete horizon"
                )

            result.input_data["consumption_strategy"] = (
                self.home_settings.consumption_strategy
            )
            # Add timestamps to period data (algorithm is time-agnostic, operates on relative indices)
            self._add_timestamps_to_period_data(
                result, optimization_period, next_day=prepare_next_day
            )

            # Store full day data in result for UI
            result.input_data["full_home_consumption"] = optimization_data[
                "full_consumption"
            ]
            result.input_data["full_solar_production"] = optimization_data["full_solar"]

            return result

        except Exception as e:
            logger.exception(
                "OPTIMIZATION_FAILED period=%s next_day=%s strategy=%s error_type=%s error=%s",
                optimization_period,
                prepare_next_day,
                self.home_settings.consumption_strategy,
                type(e).__name__,
                e,
            )
            return None

    def _add_timestamps_to_period_data(
        self,
        result: OptimizationResult,
        optimization_period: int,
        next_day: bool = False,
    ) -> None:
        """
        Add timestamps and correct period indices in period data after optimization.

        The DP algorithm is time-agnostic and operates on relative period indices (0 to horizon-1).
        This method maps those relative indices to actual timestamps and period indices based on
        optimization_period.

        For next-day plans (prepare_next_day=True), pass timestamp_base=today_period_count so
        that timestamps land on tomorrow's date rather than today's (fixes issue #155).

        When next_day=True the period indices (0-95) refer to tomorrow, so we offset
        by today's period count before calling period_index_to_timestamp so that the
        returned timestamps carry tomorrow's date instead of today's.

        Args:
            result: OptimizationResult containing period_data with relative periods (0, 1, 2, ...) and None timestamps
            optimization_period: The actual period index where optimization started (0-95 for today, 96-191 for tomorrow, etc.)
            next_day: True when generating timestamps for the next-day schedule (prepare_next_day path)
        """
        # For next-day schedules, period 0 means tomorrow 00:00.  period_index_to_timestamp
        # anchors index 0 to today, so we shift by today's period count to land in tomorrow.
        timestamp_offset = get_period_count(time_utils.today()) if next_day else 0

        for i, period_data in enumerate(result.period_data):
            # Calculate actual period index (within the schedule's own day)
            actual_period = optimization_period + i

            # Convert period index to timezone-aware timestamp using DST-safe utility.
            # Add timestamp_offset so next-day periods resolve to tomorrow's date.
            timestamp = period_index_to_timestamp(actual_period + timestamp_offset)

            # Update the period_data with correct period index and timestamp (dataclass is mutable)
            period_data.period = actual_period
            period_data.timestamp = timestamp

    def _create_updated_schedule(
        self,
        optimization_period: int,
        result: OptimizationResult,
        prices: list[float],
        optimization_data: dict[str, Any],
        is_first_run: bool,
        prepare_next_day: bool,
    ) -> DPSchedule | None:
        """Create updated schedule from OptimizationResult with strategic intents and CORRECT SOC mapping."""

        try:
            result = deepcopy(result)
            day_summary = result.economic_summary
            daily_consumption = optimization_data["full_consumption"]
            logger.info("=== SCHEDULE CREATION DEBUG START ===")
            logger.info(
                f"optimization_period: {optimization_period} ({format_period(optimization_period)}), prepare_next_day: {prepare_next_day}"
            )

            # Extract PeriodData (actually period data) directly from OptimizationResult
            period_data_list = result.period_data

            # Start with the optimization_data SOE values (which have correct progression)
            combined_soe = optimization_data["combined_soe"].copy()
            combined_actions = optimization_data["combined_actions"].copy()
            solar_charged = optimization_data["solar_charged"].copy()

            logger.info(
                f"Initial SOE from optimization_data: {combined_soe[optimization_period:optimization_period+3]}"
            )

            # Only update the periods that were actually optimized
            logger.info(
                f"Got {len(period_data_list)} period data objects from optimization"
            )

            # Use actual array length for DST safety (92/96/100 periods)
            num_periods = len(combined_soe)
            breakdown_full = optimization_data.get("full_consumption_breakdown") or []
            for i, period_data in enumerate(period_data_list):
                target_period = optimization_period + i
                if target_period < num_periods:
                    logger.debug(
                        f"  Mapping period data index {i} (action={period_data.decision.battery_action:.1f}) to period {target_period}"
                    )
                    combined_actions[target_period] = (
                        period_data.decision.battery_action or 0.0
                    )
                    # Store the SOE directly (it's already in the correct format from period data)
                    combined_soe[target_period] = period_data.energy.battery_soe_end
                    # Carry the home-load split (#749) onto the PeriodData that
                    # schedule_store persists and the daily view reads back.
                    if target_period < len(breakdown_full):
                        period_data.consumption_breakdown = breakdown_full[
                            target_period
                        ]

            # Log the corrected SOE progression
            logger.info("CORRECTED SOE progression:")
            for p in range(
                max(0, optimization_period - 1),
                min(num_periods, optimization_period + 4),
            ):
                soc_percent = (
                    combined_soe[p] / self.battery_settings.total_capacity
                ) * 100
                action = combined_actions[p]
                logger.info(
                    f"  Period {p}: SOE={combined_soe[p]:.1f}kWh ({soc_percent:.1f}%), Action={action:.1f}kW"
                )

            # Create strategic intents array from OptimizationResult
            # DP intents are authoritative - do NOT override with inferred intents from historical data
            # (that causes feedback loop: export → inferred BATTERY_EXPORT → grid_first mode → more export)
            #
            # IMPORTANT: Preserve previous strategic intents for past periods (0 to optimization_period-1)
            # to avoid the "majority IDLE" bug where updating at :45 (period 3 of an hour) causes
            # periods 0,1,2 to default to IDLE, flipping the hourly intent and dropping TOU coverage.
            if (
                self._inverter_controller.strategic_intents
                and len(self._inverter_controller.strategic_intents)
                >= optimization_period
            ):
                # Preserve previous intents for past periods
                full_day_strategic_intents = (
                    self._inverter_controller.strategic_intents.copy()
                )
                logger.debug(
                    f"Preserving {optimization_period} past strategic intents from previous schedule"
                )
            else:
                # First run of the day or no previous schedule - initialize to IDLE
                # Use get_period_count() to handle DST (92/96/100 periods)
                today = time_utils.today()
                num_periods = get_period_count(today)
                full_day_strategic_intents = ["IDLE"] * num_periods
                logger.debug(
                    f"No previous strategic intents available, initializing {num_periods} periods to IDLE"
                )

            # Fill in optimized periods from the new optimization result.
            # Unlike full_day_strategic_intents (which carries forward real
            # values for already-elapsed periods too, see above),
            # full_day_period_data has no equivalent "previous" source to
            # carry forward, so pre-optimization-period entries stay None
            # -- the two lists are the same length but not both fully
            # populated at the same indices. A future consumer zipping them
            # together must treat None as "no data for this period."
            full_day_period_data: list = [None] * len(full_day_strategic_intents)
            for i, period_data in enumerate(period_data_list):
                target_period = optimization_period + i
                if target_period < len(full_day_strategic_intents):
                    full_day_strategic_intents[target_period] = (
                        period_data.decision.strategic_intent
                    )
                    full_day_period_data[target_period] = period_data

            # Store this run's actual starting SOE (kWh) in OptimizationResult.
            # Must always reflect what the DP started this specific run from,
            # not the day's midnight SOC - see issue #292.
            if period_data_list:
                result.input_data["initial_soe"] = period_data_list[
                    0
                ].energy.battery_soe_start

            # Separately record the midnight SOE (kWh), distinct from this
            # run's starting SOE above, for debug-export/chart-anchoring use.
            total_cap = self.battery_settings.total_capacity
            if self._initial_soc_pct is not None:
                result.input_data["day_start_soe"] = (
                    self._initial_soc_pct / 100.0 * total_cap
                )

            # Store in schedule store - now using OptimizationResult directly
            self.schedule_store.store_schedule(
                optimization_result=result,
                optimization_period=optimization_period,
            )

            # Truncate all arrays to today's period count before creating DPSchedule.
            # The optimizer may have used an extended horizon (up to 192 periods) to make
            # better decisions for today, but DPSchedule and InverterController are
            # day-centric and the Growatt inverter has no date awareness in TOU segments.
            if not prepare_next_day:
                today_period_count = get_period_count(time_utils.today())
                if len(combined_soe) > today_period_count:
                    logger.info(
                        "Truncating schedule arrays from %d to %d periods (today only)",
                        len(combined_soe),
                        today_period_count,
                    )
                    combined_soe = combined_soe[:today_period_count]
                    combined_actions = combined_actions[:today_period_count]
                    solar_charged = solar_charged[:today_period_count]
                    prices = prices[:today_period_count]
                    daily_consumption = daily_consumption[:today_period_count]

            # Recalculate EconomicSummary scoped to today only.
            # The DP algorithm computes economic_summary over the full extended horizon
            # (up to 192 periods), which inflates profitability gate and prediction snapshots.
            if not prepare_next_day:
                today_period_count = get_period_count(time_utils.today())
                today_result_count = today_period_count - optimization_period
                today_result_periods = period_data_list[:today_result_count]
                today_base_cost = sum(
                    pd.economic.grid_only_cost for pd in today_result_periods
                )
                # Reported cost must reflect what will actually happen at
                # runtime, not the honest physics-only price PeriodData
                # itself keeps (#502) -- see the matching comment in
                # dp_battery_algorithm.py's own battery_solar_cost
                # aggregation for why the raw period_data_list stays
                # untouched. today_solar_only_cost must come from the SAME
                # curtailment-adjusted copies as today_optimized_cost, not
                # the honest periods, or the battery-vs-solar-only savings
                # subtraction below mixes a curtailed total against an
                # uncurtailed baseline (code review finding).
                today_curtailment_adjusted_periods = [
                    apply_export_curtailment_to_period_data(
                        pd,
                        self.export_curtailment_active,
                        self.battery_settings.export_curtailment_price_floor,
                    )
                    for pd in today_result_periods
                ]
                today_solar_only_cost = sum(
                    pd.economic.solar_only_cost
                    for pd in today_curtailment_adjusted_periods
                )
                today_optimized_cost = sum(
                    pd.economic.hourly_cost for pd in today_curtailment_adjusted_periods
                )
                today_charged = sum(
                    pd.energy.battery_charged for pd in today_result_periods
                )
                today_discharged = sum(
                    pd.energy.battery_discharged for pd in today_result_periods
                )
                today_savings = today_base_cost - today_optimized_cost
                today_solar_savings = today_solar_only_cost - today_optimized_cost

                day_summary = EconomicSummary(
                    grid_only_cost=today_base_cost,
                    solar_only_cost=today_solar_only_cost,
                    battery_solar_cost=today_optimized_cost,
                    grid_to_solar_savings=today_base_cost - today_solar_only_cost,
                    grid_to_battery_solar_savings=today_savings,
                    solar_to_battery_solar_savings=today_solar_savings,
                    grid_to_battery_solar_savings_pct=(
                        (today_savings / today_base_cost) * 100
                        if today_base_cost > 0
                        else 0
                    ),
                    total_charged=today_charged,
                    total_discharged=today_discharged,
                )

            # Create DPSchedule with corrected SOE and strategic intents
            # Convert EconomicSummary to dict for DPSchedule
            if day_summary is None:
                raise ValueError(
                    "OptimizationResult missing economic_summary - algorithm should always provide this"
                )

            summary_dict = {
                "grid_only_cost": day_summary.grid_only_cost,
                "solar_only_cost": day_summary.solar_only_cost,
                "battery_solar_cost": day_summary.battery_solar_cost,
                "grid_to_solar_savings": day_summary.grid_to_solar_savings,
                "grid_to_battery_solar_savings": day_summary.grid_to_battery_solar_savings,
                "solar_to_battery_solar_savings": day_summary.solar_to_battery_solar_savings,
                "grid_to_battery_solar_savings_pct": day_summary.grid_to_battery_solar_savings_pct,
                "total_charged": day_summary.total_charged,
                "total_discharged": day_summary.total_discharged,
            }

            temp_schedule = DPSchedule(
                actions=combined_actions,
                state_of_energy=combined_soe,  # This now has correct SOE progression
                prices=prices,
                cycle_cost=self.battery_settings.cycle_cost_per_kwh,
                hourly_consumption=daily_consumption,
                hourly_data={
                    "strategic_intent": full_day_strategic_intents
                },  # Simplified for DPSchedule compatibility
                summary=summary_dict,  # Now properly converted to dict
                solar_charged=solar_charged,
                original_dp_results={
                    "strategic_intent": full_day_strategic_intents,
                    "period_data": full_day_period_data,
                },  # Store strategic intents and period data (#320: period_data is
                # preparatory plumbing for a future controller-side flip-
                # suppression feature, deferred, no consumer in this repo yet)
            )

            # Override the strategic intents in the schedule with corrected data
            temp_schedule.strategic_intents = full_day_strategic_intents

            return temp_schedule

        except Exception as e:
            logger.error(f"Failed to create schedule: {e}")
            logger.error(f"Trace: {traceback.format_exc()}")
            return None

    def _should_apply_schedule(
        self,
        is_first_run: bool,
        period: int,
        prepare_next_day: bool,
        optimization_period: int,
        temp_schedule: DPSchedule,
    ) -> tuple[bool, str]:
        """Determine if schedule should be applied based on TOU differences from current period onwards."""

        logger.info("Evaluating whether to apply new schedule at period %d", period)

        # Retry failed hardware write from previous cycle
        if self._hardware_write_pending:
            logger.info(
                "DECISION: Apply schedule - retrying previously failed hardware write"
            )
            return True, "Retry failed hardware write"

        # Special case: preparing next day (runs at 23:55 for 00:00 start)
        if prepare_next_day:
            # Compare full day TOU settings for tomorrow (from start of day)
            schedules_differ, reason = self._inverter_controller.evaluate_intents(
                temp_schedule, current_period=0
            )

            logger.info(
                "DECISION for next day: %s - %s",
                "Apply" if schedules_differ else "Keep",
                reason,
            )
            return schedules_differ, f"Next day: {reason}"

        # Normal case: compare TOU settings from current period onwards
        try:
            schedules_differ, reason = self._inverter_controller.evaluate_intents(
                temp_schedule, current_period=period
            )

            if schedules_differ:
                logger.info("DECISION: Apply schedule - %s", reason)
            else:
                logger.info("DECISION: Keep current schedule - %s", reason)

            return schedules_differ, reason

        except Exception as e:
            logger.warning("Schedule comparison failed: %s, applying new schedule", e)
            return True, f"Schedule comparison error: {e}"

    def _apply_schedule(
        self,
        period: int,
        temp_schedule: DPSchedule,
        reason: str,
        prepare_next_day: bool,
    ) -> None:
        """Apply schedule to hardware."""

        logger.info("=" * 80)
        logger.info("=== SCHEDULE APPLICATION START ===")
        logger.info(
            "Period: %d (%s), Reason: %s, Next day: %s",
            period,
            format_period(period),
            reason,
            prepare_next_day,
        )
        logger.info("=" * 80)

        logger.info("Schedule update required: %s", reason)
        self._current_schedule = temp_schedule

        effective_period = 0 if prepare_next_day else period
        self._inverter_controller.apply_intents(temp_schedule, effective_period)

        try:
            if self._controller is None:
                logger.error("Cannot apply schedule: controller is not available")
            else:
                # No snapshot of "what's on hardware" is passed in: platforms
                # that need it read the inverter themselves. Passing our own
                # pre-apply model let the two drift apart (issue #551).
                self._inverter_controller.sync_to_hardware(
                    self._controller, effective_period
                )

            # Clear corruption flag after successful hardware write
            if self._inverter_controller.corruption_detected:
                logger.info(
                    "Corruption recovery complete - clearing corruption flag after successful hardware write"
                )
                self._inverter_controller.corruption_detected = False

            self._hardware_write_pending = False
            logger.info("Schedule applied successfully")

        except Exception as e:
            self._hardware_write_pending = True
            logger.error(
                "Hardware write failed: %s — strategic intents are active, "
                "hardware will be retried next cycle",
                e,
            )

    def _apply_period_schedule(self, period: int) -> None:
        """Apply period settings with proper charge/discharge power rates.

        Uses per-period strategic intent for full quarterly resolution control.
        Delegates the intent→rates mapping and hardware write to the inverter controller.
        """
        self._sync_idle_standby(allow_sleep=False)
        # Guard: period must be within the strategic intents array
        if period >= len(self._inverter_controller.strategic_intents):
            logger.warning(
                "Period %d exceeds strategic intents length %d",
                period,
                len(self._inverter_controller.strategic_intents),
            )
            return

        strategic_intent = self._inverter_controller.strategic_intents[period]

        # Get battery action for this specific period (kWh → kW)
        battery_action_kwh = 0.0
        battery_action_kw = 0.0
        if (
            self._inverter_controller.current_schedule
            and self._inverter_controller.current_schedule.actions
        ):
            if period < len(self._inverter_controller.current_schedule.actions):
                battery_action_kwh = self._inverter_controller.current_schedule.actions[
                    period
                ]
                battery_action_kw = (
                    battery_action_kwh
                    / self._inverter_controller.current_schedule.period_duration_hours
                )

        # Delegate intent→rates mapping to the inverter controller
        grid_charge, discharge_rate, block_passive_charging = (
            self._inverter_controller.compute_rates_for_period(
                period, battery_action_kw
            )
        )
        # #754: the action-derived GRID_CHARGING rate, computed here (where
        # `period` and `battery_action_kw` are known exactly) rather than
        # re-derived from wall-clock time inside the controller -- which
        # could not tell "the period this write is about" apart from
        # "whatever period it happens to be right now" once a retry
        # (_schedule_period_retry) fires minutes later against a plan whose
        # rate can change every period.
        assert self._inverter_controller is not None  # already dereferenced above
        charge_rate = self._inverter_controller.compute_charge_rate_for_period(
            period, battery_action_kw
        )

        # Intra-period discharge gate: the optimizer's planned rate is a
        # 15-min average, but load_first lets the battery cover an
        # intra-period solar/load deficit beyond that average. Allow that only
        # when the stored energy is worth less than buying from grid now --
        # a comparison the DP makes where it owns the value function and
        # records as `decision.intra_period_discharge_allowed` (#526). Only
        # valid where discharge_rate is a load-following ceiling -- on
        # platforms where it's an immediate forced power command (VPP-style
        # control), opening the gate would force a full-power discharge
        # instead of gently covering a deficit (#324).
        #
        # `max(planned, gate)` -- the gate may only raise the ceiling, never
        # lower an already-committed plan. For SOLAR_EXPORT/SOLAR_STORAGE the
        # planned baseline is always 0, so the gate fully determines the
        # outcome; LOAD_SUPPORT has a nonzero plan-scaled baseline to protect.
        #
        # Growatt TOU decides full-cover versus rationing from its own plan.
        # Other load-following platforms retain the existing economic gate.
        growatt_tou = (
            isinstance(self._inverter_controller, SolaxModbusGrowattController)
            and self.control_mode == "tou"
        )
        if (
            strategic_intent in ("SOLAR_EXPORT", "SOLAR_STORAGE")
            or (strategic_intent == "LOAD_SUPPORT" and not growatt_tou)
        ) and self.platform_capabilities.discharge_rate_is_load_following:
            # Resolved by exact timestamp (not positional index -
            # optimization_period) so the standalone next-day schedule
            # (period_data[0] anchored to tomorrow 00:00 despite
            # optimization_period=0) is never misread as today's period.
            target_timestamp = time_utils.period_index_to_timestamp(period)
            period_data = self.schedule_store.get_period_data_at(target_timestamp)
            if period_data is not None:
                discharge_rate = max(
                    discharge_rate,
                    intra_period_discharge_gate(
                        period_data.decision.intra_period_discharge_allowed
                    ),
                )

        # PV export-limit curtailment (issue #269): opt-in, platform-agnostic
        # decision — curtail whenever this period is exporting at a sell
        # price below the configured floor, regardless of strategic_intent
        # (the reporting evidence showed the "battery full" case classifies
        # as SOLAR_STORAGE, not SOLAR_EXPORT, since the battery is still
        # charging at its rate limit while the surplus above that rate
        # exports). No-op on platforms without supports_export_limit_control
        # via InverterController.apply_export_limit's base implementation.
        #
        # The write is skipped only when there's genuinely nothing to assert:
        # no export this period AND the hardware isn't currently curtailed.
        # Any exporting period actively (re)asserts the correct state either
        # way, and _export_limit_curtailed additionally forces a release on
        # a later *non*-exporting period that would otherwise leave an
        # earlier curtailment stuck on with no further write to clear it.
        #
        # A write failure here (e.g. an unconfigured entity) must not take
        # down the rest of this period's hardware apply below.
        if self.battery_settings.export_curtailment_enabled:
            target_timestamp = time_utils.period_index_to_timestamp(period)
            period_data = self.schedule_store.get_period_data_at(target_timestamp)
            if period_data is not None and (
                period_data.energy.grid_exported > 0 or self._export_limit_curtailed
            ):
                should_curtail = self.battery_settings.should_curtail_export(
                    period_data.energy.grid_exported,
                    period_data.economic.sell_price,
                )
                try:
                    self._inverter_controller.apply_export_limit(
                        self.controller, should_curtail
                    )
                    self._export_limit_curtailed = should_curtail
                    self._runtime_failure_tracker.dismiss_by_category(
                        "export_limit_curtailment"
                    )
                except Exception as e:
                    # ha_api_controller's own retry logic already records a
                    # failure under this same category via record_failure_once
                    # for HTTP-level errors, so use record_failure_once here
                    # too (rather than record_failure) to coalesce with it
                    # instead of producing a second banner entry for one
                    # underlying failure.
                    self._runtime_failure_tracker.record_failure_once(
                        category="export_limit_curtailment",
                        operation=f"Period {period}: apply export-limit curtailment",
                        error=e,
                    )

        at_reserve_floor = self._at_reserve_floor()

        # Store the schedule's desired discharge rate before inhibit check so that
        # apply_discharge_inhibit() can restore it when the inhibit sensor clears.
        self._desired_discharge_rate = discharge_rate
        self._desired_grid_charge = grid_charge
        self._desired_block_passive_charging = block_passive_charging
        self._desired_strategic_intent = strategic_intent
        self._desired_charge_rate = charge_rate

        # Check discharge inhibit (e.g. EV actively charging during Tibber grid award)
        if discharge_rate > 0:
            if self.controller.get_discharge_inhibit_active():
                logger.info(
                    "Period %d: Discharge inhibited by external sensor — setting discharge rate to 0%%",
                    period,
                )
                discharge_rate = 0

        hour = period // 4
        logger.info(
            "Period %d (%02d:%02d): Intent=%s, Action=%.2f kWh (%.2f kW), DischargeRate=%d%%",
            period,
            hour,
            (period % 4) * 15,
            strategic_intent,
            battery_action_kwh,
            battery_action_kw,
            discharge_rate,
        )

        logger.debug(
            "HARDWARE: Setting grid charge to %s for period %d",
            grid_charge,
            period,
        )
        logger.info(
            "HARDWARE: Setting discharge power rate to %d%% for period %d",
            discharge_rate,
            period,
        )

        # Delegate hardware write to the inverter controller.
        # This is complementary to _hardware_write_pending (which retries the
        # full TOU schedule on the next hourly cycle).  This retry targets the
        # per-period write at finer granularity within the 15-min window.
        success, error_msg = self._inverter_controller.apply_period(
            self.controller,
            grid_charge,
            discharge_rate,
            block_passive_charging,
            strategic_intent,
            at_reserve_floor,
            charge_rate,
        )

        if not success:
            pt = format_period(period)
            self._runtime_failure_tracker.dismiss_by_category("period_apply")
            self._runtime_failure_tracker.record_failure(
                category="period_apply",
                operation=(
                    f"Period {period} ({pt}): Could not apply "
                    f"optimization to inverter, retrying in 3 min"
                ),
                error=Exception(error_msg),
            )
            self._schedule_period_retry(
                period,
                grid_charge,
                self._desired_discharge_rate,
                block_passive_charging,
                strategic_intent,
                charge_rate=charge_rate,
            )
        else:
            self._last_applied_discharge_rate = discharge_rate

        # Apply charging power rate (BSM-level concern: uses power monitor)
        self.adjust_charging_power()
        if success:
            self._sync_idle_standby()

    def _sync_idle_standby(self, *, allow_sleep=True):
        if getattr(self.controller, "cm10_transport", False) is not True:
            return
        standby = getattr(self.controller, "idle_standby", None)
        if standby is None:
            return
        now = time_utils.now()
        latest = self.schedule_store.get_latest_schedule()
        fresh = (self._current_schedule is not None and latest is not None
                 and 0 <= now.timestamp() - latest.timestamp.timestamp() < 1800)
        standby.update(self.schedule_store, now, fresh, allow_sleep=allow_sleep)

    def sync_idle_standby(self):
        """Reconcile standby deadlines independently of forecast/HA availability."""
        standby = getattr(self.controller, "idle_standby", None)
        if getattr(self.controller, "cm10_transport", False) is not True or standby is None:
            return
        try:
            standby.wake_if_due(time_utils.now())
        except Exception as exc:
            logger.exception("CM10 battery wake deadline failed")
            self._runtime_failure_tracker.record_failure_once(
                category="idle_bdc", operation="Wake battery at idle end", error=exc,
            )
            return
        if not self._schedule_update_lock.acquire(blocking=False):
            return
        try:
            self._sync_idle_standby()
            self._runtime_failure_tracker.dismiss_by_category("idle_bdc")
        except Exception as exc:
            logger.exception("CM10 idle battery standby failed")
            self._runtime_failure_tracker.record_failure_once(
                category="idle_bdc", operation="Standby/wake battery", error=exc,
            )
        finally:
            self._schedule_update_lock.release()

    def _at_reserve_floor(self) -> bool:
        """Whether the battery is sitting on its reserve floor right now (#592).

        Read live rather than taken from the plan: an IDLE hold exists to
        protect stored energy from self-consumption, so what decides whether
        the hold is worth anything is whether energy is actually there now. A
        plan that expected a reserve does not mean one survived.

        Called fresh at each write, including retries minutes later, for the
        same reason -- a captured flag would command the inverter on a SoC
        that has since moved.

        The SoE conversion deliberately mirrors `min_soe_kwh`'s own
        (`total_capacity * pct / 100`, settings.py) rather than the equivalent
        `pct / 100 * total_capacity`. The two can differ in the last bit, and
        the case that decides this branch is exact equality -- a battery
        parked on its floor overnight, which is precisely the reported
        scenario.

        **An unreadable SoC holds, and says so.** `get_battery_soc()` is
        `float | None`, so a transient unavailable/unknown sensor must be
        decided here rather than propagating: this runs for every platform on
        every period write, and two of its callers (the retry closure's
        apscheduler job and the every-minute discharge-inhibit job) have no
        exception handling at all, so raising would take down far more than
        this flag. Holding is chosen over releasing because it is the safe
        direction and is exactly the pre-#592 behaviour -- releasing is what
        could let the inverter's own self-use draw the battery down, so it
        must never happen on a reading we could not verify. This is an
        explicit, logged branch, not a silent fallback: rules.md forbids
        degrading quietly, not choosing a safe outcome loudly.

        Validation is `_get_current_battery_soc()`'s, reused rather than
        restated, so the definition of a valid reading stays in one place.
        """
        soc = self._get_current_battery_soc()
        if soc is None:
            logger.warning(
                "Reserve-floor check: SoC unreadable — holding the battery "
                "(not releasing VPP control) until a valid reading returns"
            )
            return False
        current_soe = self.battery_settings.total_capacity * soc / 100.0
        return current_soe <= self.battery_settings.min_soe_kwh

    _PERIOD_RETRY_DELAYS_MIN: ClassVar[list[int]] = [
        3,
        8,
    ]  # retry at +3 min and +8 min within a 15-min period

    def _schedule_period_retry(
        self,
        period: int,
        grid_charge: bool,
        discharge_rate: int,
        block_passive_charging: bool = False,
        strategic_intent: str = "",
        attempt: int = 1,
        charge_rate: int = 100,
    ) -> None:
        """Schedule a one-shot retry of period hardware write.

        Retries twice within the 15-min period window (at +3 min and +8 min).
        If the scheduler is not available (e.g. during tests), the retry is
        skipped and the failure banner remains as-is.

        charge_rate (#754) is captured here at the *original* period, same as
        every other argument -- it must replay this period's actual planned
        rate on retry. A retry that arrives after that period is discarded.
        """
        max_attempts = len(self._PERIOD_RETRY_DELAYS_MIN)
        if attempt > max_attempts:
            return

        if not self._scheduler:
            logger.warning("Cannot schedule period retry — no scheduler available")
            return

        from apscheduler.triggers.date import DateTrigger

        delay_min = self._PERIOD_RETRY_DELAYS_MIN[attempt - 1]
        previous_delay = (
            self._PERIOD_RETRY_DELAYS_MIN[attempt - 2] if attempt > 1 else 0
        )
        scheduled_at = time_utils.now()
        retry_time = scheduled_at + timedelta(minutes=delay_min - previous_delay)
        period_end_timestamp = (int(scheduled_at.timestamp()) // 900 + 1) * 900
        pt = format_period(period)
        scheduled_plan = self._current_schedule

        def retry_period_write():
            if time_utils.now().timestamp() >= period_end_timestamp:
                logger.info("Discarding expired period %d retry", period)
                return
            if self._current_schedule is not scheduled_plan:
                logger.info(
                    "Discarding period %d retry: its schedule was replaced or rejected",
                    period,
                )
                return
            logger.info(
                "Retrying period %d (%s) hardware write (attempt %d/%d)",
                period,
                pt,
                attempt + 1,
                max_attempts + 1,
            )
            effective_rate = (
                0 if self.controller.get_discharge_inhibit_active() else discharge_rate
            )
            success, error_msg = self._inverter_controller.apply_period(
                self.controller,
                grid_charge,
                effective_rate,
                block_passive_charging,
                strategic_intent,
                self._at_reserve_floor(),
                charge_rate,
            )
            self._runtime_failure_tracker.dismiss_by_category("period_apply")
            if not success:
                if attempt < max_attempts:
                    self._runtime_failure_tracker.record_failure(
                        category="period_apply",
                        operation=(
                            f"Period {period} ({pt}): Retry {attempt} failed, "
                            f"retrying in {self._PERIOD_RETRY_DELAYS_MIN[attempt] - delay_min} min"
                        ),
                        error=Exception(error_msg),
                    )
                    self._schedule_period_retry(
                        period,
                        grid_charge,
                        discharge_rate,
                        block_passive_charging,
                        strategic_intent,
                        attempt + 1,
                        charge_rate,
                    )
                else:
                    self._runtime_failure_tracker.record_failure(
                        category="period_apply",
                        operation=(
                            f"Period {period} ({pt}): Failed to apply "
                            f"optimization after {max_attempts + 1} attempts"
                        ),
                        error=Exception(error_msg),
                    )
            else:
                logger.info(
                    "Period %d (%s) hardware write succeeded on retry %d",
                    period,
                    pt,
                    attempt,
                )
                self._last_applied_discharge_rate = effective_rate

        self._scheduler.add_job(
            retry_period_write,
            DateTrigger(run_date=retry_time),
            misfire_grace_time=60,
        )
        logger.info(
            "Scheduled period %d (%s) retry %d at %s",
            period,
            pt,
            attempt,
            retry_time.strftime("%H:%M:%S"),
        )

    def _export_cost_history(self, current_period: int) -> list[PeriodData | None]:
        """Read completed quarters across midnight; gaps invalidate attribution."""
        yesterday = self.daily_view_store.load_day(time_utils.today() - timedelta(days=1))
        previous = yesterday.periods if yesterday is not None else []
        return [*previous, *self.historical_store.get_today_periods()[:current_period]]

    def _calculate_initial_cost_basis(self, current_period: int) -> float:
        """Calculate marginal cost of battery energy using historical data.

        This calculates the "value" of energy currently stored in the battery by
        tracking the actual costs paid to acquire that energy throughout the day.

        Algorithm:
        1. Initialize with pre-existing battery energy from first recorded period
           - Assign cycle_cost to this energy (unknown acquisition cost)
        2. Iterate through all completed periods before current_period
        3. For charging periods: Add grid costs and cycle costs to running total
           - Solar charging: Only cycle cost (solar is free)
           - Grid charging: Buy price + cycle cost
        4. For discharging periods: Remove proportional cost from running total
           - Use weighted average cost per kWh in battery
           - Maintains FIFO-like cost accounting
        5. Final result: running_total_cost / running_energy = marginal cost per kWh

        Example (using 0.5/kWh cycle cost, 2.5/kWh grid price):
            Start of day: Battery has 4.2 kWh at cycle_cost (0.5/kWh)
                       → running_cost = 2.10, running_energy = 4.2 kWh
            Period 8:  Charged 0.6 kWh from grid at 2.5/kWh + 0.5 cycle cost
                       → running_cost = 2.10 + 1.80 = 3.90
                       → running_energy = 4.8 kWh
                       → cost_basis = 3.90/4.8 = 0.81/kWh
            Period 15: Discharged 2 kWh
                       → avg_cost = 3.90/4.8 = 0.81/kWh
                       → running_cost = 2.28, running_energy = 2.8 kWh

        This ensures discharge decisions account for the actual acquisition cost
        of the energy, not just cycle wear.

        Args:
            current_period: Current period index (0-95)

        Returns:
            float: Marginal cost of battery energy per kWh
                  Falls back to cycle_cost_per_kwh if no historical data
        """
        # Get completed periods
        today_periods = self.historical_store.get_today_periods()
        completed_periods = [i for i, p in enumerate(today_periods) if p is not None]
        if not completed_periods:
            return self.battery_settings.cycle_cost_per_kwh

        # Initialize with pre-existing battery energy from the first recorded period.
        # This energy was already in the battery at the start of tracking (e.g., from
        # overnight). We assign it a cost basis of cycle_cost since we don't know its
        # original acquisition cost. Without this, the cost basis calculation ignores
        # pre-existing energy and produces inflated values when small amounts of
        # expensive energy are added to a battery that already has significant charge.
        first_period_idx = min(completed_periods)
        first_event = self.historical_store.get_period(first_period_idx)
        assert first_event is not None, "First period must exist"

        initial_soe = first_event.energy.battery_soe_start
        running_energy = initial_soe
        running_total_cost = initial_soe * self.battery_settings.cycle_cost_per_kwh

        for period in sorted(completed_periods):
            if period >= current_period:
                continue

            event = self.historical_store.get_period(period)
            if not event:
                continue

            # Handle charging using stored facts
            if event.energy.battery_charged > 0:
                # Read the split `EnergyData` already derived; never re-derive
                # it. This site used to compute its own
                # `min(battery_charged, solar_production)`, which ignores the
                # house load and so counts solar the home already consumed as
                # having charged the battery -- booking grid energy as free.
                # Measured over the fixture corpus before the fix: 31 of 419
                # charging periods disagreed, 36.16 kWh of grid charging
                # booked as solar across 10 of 36 fixtures, worst single
                # period 5.2 kWh (solar 5.8, home 5.2, charged 6.0 -- the
                # whole 5.8 kWh of solar counted to the battery while the home
                # was consuming 5.2 of it). The understated basis then fed
                # `optimize_battery_schedule(initial_cost_basis=...)`, making
                # stored energy look cheaper to discharge than it was.
                solar_to_battery = event.energy.solar_to_battery
                grid_to_battery = event.energy.grid_to_battery

                # Calculate costs using same logic as everywhere else
                solar_cost = solar_to_battery * self.battery_settings.cycle_cost_per_kwh
                grid_cost = grid_to_battery * (
                    event.economic.buy_price + self.battery_settings.cycle_cost_per_kwh
                )

                # On exact (planned/simulated) data the two attributed flows
                # sum to battery_charged exactly. On measured data
                # `grid_to_battery` is capped by the grid counter's own
                # reading (`EnergyData`'s non-invention rule), so the two can
                # sum to LESS than what the battery recorded taking in.
                #
                # That remainder is priced at the GRID price, not at cycle
                # cost. A battery charges from solar or from the grid; there is
                # no third source. If `solar_to_battery` cannot account for the
                # energy then the grid supplied it and the grid *counter*
                # under-read, so what it cost is what grid energy costs.
                #
                # Pricing it at cycle cost instead (an earlier revision of this
                # fix) is strictly worse than the formula being replaced here:
                # the retired split assigned every kWh above solar to the grid
                # at buy price, so on a period with an under-reading counter
                # that "fix" priced the energy CHEAPER than the bug did --
                # understating the basis, which is the exact failure Task 4
                # exists to close. Degenerately, a reset grid counter during
                # grid charging would have booked the whole charge as nearly
                # free. Caught in review on this repo's own evidence bundle,
                # `historical_2026_07_18_charge_attribution.json` period 39.
                #
                # Known limitation, measured rather than assumed: during
                # DELIBERATE grid charging (`battery_first`) this split is the
                # wrong way round. `EnergyData` allocates solar to the home
                # first, which is right for load_first surplus charging, but in
                # battery_first the PV is DC-coupled straight to the battery and
                # the house runs off the grid -- so solar that really did charge
                # the battery gets booked to the home, and the battery's charge
                # gets booked entirely to the grid. The retired formula happened
                # to be the accurate one in that regime.
                #
                # Not fixed here because the trade is measured and lopsided.
                # Across the 30 debug bundles in `docs/`: load_first charging is
                # 264 periods / 191.1 kWh where this correction ADDS 55.15 SEK
                # of correctly-attributed cost, against 26 GRID_CHARGING periods
                # / 30.3 kWh where it overstates by 3.85 SEK -- and overstating
                # makes the DP more reluctant to discharge, which forfeits
                # margin rather than losing money. Making the split regime-aware
                # (keying off `decision.strategic_intent`) is the real fix and a
                # modelling decision in its own right, not a Phase 3 consolidation.
                #
                # Second known asymmetry: this can only push the basis UP.
                # A grid counter that under-reads leaves a positive remainder
                # priced here at buy price, while one that over-reads is
                # absorbed into `grid_to_home` upstream and leaves nothing, so
                # rounding never nets out. Measured on that bundle the bias is
                # +0.003 SEK/kWh (0.9844 -> 0.9875) over a day, but it scales
                # with charging periods and with buy price. Accepted because
                # the direction is the safe one -- an overstated basis makes
                # the DP more reluctant to discharge, never less -- and because
                # the retired formula priced the same energy at buy price too,
                # uncapped, so this is not a regression against it.
                unattributed = max(
                    0.0,
                    event.energy.battery_charged - solar_to_battery - grid_to_battery,
                )
                unattributed_cost = unattributed * (
                    event.economic.buy_price + self.battery_settings.cycle_cost_per_kwh
                )

                new_energy_cost = solar_cost + grid_cost + unattributed_cost
                running_total_cost += new_energy_cost
                running_energy += event.energy.battery_charged

            # Handle discharging
            if event.energy.battery_discharged > 0:
                if running_energy > 0:
                    # Calculate proportional cost to remove (weighted average cost)
                    avg_cost_per_kwh = running_total_cost / running_energy
                    discharged_cost = (
                        min(event.energy.battery_discharged, running_energy)
                        * avg_cost_per_kwh
                    )

                    # Remove proportional cost and energy
                    running_total_cost = max(0, running_total_cost - discharged_cost)
                    running_energy = max(
                        0, running_energy - event.energy.battery_discharged
                    )

                    if running_energy <= 0.1:
                        running_total_cost = 0.0
                        running_energy = 0.0

        if running_energy > 0.1:
            cost_basis = running_total_cost / running_energy
            return cost_basis

        return self.battery_settings.cycle_cost_per_kwh

    def _get_current_time_info(self) -> tuple[int, int, Any]:
        """Get current time information."""
        now = time_utils.now()
        return now.hour, now.minute, now.date()

    def _determine_historical_end_hour(
        self, current_hour: int, current_minute: int
    ) -> int:
        """Determine end hour for historical data collection."""
        if current_minute < 5:
            return current_hour - 1 if current_hour > 0 else 0
        return current_hour

    def _run_health_check(self) -> dict[str, Any]:
        """Run system health check."""
        try:
            previous_results = getattr(self, "_cached_health_results", None)

            logger.info("Running system health check...")
            health_results = run_system_health_checks(self)
            availability = getattr(self._controller, "availability", None)
            if availability is not None and availability.pending is True:
                logger.info(
                    "HA_CONNECTION_WAIT: keeping previous health results during recovery grace"
                )
                return previous_results or {"status": "WAITING", "checks": []}

            # Cache results for dashboard (avoid re-running on every page load)
            self._cached_health_results = health_results
            if getattr(self._controller, "cm10_transport", False) is True:
                indicator = getattr(self._controller, "status_indicator", None)
                if indicator is not None:
                    indicator.observe_health(health_results)

            self._update_health_recoveries(previous_results, health_results)

            logger.info("System Health Check Results:")
            logger.info("=" * 40)

            for component in health_results["checks"]:
                status_indicator = (
                    "✓"
                    if component["status"] == "OK"
                    else ("✗" if component["status"] == "ERROR" else "!")
                )
                required_indicator = (
                    "[REQUIRED]" if component.get("required", False) else "[OPTIONAL]"
                )

                logger.info(
                    f"{status_indicator} {required_indicator} {component['name']}: {component['status']}"
                )

                if component["status"] != "OK":
                    logger.info("-" * 40)
                    for check in component["checks"]:
                        if check["status"] != "OK":
                            # Two shapes are in live use across check_health()
                            # implementations: name/entity_id/error (price_manager,
                            # sensor_collector) and component/message (SPH/Huawei/
                            # Solis controllers). Assuming the first crashed here
                            # with KeyError('name') whenever a controller used the
                            # second, and the outer except discarded the real
                            # per-component result (#627). Detect the shape
                            # explicitly and raise on neither, per rules.md's
                            # ban on silent fallback.
                            if "name" in check:
                                label = check["name"]
                                detail = check.get("error") or "No specific error"
                            elif "component" in check:
                                label = check["component"]
                                detail = check.get("message") or "No specific error"
                            else:
                                raise ValueError(
                                    f"Unrecognized health-check shape: {check!r}"
                                )
                            entity_str = (
                                f" ({check['entity_id']})"
                                if check.get("entity_id")
                                else ""
                            )
                            logger.info(
                                f"  - {label}{entity_str}: {check['status']} - {detail}"
                            )
                    logger.info("-" * 40)

            logger.info("=" * 40)

            # Check for critical failures but don't abort startup - allow graceful degradation
            critical_failures = []
            for component in health_results["checks"]:
                if component.get("required", False) and component["status"] == "ERROR":
                    critical_failures.append(component["name"])

            if critical_failures:
                logger.error(
                    f"⚠️ SYSTEM DEGRADED: required components failing: {', '.join(critical_failures)}"
                )
                logger.error(
                    "⚠️ System will start in degraded mode. Some functionality may not work correctly."
                )
                # Deliberately does not tell the user to fix their configuration:
                # a required component also fails when an upstream source is
                # temporarily unavailable, and blaming the config sent a user
                # hunting a Nordpool misconfiguration that did not exist (#583).
                logger.error("⚠️ See the Health page for which check failed and why.")
                # Store critical failures for UI to display
                self._critical_sensor_failures = critical_failures
            else:
                logger.info(
                    "✓ All required sensors are functional - system fully operational"
                )
                self._critical_sensor_failures = []
            return health_results

        except Exception as e:
            logger.error(f"Health check failed: {e}")
            # Don't crash the system, allow degraded mode operation
            self._critical_sensor_failures = ["System Health Check"]
            return {"status": "ERROR", "checks": []}

    def _update_health_recoveries(
        self, previous_results: dict[str, Any] | None, new_results: dict[str, Any]
    ) -> None:
        """Detect device-level ERROR/WARNING -> OK transitions and record them.

        A single underlying device outage fails several health components at
        once, so recoveries are tracked per device, not per component: one
        recovery line per recovered device, naming the components that
        recovered. A device any of whose components still fails clears any
        stale pending recovery for itself — the live banner already covers
        that device.
        """
        if not previous_results:
            return

        # Health checks (the caller of this method) already dereference
        # self._controller, so it is never None here.
        assert self._controller is not None
        try:
            entity_to_device, device_names = self._controller.get_device_maps()
        except SystemConfigurationError as e:
            logger.warning(
                "HA device registry unavailable, grouping recoveries by "
                "component name: %s",
                e,
            )
            entity_to_device, device_names = {}, {}

        previous_components_by_name = {
            component["name"]: component
            for component in previous_results.get("checks", [])
        }

        def _device_of(component: dict) -> str:
            return resolve_component_device(component, entity_to_device, device_names)

        # Devices with a component still failing: their live banner lines
        # supersede any pending "recovered" note, which must not linger.
        failing_devices = {
            _device_of(component)
            for component in new_results.get("checks", [])
            if component.get("status") in ("ERROR", "WARNING")
        }
        for device in failing_devices:
            self._health_recovery_tracker.clear_for_component(device)

        # Components that recovered. Resolve the device from the PREVIOUS
        # component, which still carries the failing entity_ids — the new OK
        # component may have empty checks.
        recovered_by_device: dict[str, list[dict]] = {}
        for component in new_results.get("checks", []):
            previous_component = previous_components_by_name.get(component["name"])
            previous_status = (
                previous_component["status"] if previous_component else None
            )
            if (
                previous_component is not None
                and previous_status in ("ERROR", "WARNING")
                and component["status"] == "OK"
            ):
                device = _device_of(previous_component)
                recovered_by_device.setdefault(device, []).append(component)

        for device, components in recovered_by_device.items():
            if device in failing_devices:
                continue
            previous_statuses = [
                previous_components_by_name[c["name"]]["status"] for c in components
            ]
            worst = "ERROR" if "ERROR" in previous_statuses else "WARNING"
            self._health_recovery_tracker.record_recovery(
                component=device,
                previous_status=worst,
                detail=", ".join(c["name"] for c in components),
            )

    def get_health_recoveries(self) -> list[HealthRecovery]:
        """Get all pending (unacknowledged) health-check recoveries."""
        return self._health_recovery_tracker.get_recoveries()

    def acknowledge_health_recoveries(self) -> int:
        """Acknowledge (clear) all pending health-check recoveries."""
        return self._health_recovery_tracker.acknowledge_all()

    def refresh_health_check(self) -> dict[str, Any]:
        """Re-run the health check and update cached results/critical failures.

        Public entry point for callers outside this class (the periodic
        scheduler, a manual "recheck" endpoint) so the dashboard banner can
        reflect current sensor state instead of only what was true at
        startup or the last settings save.

        Also retries the initial schedule build if none exists yet and all
        required sensors are now healthy. This covers a startup schedule
        build that failed while sensors were still unavailable (e.g. a
        restart racing a transient HA outage) — without it, the dashboard
        stays on "initializing" until the next quarterly cron tick even
        though this health check now reports the system healthy. This must
        NOT live in ``_run_health_check`` itself: ``start()`` calls that
        method before the inverter hardware read that seeds each
        controller's write-skip guards, so a retry there fires the
        process's first schedule build — and therefore its first hardware
        write — before those guards are seeded, forcing unconditional VPP
        register writes on every restart (#399).
        """
        health_results = self._run_health_check()
        if not self._critical_sensor_failures and self._current_schedule is None:
            logger.info(
                "No schedule exists yet and all required sensors are "
                "healthy — retrying the initial schedule build"
            )
            now = time_utils.now()
            current_period = time_utils.period_index_in_day(now)
            if self.optimizer_runner is not None:
                if not self._schedule_update_lock.locked():
                    Thread(
                        target=self.update_battery_schedule,
                        kwargs={"current_period": current_period},
                        name="bess-schedule-recovery", daemon=True,
                    ).start()
            else:
                self.update_battery_schedule(current_period=current_period)
        return health_results

    def has_critical_sensor_failures(self) -> bool:
        """Check if the system has critical sensor failures (degraded mode)."""
        return len(self._critical_sensor_failures) > 0

    def get_critical_sensor_failures(self) -> list[str]:
        """Get list of critical components with sensor failures."""
        return self._critical_sensor_failures.copy()

    def get_cached_health_results(self) -> dict[str, Any] | None:
        """Get cached health check results from startup (avoids re-running expensive checks)."""
        return getattr(self, "_cached_health_results", None)

    def get_runtime_failures(self) -> list:
        """Get all active (non-dismissed) runtime API failures.

        Returns:
            List of RuntimeFailure objects sorted by timestamp (newest first)
        """
        return self._runtime_failure_tracker.get_active_failures()

    def dismiss_runtime_failure(self, failure_id: str) -> None:
        """Dismiss a specific runtime failure notification.

        Args:
            failure_id: UUID of the failure to dismiss

        Raises:
            ValueError: If failure ID not found
        """
        self._runtime_failure_tracker.dismiss_failure(failure_id)

    def dismiss_all_runtime_failures(self) -> int:
        """Dismiss all active runtime failures.

        Returns:
            Number of failures dismissed
        """
        return self._runtime_failure_tracker.dismiss_all()

    def record_scheduler_misfire(self, job_id: str, scheduled_run_time) -> None:
        """Record a scheduler job whose fire time was missed (dropped, not run).

        APScheduler's default coalesce behavior silently drops a misfired run
        with no log line (issue #403) — this makes it visible via the same
        runtime-failure banner used for hardware-write failures.
        """
        run_time_str = scheduled_run_time.strftime("%H:%M")
        self._runtime_failure_tracker.record_failure(
            category="scheduler_misfire",
            operation=(
                f"Scheduled job '{job_id}' missed its {run_time_str} run "
                f"(previous run still busy) and was dropped"
            ),
            error=Exception(f"Job '{job_id}' misfire at {run_time_str}"),
        )

    def dismiss_historical_data_warning(self, missing_hours: list[int]) -> None:
        """Dismiss the historical-data-incomplete warning for today.

        Args:
            missing_hours: The missing hours the warning currently covers
        """
        today = time_utils.now().date().isoformat()
        self._dismissed_historical_warning_signature = (
            today,
            tuple(sorted(missing_hours)),
        )

    def is_historical_data_warning_dismissed(self, missing_hours: list[int]) -> bool:
        """Check if the historical-data-incomplete warning was dismissed.

        The dismissal only applies to the exact day and set of missing
        hours it was recorded for; a new gap re-surfaces the warning.
        """
        if self._dismissed_historical_warning_signature is None:
            return False
        today = time_utils.now().date().isoformat()
        return self._dismissed_historical_warning_signature == (
            today,
            tuple(sorted(missing_hours)),
        )

    def _get_today_price_data(self) -> list[float]:
        """Get today's price data for reports and views."""
        try:
            today_prices = self._price_manager.get_today_prices()
            return [p["buyPrice"] for p in today_prices]
        except Exception as e:
            logger.warning(f"Failed to get today's price data: {e}")
            return [1.0] * 24

    @property
    def price_manager(self) -> PriceManager:
        """Getter for price_manager to ensure API compatibility."""
        return self._price_manager

    def refresh_prices(self) -> None:
        """Refresh the electricity-price cache off the optimizer's critical path.

        Public wrapper for the dedicated price-refresh scheduler job (app.py).
        The quarterly optimizer reads the cache only and never fetches on the
        scheduler thread (#709).
        """
        self._price_manager.refresh_cache()

    def get_current_daily_view(self, current_period: int | None = None) -> DailyView:
        """Get daily view for specified or current period.

        The period index determines the split between actual (before) and predicted (after) data.

        Args:
            current_period: Period index (0-95) to get daily view for. If None, uses current system time.
                           Determines which periods are marked as actual vs predicted.

        Returns:
            DailyView: Complete daily view with quarterly periods combining actual and predicted data

        Raises:
            SystemConfigurationError: If current_period is not in valid range 0-95
        """
        # Calculate current period from current time if not provided
        now = time_utils.now()
        if current_period is None:
            current_period = time_utils.period_index_in_day(now)
        else:
            # Validate period range
            if not 0 <= current_period <= 95:
                raise SystemConfigurationError(
                    message=f"current_period must be 0-95, got {current_period}"
                )

        # Build daily view with current period
        return self.daily_view_builder.build_daily_view(
            current_period, self.export_curtailment_active
        )

    def _persist_today_view(self) -> None:
        """Best-effort snapshot of today's merged view to disk.

        Write-through cache for HistoricalDataStore: called on every tick
        that may have recorded new actuals, so a mid-day restart can seed
        from disk instead of relying solely on the recorder backfill. No-op
        until the first schedule of the day exists (build_daily_view raises
        ValueError otherwise) — this mirrors the is_first_run skip that used
        to gate the old 23:55-only save call.

        Never lets a disk-related failure propagate: this is called from
        _update_energy_data on every tick, and an uncaught exception here
        would abort that tick's optimization and hardware write.
        """
        # Skip during BESS_HISTORICAL_SEED_FILE replay (see _load_historical_seed):
        # persisting replayed fixture data to /data/daily_views would corrupt
        # real disk state for a test/E2E run.
        if os.environ.get("BESS_HISTORICAL_SEED_FILE", ""):
            return
        if self.schedule_store.get_latest_schedule() is None:
            return
        try:
            self.daily_view_store.save_day(self.get_current_daily_view())
        except Exception as e:
            logger.warning("Failed to persist today's view: %s", e)

    def adjust_charging_power(self) -> None:
        """Adjust charging power based on house consumption.

        Platforms that use atomic schedule writes (SPH, SolaX) have no
        per-period charge rate register — skip entirely.
        """
        if not self.is_configured:
            return
        if not self._supports_charge_rate_control:
            return
        # is_configured already guarantees this; assert narrows it for the type
        # checker (the property can't narrow the attribute).
        assert self._inverter_controller is not None

        try:
            now = time_utils.now()
            current_period = time_utils.period_index_in_day(now)
            if not self._inverter_controller.strategic_intents:
                # The no-schedule policy is unrestricted Load First.
                charge_rate = 100
            else:
                settings = self._inverter_controller.get_period_settings(current_period)
                charge_rate = settings["charge_rate"]

            if (charge_rate > 0 and self.control_mode == "tou"
                    and getattr(self.controller, "cm10_transport", False) is True):
                day = time_utils.today()
                modes = []
                for period in range(time_utils.get_period_count(day)):
                    planned = self.schedule_store.get_period_data_at(time_utils.period_start(day, period))
                    intent = (
                        planned.decision.strategic_intent if planned is not None
                        else self.schedule_store.get_persisted_intent(period) if period < current_period
                        else None
                    )
                    modes.append(self._inverter_controller.INTENT_TO_MODE.get(intent))
                if self.controller.battery_saver_active(day, modes):
                    charge_rate = self._inverter_controller.INTENT_TO_CONTROL["SOLAR_EXPORT"]["charge_rate"]

            if self._power_monitor:
                self._power_monitor.update_target_charging_power(charge_rate)
                self._power_monitor.adjust_battery_charging()
            else:
                # Power monitor disabled — write charge rate directly so the
                # inverter register is not left at a stale value (e.g. 0% from a
                # preceding LOAD_SUPPORT or BATTERY_EXPORT period). Deduped so an
                # unchanged rate isn't re-sent to the Growatt cloud every tick —
                # a surplus write that appears to contribute to intermittent
                # write rejections (#741).
                self._inverter_controller.write_charge_rate_if_changed(
                    self.controller, int(charge_rate)
                )

        except (
            AttributeError,
            ValueError,
            KeyError,
            requests.RequestException,
        ) as e:
            # RequestException: grid_charge_enabled() reads through
            # _api_request, which re-raises once its retries are exhausted.
            # A transient HA failure skips this tick rather than escaping to
            # APScheduler; the inverter keeps its current rate (issue #643).
            logger.error("Failed to adjust charging power: %s", str(e))

    def apply_discharge_inhibit(self) -> None:
        """React to discharge inhibit sensor changes within ~1 minute.

        Called every minute by the scheduler. Compares the current inhibit sensor
        state against the last applied discharge rate and writes to the inverter
        only when the state has actually changed, avoiding unnecessary Modbus writes.
        """
        if not self.is_configured:
            return
        inhibit_active = self.controller.get_discharge_inhibit_active()
        target_rate = 0 if inhibit_active else self._desired_discharge_rate

        if target_rate == self._last_applied_discharge_rate:
            return

        if inhibit_active:
            logger.info(
                "Discharge inhibit became active — suppressing discharge (was %d%%)",
                self._last_applied_discharge_rate,
            )
        else:
            logger.info(
                "Discharge inhibit released — restoring discharge rate to %d%%",
                self._desired_discharge_rate,
            )

        # Route through the inverter controller's own per-period write path
        # (same as _apply_period_schedule) rather than writing the EMS
        # discharge_rate entity directly -- on VPP-style platforms
        # (discharge_rate_is_load_following False) that entity is never
        # read by hardware, which made this a dead write there (#324).
        success, error_msg = self._inverter_controller.apply_period(
            self.controller,
            self._desired_grid_charge,
            target_rate,
            self._desired_block_passive_charging,
            self._desired_strategic_intent,
            # Fresh, not the value from the scheduled write: this runs
            # mid-period, and omitting it would default to False and
            # re-assert the battery_first hold #592 released.
            self._at_reserve_floor(),
            self._desired_charge_rate,
        )
        if success:
            self._last_applied_discharge_rate = target_rate
            self._runtime_failure_tracker.dismiss_by_category("discharge_inhibit")
        else:
            self._runtime_failure_tracker.record_failure_once(
                category="discharge_inhibit",
                operation="Apply current discharge permission",
                error=Exception(error_msg),
            )

    def get_settings(self):
        """Get settings - return dataclasses directly for API layer conversion."""
        return {
            "battery": self.battery_settings,
            "home": self.home_settings,
            "price": self.price_settings,
        }

    def update_settings(self, settings: dict[str, Any]) -> None:
        """Update settings - preserves original interface."""
        try:
            if "battery" in settings:
                self.battery_settings.update(**settings["battery"])
                if "awake_power_w" in settings["battery"]:
                    self._consumption_predictions = None
                # InverterController snapshots these at construction time
                # (see InverterController.__init__) for its discharge/charge
                # rate-percent math -- refresh them so a live settings change
                # doesn't leave the % calc using the old value (#398).
                if self._inverter_controller is not None:
                    self._inverter_controller.max_charge_power_kw = (
                        self.battery_settings.max_charge_power_kw
                    )
                    self._inverter_controller.max_discharge_power_kw = (
                        self.battery_settings.max_discharge_power_kw
                    )

            if "home" in settings:
                prev_strategy = self.home_settings.consumption_strategy
                self.home_settings.update(**settings["home"])
                # If power monitoring was just enabled and the monitor hasn't been
                # created yet (disabled at startup), instantiate it now so it takes
                # effect without requiring a restart.
                if (
                    self.home_settings.power_monitoring_enabled
                    and self._power_monitor is None
                    and self._controller is not None
                    and self._supports_charge_rate_control
                ):
                    self._power_monitor = HomePowerMonitor(
                        self._controller,
                        home_settings=self.home_settings,
                        battery_settings=self.battery_settings,
                    )
                # Refresh the prediction cache immediately when the consumption
                # strategy changes so the next optimization uses the new source.
                if self.home_settings.consumption_strategy != prev_strategy:
                    self._consumption_predictions = None

            if "price" in settings:
                self.price_settings.update(**settings["price"])
                self._price_manager.markup_rate = self.price_settings.markup_rate
                self._price_manager.vat_multiplier = self.price_settings.vat_multiplier
                self._price_manager.additional_costs = (
                    self.price_settings.additional_costs
                )
                self._price_manager.tax_reduction = self.price_settings.tax_reduction
                self._price_manager.area = self.price_settings.area
                self._price_manager.spot_multiplier = (
                    self.price_settings.spot_multiplier
                )
                self._price_manager.export_spot_multiplier = (
                    self.price_settings.export_spot_multiplier
                )
                self._price_manager.clear_cache()

            if "energy_provider" in settings:
                self._energy_provider_config = settings["energy_provider"]
                new_source = self._create_price_source(self._controller)
                self._price_manager.price_source = new_source
                self._price_manager.clear_cache()

            logger.info("Settings updated successfully")

        except Exception as e:
            logger.error(f"Failed to update settings: {e}")
            raise SystemConfigurationError(message=f"Invalid settings: {e}") from e

    def _log_battery_system_config(self) -> None:
        """Log the current battery configuration - reproduces original functionality."""
        try:
            # Use already-fetched predictions — avoids triggering a heavy pipeline
            # (recorder query or ML inference) just for a log message
            assert self._consumption_predictions is not None
            predictions_consumption = self._consumption_predictions

            # Get current SOC
            if self._controller:
                current_soc = self.controller.get_battery_soc()
            else:
                current_soc = self.battery_settings.min_soc

            min_consumption = min(predictions_consumption)
            max_consumption = max(predictions_consumption)
            avg_consumption = sum(predictions_consumption) / 24

            config_str = f"""
    ╔═════════════════════════════════════════════════════╗
    ║          Battery Schedule Prediction Data           ║
    ╠══════════════════════════════════╦══════════════════╣
    ║ Parameter                        ║ Value            ║
    ╠══════════════════════════════════╬══════════════════╣
    ║ Total Capacity                   ║ {self.battery_settings.total_capacity:>12.1f} kWh ║
    ║ Reserved Capacity                ║ {self.battery_settings.total_capacity * (self.battery_settings.min_soc / 100):>12.1f} kWh ║
    ║ Usable Capacity                  ║ {self.battery_settings.total_capacity * (1 - self.battery_settings.min_soc / 100):>12.1f} kWh ║
    ║ Max Charge/Discharge Power       ║ {self.battery_settings.max_discharge_power_kw:>12.1f} kW  ║
    ║ Charge Cycle Cost                ║ {self.battery_settings.cycle_cost_per_kwh:>12.2f} {self.home_settings.currency:>3s} ║
    ╠══════════════════════════════════╬══════════════════╣
    ║ Initial SOE                      ║ {self.battery_settings.total_capacity * (current_soc / 100):>12.1f} kWh ║
    ║ Charging Power Rate              ║ {self.battery_settings.charging_power_rate:>12.1f} %   ║
    ║ Charging Power                   ║ {(self.battery_settings.charging_power_rate / 100) * self.battery_settings.max_charge_power_kw:>12.1f} kW  ║
    ║ Min Hourly Consumption           ║ {min_consumption:>12.1f} kWh ║
    ║ Max Hourly Consumption           ║ {max_consumption:>12.1f} kWh ║
    ║ Avg Hourly Consumption           ║ {avg_consumption:>12.1f} kWh ║
    ╚══════════════════════════════════╩══════════════════╝"""
            logger.info(config_str)

        except Exception as e:
            logger.error(f"Failed to log battery system config: {e}")

    def _log_energy_balance(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Generate energy balance from historical store with quarterly detail.

        Logs all completed quarter-hour periods with HH:MM formatting.
        No aggregation - shows full 15-minute resolution data.

        Returns:
            tuple: (period_data, totals) where period_data contains all completed periods
        """
        # Get all completed periods
        today_periods = self.historical_store.get_today_periods()
        completed_periods = [i for i, p in enumerate(today_periods) if p is not None]

        if not completed_periods:
            logger.info("No completed periods for energy balance")
            return [], {}

        period_data = []
        totals = {
            "total_solar": 0.0,
            "total_consumption": 0.0,
            "total_grid_import": 0.0,
            "total_grid_export": 0.0,
            "total_battery_charged": 0.0,
            "total_battery_discharged": 0.0,
            "battery_net_change": 0.0,
            "periods_recorded": len(completed_periods),
        }

        # Log each quarter-hour period with HH:MM formatting
        for period in sorted(completed_periods):
            period_info = self.historical_store.get_period(period)
            if period_info:
                period_item = {
                    "period": period,
                    "time": format_period(period),  # Shows as "14:45"
                    "solar_production": period_info.energy.solar_production,
                    "home_consumption": period_info.energy.home_consumption,
                    "grid_import": period_info.energy.grid_imported,
                    "grid_export": period_info.energy.grid_exported,
                    "battery_charged": period_info.energy.battery_charged,
                    "battery_discharged": period_info.energy.battery_discharged,
                    "solar_to_battery": period_info.energy.solar_to_battery,
                    "grid_to_battery": period_info.energy.grid_to_battery,
                    "battery_soe_end": period_info.energy.battery_soe_end,
                    "battery_net_change": (
                        period_info.energy.battery_charged
                        - period_info.energy.battery_discharged
                    ),
                }

                totals["total_solar"] += period_info.energy.solar_production
                totals["total_consumption"] += period_info.energy.home_consumption
                totals["total_grid_import"] += period_info.energy.grid_imported
                totals["total_grid_export"] += period_info.energy.grid_exported
                totals["total_battery_charged"] += period_info.energy.battery_charged
                totals[
                    "total_battery_discharged"
                ] += period_info.energy.battery_discharged

                period_data.append(period_item)

        totals["battery_net_change"] = (
            totals["total_battery_charged"] - totals["total_battery_discharged"]
        )

        # Format and log energy balance table
        self._format_and_log_energy_balance(period_data, totals)

        return period_data, totals

    def _format_and_log_energy_balance(
        self, period_data: list[dict[str, Any]], totals: dict[str, Any]
    ) -> None:
        """Format and log energy balance table with quarterly period detail.

        Args:
            period_data: List of period dictionaries with 'period', 'time', and energy fields
            totals: Dictionary of total energy values
        """
        if not period_data:
            logger.info("No energy data to display")
            return

        now = time_utils.now()
        current_period = time_utils.period_index_in_day(now)

        # Create table header
        lines = [
            "\n╔════════════════════════════════════════════════════════════════════════════════════════════════════════╗",
            "║                                    Energy Balance Report (15-min periods)                              ║",
            "╠════════╦══════════════════════════╦══════════════════════════╦══════════════════════════════════╦══════╣",
            "║        ║       Energy Input       ║       Energy Output      ║           Battery Flows          ║      ║",
            "║  Time  ╠════════╦════════╦════════╬════════╦════════╦════════╬════════╦════════╦════════╦═══════╣ SOC  ║",
            "║        ║ Solar  ║ Grid   ║ Total  ║ Home   ║ Export ║ Aux.   ║ Charge ║Dischrge║Solar->B║ Grid  ║ (%)  ║",
            "╠════════╬════════╬════════╬════════╬════════╬════════╬════════╬════════╬════════╬════════╬═══════╬══════╣",
        ]

        # Add period data rows
        for data in period_data:
            energy_in = data["grid_import"] + data["solar_production"]

            # The split `EnergyData` derived, not a second estimate of it.
            # This column used to re-derive `min(battery_charged,
            # solar_production)`, which ignores the house load and so showed
            # grid charging as solar -- the same defect the cost basis
            # carried, displayed to the user.
            solar_to_battery = data["solar_to_battery"]
            grid_to_battery = data["grid_to_battery"]

            # Mark predictions with ★ (periods >= current_period)
            indicator = "★" if data["period"] >= current_period else " "

            # Convert SOE (kWh) to SOC (%) for display
            battery_soc_end = (
                data["battery_soe_end"] / self.battery_settings.total_capacity
            ) * 100.0

            row = (
                f"║ {data['time']}{indicator} "
                f"║ {data['solar_production']:>5.2f}  "
                f"║ {data['grid_import']:>5.2f}  "
                f"║ {energy_in:>6.2f} "
                f"║ {data['home_consumption']:>5.2f}  "
                f"║ {data['grid_export']:>5.2f}  "
                f"║ {0.0:>5.2f}  "  # Aux load
                f"║ {data['battery_charged']:>5.2f}  "
                f"║ {data['battery_discharged']:>5.2f}  "
                f"║ {solar_to_battery:>5.2f}  "
                f"║ {grid_to_battery:>5.2f} "
                f"║ {battery_soc_end:>4.0f} ║"
            )
            lines.append(row)

        # Add totals and close table
        lines.extend(
            [
                "╠════════╬════════╬════════╬════════╬════════╬════════╬════════╬════════╬════════╬════════╬═══════╬══════╣",
                f"║ TOTAL  ║ {totals['total_solar']:>5.1f}  ║ {totals['total_grid_import']:>5.1f}  ║ {totals['total_solar'] + totals['total_grid_import']:>6.1f} "
                f"║ {totals['total_consumption']:>5.1f}  ║ {totals['total_grid_export']:>5.1f}  ║ {0.0:>5.1f}  "
                f"║ {totals['total_battery_charged']:>5.1f}  ║ {totals['total_battery_discharged']:>5.1f}  ║ {0.0:>5.1f}  ║ {0.0:>5.1f} ║      ║",
                "╚════════╩════════╩════════╩════════╩════════╩════════╩════════╩════════╩════════╩════════╩═══════╩══════╝",
                "\nEnergy Balance Summary (★ indicates predicted values):",
                f"  Total Energy In: {totals['total_solar'] + totals['total_grid_import']:.2f} kWh",
                f"  Total Energy Out: {totals['total_consumption'] + totals['total_grid_export']:.2f} kWh",
                f"  Battery Net Change: {totals['battery_net_change']:.2f} kWh",
                "",
            ]
        )

        logger.info("\n".join(lines))

    def log_system_startup(self) -> None:
        """Log system startup information"""
        try:
            # Log battery configuration
            self._log_battery_system_config()

            # Log energy balance using the new components
            self._log_energy_balance()

        except Exception as e:
            logger.error(f"Failed to log system startup: {e}")
