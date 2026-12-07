"""Growatt GEN4 TOU adapter with the existing BESS controller method names.

Register evidence: wills106/homeassistant-solax-modbus tag 2026.10.01,
commit 5845a931b2ec475e001aac73dc5c2cf03f00dddf, plugin_growatt.py.
This evidence is NOT confirmation of the connected inverter's model/firmware.
No serial client is created here. The caller supplies an IO implementation.
"""

from dataclasses import dataclass
import math
from threading import RLock
from typing import Protocol


class RegisterIO(Protocol):
    """Addresses are zero-based holding-register PDU addresses.

    write_single uses FC06; write_multiple uses FC16. Implementations must
    raise on timeout, Modbus exception, bad response or truncated data.
    The adapter does not retry an ambiguous write automatically.
    """

    def read_holding(self, address: int, count: int) -> list[int]: ...
    def write_single(self, address: int, value: int) -> None: ...
    def write_multiple(self, address: int, values: list[int]) -> None: ...


class ReadbackError(RuntimeError):
    """A write was not confirmed; hardware state must be treated as unknown."""


def peak_limit_word(value):
    """GEN4 peak limits: 0..100 kW in exact 0.1 kW steps."""
    if (type(value) not in (int, float) or not math.isfinite(value)
            or not 0 <= value <= 100
            or not math.isclose(value * 10, round(value * 10), abs_tol=1e-8, rel_tol=0)):
        raise ValueError('Effektgränsen måste vara 0–100 kW i steg om 0,1 kW')
    return round(value * 10)


def _word(value: int) -> int:
    if type(value) is not int or not 0 <= value <= 65535:
        raise ValueError(f"Invalid unsigned register word: {value!r}")
    return value


def _time(value: str) -> int:
    # Existing BESS supplies HH:MM; HA may return HH:MM:00.
    if not isinstance(value, str):
        raise ValueError("Time must be HH:MM or HH:MM:00")
    parts = value.split(":")
    if len(parts) == 3 and parts[2] == "00":
        parts.pop()
    if len(parts) != 2 or any(len(p) != 2 or not p.isascii() or not p.isdigit() for p in parts):
        raise ValueError(f"Invalid time: {value!r}")
    hour, minute = map(int, parts)
    if hour > 23 or minute > 59:
        raise ValueError(f"Invalid time: {value!r}")
    return hour * 256 + minute


def _format_time(word: int) -> str:
    hour, minute = divmod(word, 256)
    result = f"{hour:02}:{minute:02}"
    _time(result)
    return result


@dataclass(frozen=True)
class TouSegment:
    segment_id: int
    batt_mode: str
    start_time: str
    end_time: str
    enabled: bool

    def encode(self) -> list[int]:
        _slot_address(self.segment_id)
        if type(self.enabled) is not bool:
            raise ValueError("enabled must be bool")
        mode = {"load_first": 0, "battery_first": 0x2000, "grid_first": 0x4000}
        if self.batt_mode not in mode:
            raise ValueError(f"Unknown TOU mode: {self.batt_mode!r}")
        begin, end = _time(self.start_time), _time(self.end_time)
        if end < begin:
            raise ValueError("TOU must not wrap midnight; use 23:59 at day end")
        return [begin | mode[self.batt_mode] | (0x8000 if self.enabled else 0), end]

    @classmethod
    def decode(cls, segment_id: int, words: list[int]) -> "TouSegment":
        _slot_address(segment_id)
        if len(words) != 2:
            raise ValueError("TOU requires exactly two words")
        begin, end = map(_word, words)
        # Preserve upstream decoding: Grid First takes precedence if both bits
        # are set. Disable uses original raw words and preserves all other bits.
        mode = "grid_first" if begin & 0x4000 else "battery_first" if begin & 0x2000 else "load_first"
        return cls(segment_id, mode, _format_time(begin & 0x1FFF),
                   _format_time(end), bool(begin & 0x8000))


# Not contiguous: slots 5-9 skip EMS charging/SOC registers 3047-3049.
_TOU_ADDRESSES = (3038, 3040, 3042, 3044, 3050, 3052, 3054, 3056, 3058)


def _slot_address(slot: int) -> int:
    if type(slot) is not int or not 1 <= slot <= 9:
        raise ValueError("TOU slot must be 1..9")
    return _TOU_ADDRESSES[slot - 1]


class LocalGrowattAdapter:
    """BESS-compatible TOU/rate/SOC subset, read-only unless explicitly enabled.

    Use only with a single shared IO owner. The lock spans write and readback,
    and disable's read/modify/write. It cannot protect against another process
    or another physical bus master. Serial IO is supplied by cm10.rtu_server
    inside the single UART owner.
    """

    def __init__(self, io: RegisterIO, *, allow_writes: bool = False):
        if type(allow_writes) is not bool:
            raise ValueError("allow_writes must be bool")
        self._io = io
        self._allow_writes = allow_writes
        self._lock = RLock()

    def _read(self, address: int, count: int = 1) -> list[int]:
        values = self._io.read_holding(address, count)
        if len(values) != count:
            raise ValueError(f"Short register response at {address}")
        return [_word(v) for v in values]

    def _write(self, address: int, words: list[int], *, multiple: bool = False) -> None:
        if not self._allow_writes:
            raise PermissionError("CM10 adapter is read-only")
        if multiple:
            self._io.write_multiple(address, words)
        else:
            self._io.write_single(address, words[0])
        if self._read(address, len(words)) != words:
            raise ReadbackError(f"Register readback mismatch at {address}")

    def set_tou_segment_via_entities(self, segment_id: int, batt_mode: str,
                                     start_time: str, end_time: str, enabled: bool) -> None:
        """Compatibility name; no HA entities are accessed."""
        words = TouSegment(segment_id, batt_mode, start_time, end_time, enabled).encode()
        with self._lock:
            self._write(_slot_address(segment_id), words, multiple=True)

    def disable_tou_segment_via_entities(self, segment_id: int) -> None:
        """Load First: clear enable only; preserve stored mode and time words."""
        address = _slot_address(segment_id)
        with self._lock:
            if not self._allow_writes:
                raise PermissionError("CM10 adapter is read-only")
            words = self._read(address, 2)
            words[0] &= ~0x8000
            self._write(address, words, multiple=True)

    def read_tou_segments_from_entities(self) -> list[dict]:
        with self._lock:
            # Never turn a failed read into an empty/default schedule.
            return [vars(TouSegment.decode(slot, self._read(address, 2)))
                    for slot, address in enumerate(_TOU_ADDRESSES, 1)]

    def _get_percent(self, address: int, minimum: int = 0) -> int:
        with self._lock:
            value = self._read(address)[0]
            if not minimum <= value <= 100:
                raise ValueError(f"Invalid percentage at {address}: {value}")
            return value

    def _set_percent(self, address: int, value: int, minimum: int = 0) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= 100 or int(value) != value:
            raise ValueError(f"Percentage must be an integer in {minimum}..100")
        with self._lock:
            self._write(address, [int(value)])

    def get_charging_power_rate(self):
        return self._get_percent(3047)

    def set_bdc_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("BDC enabled must be bool")
        with self._lock:
            self._write(0, [3 if enabled else 2])

    def set_charging_power_rate(self, rate):
        self._set_percent(3047, rate)

    def get_discharging_power_rate(self):
        return self._get_percent(3036)

    def set_discharging_power_rate(self, rate):
        self._set_percent(3036, rate)

    def get_charge_stop_soc(self):
        return self._get_percent(3048, 11)

    def set_charge_stop_soc(self, value):
        self._set_percent(3048, value, 11)

    def get_discharge_stop_soc(self):
        # On-grid variant. 3037 is off-grid and must not be substituted.
        return self._get_percent(3067, 10)

    def set_discharge_stop_soc(self, value):
        self._set_percent(3067, value, 10)

    def grid_charge_enabled(self):
        with self._lock:
            value = self._read(3049)[0]
            if value not in (0, 1):
                raise ValueError(f"Unknown grid-charge state: {value}")
            return bool(value)

    def set_grid_charge(self, enable):
        if type(enable) is not bool:
            raise ValueError("Grid-charge enable must be bool")
        with self._lock:
            self._write(3049, [int(enable)])

    def set_peak_limits(self, import_kw=None, export_kw=None):
        if import_kw is None and export_kw is None:
            raise ValueError('Ingen effektgräns angiven')
        # Validate both before entering any writes; read back every update.
        words = [(address, peak_limit_word(value)) for address, value in
                 ((3307, import_kw), (3308, export_kw)) if value is not None]
        with self._lock:
            for address, word in words:
                if self._read(address) != [word]:
                    self._write(address, [word])

    def set_growatt_export_limit(self, curtail, limit_kw=13):
        if type(curtail) is not bool:
            raise ValueError("curtail must be bool")
        word = peak_limit_word(limit_kw)
        with self._lock:
            self._write(3308, [0 if curtail else word])
