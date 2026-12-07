"""Apply the EMS indicator state using Linux LED timers."""

import json
import os
import signal
import stat
import sys
from pathlib import Path
from threading import Event


def read_pattern(path, boot_id):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return None
            state = json.loads(source.read(4096))
        if state["boot_id"] == boot_id:
            return {
                0: ("green", 1000, 2000),
                1: ("red", 1000, 2000),
                2: ("red", 500, 500),
            }.get(state["level"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def apply_pattern(leds, pattern):
    for led in leds.values():
        (led / "trigger").write_text("none\n")
        (led / "brightness").write_text("0\n")
    if pattern is not None:
        color, on_ms, off_ms = pattern
        led = leds[color]
        (led / "trigger").write_text("timer\n")
        (led / "delay_on").write_text(f"{on_ms}\n")
        (led / "delay_off").write_text(f"{off_ms}\n")


def main():
    path = Path(sys.argv[1])
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    leds = {color: Path(f"/sys/class/leds/cm10:{color}:indicator")
            for color in ("green", "red")}
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    previous = object()
    try:
        while not stop.is_set():
            pattern = read_pattern(path, boot_id)
            if pattern != previous:
                apply_pattern(leds, pattern)
                previous = pattern
            stop.wait(0.5)
    finally:
        apply_pattern(leds, None)


if __name__ == "__main__":
    main()
