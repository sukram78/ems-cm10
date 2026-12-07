"""Single UART owner: default read-only polling and previewed BESS commands."""

import argparse
import fcntl
import json
import logging
import os
import signal
import tempfile
import termios
import time
from datetime import datetime, timezone
from pathlib import Path

from pymodbus.client import ModbusSerialClient

from cm10.rs485_read_probe import rs485_flags
from cm10.rs485_history import PollHistory
from cm10.rs485_snapshot import SnapshotReader, current_boot_id, decode_measurements
from cm10.extended_profile import BMS_AWAKE_MODULES_REGISTER, INPUT_BLOCKS, HOLDING_BLOCKS, decode_extended
from cm10.rtu_commands import WritePermit
from cm10.rtu_server import CommandServer, SerialRegisterIO, packet_guard
from cm10.soc_filter import SocFilter


def publish(path, data):
    fd, temporary = tempfile.mkstemp(prefix=".telemetry-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", default="/dev/cm10-rs485")
    parser.add_argument("--write-permit-file", type=Path, default=None)
    args = parser.parse_args()
    history_path = Path("/var/lib/cm10-rs485-history/polls.sqlite3")
    history = PollHistory(history_path) if history_path.parent.is_dir() else None
    soc_filter = SocFilter('/var/lib/cm10-soc/state.json')
    os.umask(0o077)
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = (args.output.parent / ".reader.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("pymodbus").setLevel(logging.CRITICAL)
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    fd = os.open(args.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        original = termios.tcgetattr(fd)
        flags = rs485_flags(fd)
    finally:
        os.close(fd)
    if flags & 3 != 3:
        raise RuntimeError("CM10 kernel RS485 direction configuration is missing")
    functions = set()
    permit = WritePermit(args.write_permit_file)

    def trace(sent, data):
        packet_guard(sent, data, permit)
        if sent:
            functions.add(data[1])
        return data

    client = ModbusSerialClient(args.port, baudrate=9600, bytesize=8, parity="N", stopbits=1,
                               timeout=1.2, retries=0, trace_packet=trace)
    boot_id = current_boot_id()
    previous_status = None
    sequence = 0
    server = CommandServer(args.output.parent/'commands.sock',SnapshotReader(args.output),
                           SerialRegisterIO(client,permit),args.output.parent/'commands.jsonl',permit)
    try:
        while running:
            started = time.monotonic()
            sequence += 1
            functions.clear()
            snapshot = {"schema": 2, "profile": "growatt_gen4_dn1", "boot_id": boot_id,
                        "monotonic_s": started, "timestamp": datetime.now(timezone.utc).isoformat(),
                        "read_only": True, "sequence": sequence, "device_id": 1,
                        "baud": 9600, "format": "8N1", "function_codes": [4]}
            values,inputs,holding={},{},{}
            failure_kind = "Serial connection"
            try:
                if not client.connect():
                    raise RuntimeError("Serial connection unavailable")
                fcntl.ioctl(client.socket.fileno(), termios.TIOCEXCL)

                def read(address, count):
                    nonlocal failure_kind
                    failure_kind = f"FC04 · {address}"
                    result = client.read_input_registers(address, count=count, device_id=1)
                    if result is None or result.isError() or len(result.registers) != count:
                        raise RuntimeError("Incomplete/exception Modbus reply")
                    return result.registers

                values = decode_measurements(read(1, 2), read(3041, 6), read(3171, 1), read(3178, 4))
                inputs = {a+i:v for a,n in INPUT_BLOCKS for i,v in enumerate(read(a,n))}
                holding = {}
                for a,n in HOLDING_BLOCKS:
                    failure_kind = f"FC03 · {a}"
                    reply = client.read_holding_registers(a,count=n,device_id=1)
                    if reply is None or reply.isError() or len(reply.registers)!=n:
                        raise RuntimeError('Incomplete holding-register reply')
                    holding.update({a+i:v for i,v in enumerate(reply.registers)})
                try:
                    inputs[BMS_AWAKE_MODULES_REGISTER] = read(BMS_AWAKE_MODULES_REGISTER, 1)[0]
                except Exception:
                    # The display/energy accounting signal is optional; the
                    # other verified registers keep their own health state.
                    logging.debug("BMS module status unavailable", exc_info=True)
                failure_kind = "Telemetry validation"
                extended = decode_extended(inputs,holding)
                if not 0 <= values["battery_soc"] <= 100 or any(not 0 <= value <= 1_000_000 for value in values.values()):
                    raise RuntimeError("Implausible inverter telemetry")
                try:
                    permit.require()
                    armed = True
                except (OSError,ValueError,PermissionError):
                    armed = False
                snapshot.update(status="ok", values=values, function_codes=sorted(functions),
                                inputs=inputs,holding=holding,extended=extended,
                                writes_armed=armed,soc_filter=soc_filter.observe(values['battery_soc']))
            except Exception as exc:
                snapshot.update(status="error", values={}, error_type=type(exc).__name__,
                                error=str(exc)[:240],diagnostic_values=values,
                                diagnostic_inputs=inputs,diagnostic_holding=holding,
                                function_codes=sorted(functions))
            snapshot["poll_duration_s"] = round(time.monotonic() - started, 3)
            publish(args.output, snapshot)
            if history is not None:
                history.observe(snapshot["timestamp"], failure_kind if snapshot["status"] == "error" else None,
                                lambda rows: publish(args.output.parent / "history.json", rows))
            if snapshot["status"] != previous_status:
                print("RS485 telemetry status:", snapshot["status"], flush=True)
                previous_status = snapshot["status"]
            delay = max(0, 5 - (time.monotonic() - started))
            until = time.monotonic() + delay
            while running and time.monotonic() < until:
                server.serve_once(min(0.2, max(0.001, until - time.monotonic())))
    finally:
        server.close()
        if client.socket is not None:
            try:
                fcntl.ioctl(client.socket.fileno(), termios.TIOCNXCL)
            except OSError:
                pass
        client.close()
        fd = os.open(args.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            termios.tcsetattr(fd, termios.TCSANOW, original)
        finally:
            os.close(fd)
        lock.close()


if __name__ == "__main__":
    main()
