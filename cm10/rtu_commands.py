"""Narrow BESS command contract; simulated register plans share the real adapter."""
import json
import math
import stat
import time
from pathlib import Path

from cm10.growatt import LocalGrowattAdapter
from cm10.extended_profile import SnapshotRegisters

OPERATIONS = frozenset(('set_bdc_enabled','set_charging_power_rate','set_discharging_power_rate',
    'set_charge_stop_soc','set_discharge_stop_soc','set_grid_charge',
    'set_peak_limits','set_growatt_export_limit','set_tou_segment_via_entities','disable_tou_segment_via_entities'))
TOU_ADDRESSES = frozenset((3038,3040,3042,3044,3050,3052,3054,3056,3058))
SINGLE_RANGES = {0:(2,3),3036:(0,100),3047:(0,100),3048:(11,100),3049:(0,1),3067:(10,100),3307:(0,1000),3308:(0,1000)}


def validate_write(address, words, multiple):
    if any(type(v) is not int or not 0 <= v <= 65535 for v in words):
        raise ValueError('Invalid write words')
    if multiple:
        if address not in TOU_ADDRESSES or len(words) != 2:
            raise PermissionError('Only two-word TOU updates may use FC16')
        from cm10.growatt import TouSegment
        TouSegment.decode(1, words)
    else:
        limits = SINGLE_RANGES.get(address)
        if len(words) != 1 or limits is None or not limits[0] <= words[0] <= limits[1]:
            raise PermissionError('Register/value outside verified write subset')


class WritePermit:
    """Absent CLI path means writes cannot be enabled by creating a file."""
    def __init__(self, path=None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock

    def require(self):
        if self.path is None:
            raise PermissionError('Modbus writes are disabled at service startup')
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise PermissionError('Write permit must be a root-owned regular file without group/other writes')
        permit = json.loads(self.path.read_text())
        if not isinstance(permit,dict):
            raise PermissionError('Write permit must be an object')
        until = permit.get('valid_until_unix')
        timed = (type(until) in (int,float) and math.isfinite(until)
                 and 0 < until - self.clock() <= 1800)
        commissioned = until is None and permit.get('commissioned') is True
        if (permit.get('armed') is not True or permit.get('ha_bess_paused') is not True
                or permit.get('profile') != 'growatt_gen4_dn1'
                or not (timed or commissioned)):
            raise PermissionError('Write permit is unarmed, expired or invalid')


class PlanRegisters(SnapshotRegisters):
    def __init__(self, words):
        super().__init__(words)
        self.writes = []

    def _write(self, address, words, multiple):
        validate_write(address, words, multiple)
        self.writes.append({'function':16 if multiple else 6,'address':address,'words':list(words)})
        self.words.update({address+i:v for i,v in enumerate(words)})

    def write_single(self, address, value):
        self._write(address,[value],False)

    def write_multiple(self, address, values):
        self._write(address,values,True)


def invoke(io, operation, arguments):
    if operation not in OPERATIONS or not isinstance(arguments,dict):
        raise PermissionError('Unsupported CM10 operation')
    return getattr(LocalGrowattAdapter(io,allow_writes=True),operation)(**arguments)


def plan(snapshot, operation, arguments):
    io = PlanRegisters(snapshot['extended']['holding'])
    invoke(io,operation,arguments)
    return io.writes


def validate_request(request, now=None):
    now = time.monotonic() if now is None else now
    expiry = request.get('expires_monotonic')
    if (request.get('mode') not in ('preview','execute')
            or request.get('operation') not in OPERATIONS
            or not isinstance(request.get('arguments'),dict)
            or not isinstance(request.get('id'),str) or not 1 <= len(request['id']) <= 64
            or type(expiry) not in (int,float) or not math.isfinite(expiry)
            or not 0 < expiry-now <= 10):
        raise ValueError('Invalid, expired or unsupported CM10 command')
