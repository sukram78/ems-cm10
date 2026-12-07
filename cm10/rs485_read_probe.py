"""One explicitly addressed, read-only Modbus RTU request on the host UART.

No discovery broadcast, retries, register writes or permanent serial changes.
Requires Linux, pymodbus==3.11.4 and pyserial==3.5 in a separate tools venv.
"""

import argparse
import fcntl
import json
import logging
import os
import struct
import termios
import time

from pymodbus.client import ModbusSerialClient

from cm10.modbus_read_guard import read_only_packet_guard


def rs485_flags(fd):
    return struct.unpack("8I", fcntl.ioctl(fd, 0x542E, bytes(32)))[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="/dev/cm10-rs485")
    parser.add_argument("--baud", type=int, required=True)
    parser.add_argument("--parity", choices=("N", "E", "O"), required=True)
    parser.add_argument("--stopbits", type=int, choices=(1, 2), required=True)
    parser.add_argument("--device-id", type=int, required=True)
    parser.add_argument("--function", choices=("input", "holding"), required=True)
    parser.add_argument("--register", type=int, required=True)
    parser.add_argument("--count", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.device_id <= 247 or not 0 <= args.register <= 65535 or not 1 <= args.count <= 10 or args.register + args.count > 65536:
        parser.error("Use a unicast device 1..247 and 1..10 valid register addresses")
    if args.baud not in (2400, 4800, 9600, 19200, 38400, 57600, 115200):
        parser.error("Unsupported baudrate")
    logging.getLogger("pymodbus").setLevel(logging.CRITICAL)
    fd = os.open(args.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        original = termios.tcgetattr(fd)
        flags = rs485_flags(fd)
    finally:
        os.close(fd)
    if flags & 3 != 3:
        raise RuntimeError("Expected preconfigured Linux RS485 enabled/RTS-on-send")
    transmitted = []

    def trace(sent, data):
        data = read_only_packet_guard(sent, data)
        if sent:
            transmitted.append(data.hex())
        return data

    client = ModbusSerialClient(args.port, baudrate=args.baud, bytesize=8,
                               parity=args.parity, stopbits=args.stopbits,
                               timeout=1.2, retries=0, trace_packet=trace)
    report = {"port": args.port, "baud": args.baud, "format": f"8{args.parity}{args.stopbits}",
              "device_id": args.device_id, "function": args.function,
              "register": args.register, "count": args.count,
              "rs485_flags_before": flags, "valid_reply": False}
    started = time.monotonic()
    try:
        if not client.connect():
            raise RuntimeError("Could not open serial port")
        fcntl.ioctl(client.socket.fileno(), termios.TIOCEXCL)
        reader = client.read_input_registers if args.function == "input" else client.read_holding_registers
        response = reader(args.register, count=args.count, device_id=args.device_id)
        report["valid_reply"] = response is not None
        if response is not None and response.isError():
            report["modbus_exception"] = getattr(response, "exception_code", None)
        elif response is not None:
            report["registers"] = response.registers
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        report["error"] = str(exc)[:220]
    finally:
        if client.socket is not None:
            try:
                fcntl.ioctl(client.socket.fileno(), termios.TIOCNXCL)
            except OSError:
                pass
        client.close()
        fd = os.open(args.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            termios.tcsetattr(fd, termios.TCSANOW, original)
            report["serial_settings_restored"] = termios.tcgetattr(fd) == original
            report["rs485_flags_after"] = rs485_flags(fd)
        finally:
            os.close(fd)
    report["elapsed_s"] = round(time.monotonic() - started, 3)
    report["transmitted_frames"] = transmitted
    print(json.dumps(report))
    raise SystemExit(0 if report.get("registers") is not None else 2)


if __name__ == "__main__":
    main()
