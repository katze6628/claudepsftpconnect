#!/usr/bin/env python3
"""
ps5-discover - vangt het UDP-baken van ftp_payload op en geeft het IP van de PS5.

De payload broadcast elke 2 sec "PS5FS:<ftp-poort>" op UDP-poort 1338.
Dit hulpje luistert daarnaar en print het IP (en de poort) van de console,
zodat je ps5fs.py meteen met het juiste IP kunt draaien. Raakt ps5fs.py niet aan.

Gebruik:
    ./ps5-discover.py                 # wacht op de PS5, print IP + poort
    ./ps5-discover.py --export        # print alleen 'export PS5_IP=...'
    eval "$(./ps5-discover.py --export)" && ./ps5fs.py ls /   # in één keer
    ./ps5-discover.py --json          # machine-leesbaar
"""
import argparse
import json
import socket
import sys

BEACON_PORT = 1338
MAGIC = "PS5FS:"


def discover(timeout, beacon_port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    except OSError:
        pass
    s.bind(("", beacon_port))
    if timeout:
        s.settimeout(timeout)
    while True:
        data, addr = s.recvfrom(64)
        text = data.decode("latin-1", "replace").strip()
        if text.startswith(MAGIC):
            rest = text[len(MAGIC):]
            try:
                ftp_port = int(rest)
            except ValueError:
                ftp_port = 1337
            return {"ip": addr[0], "ftp_port": ftp_port}


def main(argv=None):
    p = argparse.ArgumentParser(prog="ps5-discover")
    p.add_argument("--export", action="store_true", help="print alleen de export-regel")
    p.add_argument("--json", action="store_true", help="JSON-uitvoer")
    p.add_argument("--timeout", type=float, default=0, help="seconden wachten (0 = oneindig)")
    p.add_argument("--beacon-port", type=int, default=BEACON_PORT)
    args = p.parse_args(argv)

    if not (args.export or args.json):
        print(f"Wachten op PS5-baken op UDP-poort {args.beacon_port} ...", file=sys.stderr)
    try:
        r = discover(args.timeout or None, args.beacon_port)
    except socket.timeout:
        print("Geen baken ontvangen (timeout). Draait de payload op de PS5?", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(r))
    elif args.export:
        print(f"export PS5_IP={r['ip']}; export PS5_FTP_PORT={r['ftp_port']}")
    else:
        print(f"PS5 gevonden: {r['ip']}  (FTP-poort {r['ftp_port']})", file=sys.stderr)
        print(r["ip"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
