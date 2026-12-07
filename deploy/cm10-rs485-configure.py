#!/usr/bin/python3
"""Configure the CM10 UART using the supported Linux RS485 interface."""
import array
import fcntl
import json
import os
from pathlib import Path
import termios

DEVICE = '/dev/cm10-rs485'
TIOCGRS485 = 0x542e
TIOCSRS485 = 0x542f


def main():
    fd = os.open(DEVICE, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attr = termios.tcgetattr(fd)
        attr[0] = 0
        attr[1] = 0
        attr[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attr[3] = 0
        attr[4] = termios.B9600
        attr[5] = termios.B9600
        attr[6][termios.VMIN] = 0
        attr[6][termios.VTIME] = 10
        termios.tcsetattr(fd, termios.TCSANOW, attr)
        requested = array.array('I', [3, 0, 0, 0, 0, 0, 0, 0])
        if requested.itemsize != 4:
            raise RuntimeError('Unexpected serial_rs485 word size')
        fcntl.ioctl(fd, TIOCSRS485, requested, True)
        actual = array.array('I', [0] * 8)
        fcntl.ioctl(fd, TIOCGRS485, actual, True)
        if actual[0] != 3 or actual[1] != 0 or actual[2] != 0:
            raise RuntimeError('RS485 readback differs from requested settings: ' + str(list(actual)))
        print(json.dumps({'device': DEVICE, 'kernel_device': str(Path(DEVICE).resolve()),
                          'flags': actual[0], 'baudrate': 9600, 'format': '8N1',
                          'delay_before_ms': actual[1], 'delay_after_ms': actual[2]}))
    finally:
        os.close(fd)


if __name__ == '__main__':
    main()
