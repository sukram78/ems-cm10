"""Verified MID15KTL3-XH DN1.0 register subset, zero-based PDU addresses.

Evidence: pinned wills106 plugin_growatt.py plus physical read/HA comparisons.
No VPP or export-mode writes. Export numeric limit preserves current 0/13 kW.
"""
from cm10.growatt import LocalGrowattAdapter

INPUT_BLOCKS = ((3051,4),(3069,10),(3127,6),(3027,9))
BMS_AWAKE_MODULES_REGISTER = 4078
HOLDING_BLOCKS = ((0,1),(9,5),(3036,10),(3047,10),(3057,3),(3067,1),(3307,2))
ENERGY_ADDRESSES = {'lifetime_system_production':3051, 'lifetime_solar_energy':3053,
                    'lifetime_import_from_grid':3069, 'lifetime_export_to_grid':3073,
                    'lifetime_load_consumption':3077, 'lifetime_battery_discharged':3127,
                    'lifetime_battery_charged':3131}
EXTRA_UNITS = {key:'kWh' for key in ENERGY_ADDRESSES} | {
    'current_l1':'A','current_l2':'A','current_l3':'A',
    'battery_charging_power_rate':'%','battery_discharging_power_rate':'%',
    'battery_charge_stop_soc':'%','battery_discharge_stop_soc':'%',
    'grid_charge':None,'growatt_peak_import_limit':'kW','growatt_export_limit_value':'kW',
    'battery_awake_modules':None}


def decode_awake_modules(word):
    """Growatt BMS 1 Awake Modules, signed word with SolaX's 0.02 scale."""
    if word is None or not 0 <= word < 0x8000:
        return None
    return round(word * 0.02)


class SnapshotRegisters:
    def __init__(self, words):
        self.words = {int(k):v for k,v in words.items()}

    def read_holding(self, address, count):
        return [self.words[address+i] for i in range(count)]


def decode_firmware(holding):
    firmware=b''.join(holding[a].to_bytes(2,'big') for a in range(9,14)).decode('ascii').rstrip('\0 ')
    # This unit changes ONLY the two-character prefix to "xx" when battery
    # SOC becomes 0 in standby. Require the same verified version/build tail.
    if firmware not in ('DN1.0\0ZBDC','xx1.0\0ZBDC'):
        raise ValueError('Unexpected inverter firmware profile')
    return {'firmware':firmware,'firmware_identity':'DN1.0\0ZBDC',
            'firmware_prefix_state':'standby_marker' if firmware.startswith('xx') else 'identified'}


def decode_extended(inputs, holding):
    for words in (inputs, holding):
        if any(type(v) is not int or not 0 <= v <= 65535 for v in words.values()):
            raise ValueError('Invalid register word')
    io = SnapshotRegisters(holding)
    adapter = LocalGrowattAdapter(io)
    values = {key:round(((inputs[a]<<16)|inputs[a+1])*0.1,1) for key,a in ENERGY_ADDRESSES.items()}
    values.update({f'current_l{i}':round((inputs[a] if inputs[a]<32768 else inputs[a]-65536)*0.1,1)
                   for i,a in enumerate((3027,3031,3035),1)})
    values.update(battery_charging_power_rate=adapter.get_charging_power_rate(),
                  battery_discharging_power_rate=adapter.get_discharging_power_rate(),
                  battery_charge_stop_soc=adapter.get_charge_stop_soc(),
                  battery_discharge_stop_soc=adapter.get_discharge_stop_soc(),
                  grid_charge='Enabled' if adapter.grid_charge_enabled() else 'Disabled',
                  battery_awake_modules=decode_awake_modules(inputs.get(BMS_AWAKE_MODULES_REGISTER)),
                  growatt_peak_import_limit=holding[3307]*0.1,
                  growatt_export_limit_value=holding[3308]*0.1)
    firmware=decode_firmware(holding)
    if not 0 <= values['growatt_peak_import_limit'] <= 100 or not 0 <= values['growatt_export_limit_value'] <= 100:
        raise ValueError('Implausible power limit')
    return {'values':values, 'segments':adapter.read_tou_segments_from_entities(),
            **firmware, 'holding':{str(k):v for k,v in holding.items()}}
