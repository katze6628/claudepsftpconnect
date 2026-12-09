#!/usr/bin/env python3
"""
ps5-discover - catches the UDP beacon from ftp_payload and reports the PS5's IP.

The payload broadcasts "PS5FS:<ftp-port>" every 2 seconds on UDP port 1338.
This helper listens for it and prints the console's IP (and port), so you can
run ps5fs.py with the right IP right away. Does not touch ps5fs.py.

Usage:
    ./ps5-discover.py                 # wait for the PS5, print IP + port
    ./ps5-discover.py --export        # print only 'export PS5_IP=...'
    eval "$(./ps5-discover.py --export)" && ./ps5fs.py ls /   # all in one
    ./ps5-discover.py --json          # machine-readable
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
    p.add_argument("--export", action="store_true", help="print only the export line")
    p.add_argument("--json", action="store_true", help="JSON output")
    p.add_argument("--timeout", type=float, default=0, help="seconds to wait (0 = forever)")
    p.add_argument("--beacon-port", type=int, default=BEACON_PORT)
    args = p.parse_args(argv)

    if not (args.export or args.json):
        print(f"Waiting for PS5 beacon on UDP port {args.beacon_port} ...", file=sys.stderr)
    try:
        r = discover(args.timeout or None, args.beacon_port)
    except socket.timeout:
        print("No beacon received (timeout). Is the payload running on the PS5?", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(r))
    elif args.export:
        print(f"export PS5_IP={r['ip']}; export PS5_FTP_PORT={r['ftp_port']}")
    else:
        print(f"PS5 found: {r['ip']}  (FTP port {r['ftp_port']})", file=sys.stderr)
        print(r["ip"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
