"""Send HCI commands over H4 UART in a loop and count missing or corrupted responses.

Usage: python3 hci_stress.py <port> [<port> ...] [-n COUNT] [--baud BAUD] [--seed SEED]

Every given port is probed with HCI Reset, and the first one that answers is used.
A command fails if no matching Command Complete arrives within 1 second.
"""

import argparse
import collections
import random
import struct
import time

import serial

CMDS = [
    ("Reset", 0x0C03, b""),
    ("Set_Event_Mask", 0x0C01, bytes.fromhex("ffffffffffff3f20")),
    ("LE_Set_Event_Mask", 0x2001, bytes.fromhex("1f00000000000000")),
    ("LE_Read_Buffer_Size", 0x2002, b""),
    ("Read_Local_Version", 0x1001, b""),
    ("Read_BD_ADDR", 0x1009, b""),
    ("LE_Set_Adv_Data", 0x2008, bytes([31]) + bytes(range(31))),
]

# Idle gaps before each command. The failures need the UART to go idle between packets.
GAPS_S = [0, 0, 0.001, 0.005, 0.02, 0.1]


def read_exact(ser, n, deadline):
    buf = bytearray()
    while len(buf) < n:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        ser.timeout = remaining
        buf += ser.read(n - len(buf))
    return bytes(buf)


def send_cmd(ser, opcode, params, timeout):
    ser.write(struct.pack("<BHB", 1, opcode, len(params)) + params)
    deadline = time.monotonic() + timeout
    while True:
        hdr = read_exact(ser, 3, deadline)
        if hdr is None:
            return "timeout", b""
        if hdr[0] != 0x04:
            return "bad_h4_type", hdr
        payload = read_exact(ser, hdr[2], deadline)
        if payload is None:
            return "timeout_in_event", hdr
        if hdr[1] == 0x0E and len(payload) >= 4:
            op = struct.unpack_from("<H", payload, 1)[0]
            if op != opcode:
                return "wrong_opcode", hdr + payload
            return ("ok" if payload[3] == 0 else "status_0x%02x" % payload[3]), payload
        # Other events (for example Hardware Error after a resync) are skipped.


def resync(ser):
    time.sleep(0.2)
    ser.reset_input_buffer()
    send_cmd(ser, 0x0C03, b"", 1.0)
    ser.reset_input_buffer()


def find_port(ports, baud):
    for port in ports:
        with serial.Serial(port, baud, rtscts=True, timeout=0.5) as ser:
            time.sleep(0.2)
            ser.reset_input_buffer()
            result, _ = send_cmd(ser, 0x0C03, b"", 0.5)
            print(f"probe {port}: {result}")
            if result == "ok":
                return port
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ports", nargs="+")
    parser.add_argument("-n", type=int, default=1000)
    parser.add_argument("--baud", type=int, default=1000000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    port = find_port(args.ports, args.baud)
    if port is None:
        print("RESULT: no port answered HCI Reset")
        return

    rng = random.Random(args.seed)
    counts = collections.Counter()
    first_errors = []
    with serial.Serial(port, args.baud, rtscts=True) as ser:
        ser.reset_input_buffer()
        for i in range(args.n):
            name, opcode, params = rng.choice(CMDS)
            time.sleep(rng.choice(GAPS_S))
            result, data = send_cmd(ser, opcode, params, 1.0)
            counts[result] += 1
            if result != "ok":
                if len(first_errors) < 10:
                    first_errors.append(f"#{i} {name}: {result} {data.hex()}")
                resync(ser)

    print(f"port {port}, {args.n} commands")
    for result, count in sorted(counts.items()):
        print(f"  {result}: {count}")
    for line in first_errors:
        print("  " + line)
    errors = args.n - counts["ok"]
    print(f"RESULT: {errors} of {args.n} commands failed")


if __name__ == "__main__":
    main()
