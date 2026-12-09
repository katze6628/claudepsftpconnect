#!/usr/bin/env python3
"""
ps5fs - filesystem and payload access for a jailbroken PS5 (Relapse/etaHEN etc.)

Python standard library only. No pip needed. Works on Linux (and elsewhere).

The PS5 runs an FTP server payload (e.g. etaHEN / ps5-ftp) that exposes the
whole filesystem, usually on port 1337, and an ELF loader on port 9021.
This tool is the client side that talks to it.

Usage:
    export PS5_IP=192.168.1.xx          # or pass --host with each command
    ./ps5fs.py info
    ./ps5fs.py ls /
    ./ps5fs.py tree /mnt/sandbox -d 2
    ./ps5fs.py get /system/xxx.txt ./xxx.txt
    ./ps5fs.py pull /user/home ./backup-home     # recursive backup
    ./ps5fs.py put ./homebrew.elf /data/homebrew.elf
    ./ps5fs.py push ./payloads /data/payloads     # recursive upload
    ./ps5fs.py payload ./elfldr.elf               # send ELF to the loader (port 9021)
    ./ps5fs.py shell                              # interactive browser
    ./ps5fs.py test                              # self / connection test
    ./ps5fs.py --json ls /                        # machine-readable output

Every command accepts:
    --host IP         (default $PS5_IP)
    --port N          FTP port (default 1337 or $PS5_FTP_PORT)
    --payload-port N  ELF loader port (default 9021 or $PS5_PAYLOAD_PORT)
    --timeout S       socket timeout in seconds (default 10)
    --json            machine-readable JSON on stdout instead of text
"""

import argparse
import ftplib
import json
import os
import posixpath
import socket
import sys
import time

DEFAULT_FTP_PORT = int(os.environ.get("PS5_FTP_PORT", "1337"))
DEFAULT_PAYLOAD_PORT = int(os.environ.get("PS5_PAYLOAD_PORT", "9021"))
DEFAULT_TIMEOUT = 10


# ---------------------------------------------------------------------------
# Output: text for humans, JSON for automation
# ---------------------------------------------------------------------------
class Out:
    def __init__(self, as_json):
        self.as_json = as_json

    def info(self, msg):
        if not self.as_json:
            print(msg, file=sys.stderr)

    def ok(self, msg):
        if not self.as_json:
            print(f"\033[32m{msg}\033[0m", file=sys.stderr)

    def warn(self, msg):
        if not self.as_json:
            print(f"\033[33m{msg}\033[0m", file=sys.stderr)

    def err(self, msg):
        if not self.as_json:
            print(f"\033[31m{msg}\033[0m", file=sys.stderr)

    def result(self, obj, human=None):
        """Final result of a command."""
        if self.as_json:
            print(json.dumps(obj, ensure_ascii=False, indent=2))
        elif human is not None:
            print(human)


# ---------------------------------------------------------------------------
# FTP connection with robust listing
# ---------------------------------------------------------------------------
class PS5FTP:
    def __init__(self, host, port, timeout, out):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.out = out
        self.ftp = None

    def connect(self):
        if not self.host:
            raise RuntimeError(
                "No host. Set PS5_IP or pass --host (e.g. --host 192.168.1.50)."
            )
        self.out.info(f"Connecting to {self.host}:{self.port} ...")
        self.ftp = ftplib.FTP()
        self.ftp.connect(self.host, self.port, timeout=self.timeout)
        # PS5 FTP servers usually ignore login, but sometimes ask for it.
        try:
            self.ftp.login()  # anonymous
        except ftplib.error_perm:
            pass
        try:
            self.ftp.set_pasv(True)
        except Exception:
            pass
        self.out.ok(f"Connected ({self._welcome()})")
        return self

    def _welcome(self):
        w = getattr(self.ftp, "welcome", "") or ""
        return w.strip().replace("\n", " ")[:80]

    def close(self):
        if self.ftp:
            try:
                self.ftp.quit()
            except Exception:
                try:
                    self.ftp.close()
                except Exception:
                    pass

    def __enter__(self):
        return self.connect()

    def __exit__(self, *a):
        self.close()

    # --- listing -----------------------------------------------------------
    def listdir(self, path):
        """
        Returns a list of dicts: {name, path, type: file|dir, size}.
        Tries MLSD, falls back to LIST parsing, then to NLST + cwd probe.
        """
        path = path or "/"
        # 1) MLSD (most reliable when the server supports it)
        try:
            entries = []
            for name, facts in self.ftp.mlsd(path):
                if name in (".", ".."):
                    continue
                t = facts.get("type", "")
                etype = "dir" if t in ("dir", "cdir", "pdir") else "file"
                size = int(facts.get("size", 0)) if facts.get("size", "").isdigit() else None
                entries.append(self._entry(path, name, etype, size))
            if entries:
                return entries
        except (ftplib.error_perm, ftplib.error_proto, AttributeError, OSError):
            pass

        # 2) LIST (parse unix style)
        lines = []
        try:
            self.ftp.cwd(path)
            self.ftp.retrlines("LIST", lines.append)
            parsed = [self._parse_list_line(path, ln) for ln in lines]
            parsed = [p for p in parsed if p]
            if parsed:
                return parsed
        except (ftplib.error_perm, ftplib.error_proto, OSError):
            pass

        # 3) NLST + try to cwd into each item to tell dir from file
        try:
            names = self.ftp.nlst(path)
        except (ftplib.error_perm, OSError):
            names = []
        entries = []
        for n in names:
            name = posixpath.basename(n.rstrip("/")) or n
            if name in (".", ".."):
                continue
            full = self._join(path, name)
            etype = "file"
            try:
                cur = self.ftp.pwd()
                self.ftp.cwd(full)
                etype = "dir"
                self.ftp.cwd(cur)
            except (ftplib.error_perm, OSError):
                etype = "file"
            entries.append(self._entry(path, name, etype, None))
        return entries

    def _entry(self, path, name, etype, size):
        return {"name": name, "path": self._join(path, name), "type": etype, "size": size}

    @staticmethod
    def _join(path, name):
        if path.endswith("/"):
            return path + name
        return path + "/" + name

    def _parse_list_line(self, path, line):
        # typical unix LIST line: "drwxr-xr-x 1 user grp 4096 Jan 1 12:00 name"
        parts = line.split(None, 8)
        if len(parts) < 9:
            return None
        perms = parts[0]
        name = parts[8]
        if name in (".", ".."):
            return None
        etype = "dir" if perms.startswith("d") else "file"
        size = None
        try:
            size = int(parts[4])
        except ValueError:
            pass
        return self._entry(path, name, etype, size)

    def tree(self, path, max_depth, _depth=0):
        out = []
        try:
            entries = self.listdir(path)
        except Exception as e:
            return [{"path": path, "type": "error", "error": str(e)}]
        for e in entries:
            out.append({**e, "depth": _depth})
            if e["type"] == "dir" and _depth < max_depth:
                out.extend(self.tree(e["path"], max_depth, _depth + 1))
        return out

    # --- transfer ----------------------------------------------------------
    def download(self, remote, local):
        os.makedirs(os.path.dirname(os.path.abspath(local)) or ".", exist_ok=True)
        total = [0]
        with open(local, "wb") as f:
            def cb(data):
                f.write(data)
                total[0] += len(data)
            self.ftp.retrbinary(f"RETR {remote}", cb)
        return total[0]

    def upload(self, local, remote):
        size = os.path.getsize(local)
        with open(local, "rb") as f:
            self.ftp.storbinary(f"STOR {remote}", f)
        return size

    def ensure_remote_dir(self, path):
        """Create remote directories (MKD), ignore if they already exist."""
        parts = [p for p in path.split("/") if p]
        cur = ""
        for p in parts:
            cur += "/" + p
            try:
                self.ftp.mkd(cur)
            except ftplib.error_perm:
                pass  # probably already exists

    def pull(self, remote_dir, local_dir, max_depth=64):
        """Recursive download (backup)."""
        stats = {"files": 0, "bytes": 0, "errors": []}
        items = self.tree(remote_dir, max_depth)
        base = remote_dir.rstrip("/")
        for it in items:
            if it["type"] == "error":
                stats["errors"].append(it)
                continue
            rel = it["path"][len(base):].lstrip("/")
            dest = os.path.join(local_dir, rel)
            if it["type"] == "dir":
                os.makedirs(dest, exist_ok=True)
            else:
                try:
                    n = self.download(it["path"], dest)
                    stats["files"] += 1
                    stats["bytes"] += n
                    self.out.info(f"  ↓ {it['path']}  ({n} bytes)")
                except Exception as e:
                    stats["errors"].append({"path": it["path"], "error": str(e)})
                    self.out.warn(f"  ! error on {it['path']}: {e}")
        return stats

    def push(self, local_dir, remote_dir):
        """Recursive upload."""
        stats = {"files": 0, "bytes": 0, "errors": []}
        local_dir = os.path.abspath(local_dir)
        for root, dirs, files in os.walk(local_dir):
            rel = os.path.relpath(root, local_dir)
            rdir = remote_dir if rel == "." else self._join(remote_dir, rel.replace(os.sep, "/"))
            self.ensure_remote_dir(rdir)
            for fn in files:
                lp = os.path.join(root, fn)
                rp = self._join(rdir, fn)
                try:
                    n = self.upload(lp, rp)
                    stats["files"] += 1
                    stats["bytes"] += n
                    self.out.info(f"  ↑ {lp} -> {rp}  ({n} bytes)")
                except Exception as e:
                    stats["errors"].append({"path": lp, "error": str(e)})
                    self.out.warn(f"  ! error on {lp}: {e}")
        return stats


# ---------------------------------------------------------------------------
# Send an ELF payload to the loader (raw TCP, usually port 9021)
# ---------------------------------------------------------------------------
def send_payload(host, port, elf_path, timeout, out):
    size = os.path.getsize(elf_path)
    out.info(f"Payload {elf_path} ({size} bytes) -> {host}:{port}")
    with open(elf_path, "rb") as f:
        data = f.read()
    sent = 0
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        s.sendall(data)
        sent = len(data)
        # some loaders send back a short status; best-effort read
        reply = b""
        try:
            s.settimeout(2)
            reply = s.recv(256)
        except (socket.timeout, OSError):
            pass
    return {"sent": sent, "reply": reply.decode("latin-1", "replace").strip() or None}


def check_port(host, port, timeout):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def cmd_info(args, out):
    host = args.host
    res = {"host": host, "ftp_port": args.port, "payload_port": args.payload_port, "ports": {}}
    if not host:
        out.err("No host given (PS5_IP or --host).")
        res["error"] = "no host"
        out.result(res)
        return 1
    for label, p in (("ftp", args.port), ("payload", args.payload_port)):
        up = check_port(host, p, args.timeout)
        res["ports"][label] = {"port": p, "open": up}
        (out.ok if up else out.warn)(f"{label}:{p}  {'OPEN' if up else 'closed/unreachable'}")
    out.result(res)
    return 0


def cmd_ls(args, out):
    with PS5FTP(args.host, args.port, args.timeout, out) as c:
        entries = c.listdir(args.path)
    if not out.as_json:
        for e in sorted(entries, key=lambda x: (x["type"] != "dir", x["name"].lower())):
            mark = "/" if e["type"] == "dir" else " "
            size = "" if e["size"] is None else f"{e['size']:>12}"
            print(f"{size}  {e['name']}{mark}")
    out.result({"path": args.path, "entries": entries})
    return 0


def cmd_tree(args, out):
    with PS5FTP(args.host, args.port, args.timeout, out) as c:
        items = c.tree(args.path, args.depth)
    if not out.as_json:
        for it in items:
            indent = "  " * it.get("depth", 0)
            mark = "/" if it["type"] == "dir" else ""
            if it["type"] == "error":
                print(f"{indent}[error] {it['path']}: {it['error']}")
            else:
                print(f"{indent}{it['name']}{mark}")
    out.result({"root": args.path, "items": items})
    return 0


def cmd_get(args, out):
    with PS5FTP(args.host, args.port, args.timeout, out) as c:
        n = c.download(args.remote, args.local)
    out.ok(f"Downloaded: {args.remote} -> {args.local} ({n} bytes)")
    out.result({"remote": args.remote, "local": args.local, "bytes": n})
    return 0


def cmd_put(args, out):
    with PS5FTP(args.host, args.port, args.timeout, out) as c:
        n = c.upload(args.local, args.remote)
    out.ok(f"Uploaded: {args.local} -> {args.remote} ({n} bytes)")
    out.result({"local": args.local, "remote": args.remote, "bytes": n})
    return 0


def cmd_pull(args, out):
    with PS5FTP(args.host, args.port, args.timeout, out) as c:
        stats = c.pull(args.remote, args.local, args.depth)
    out.ok(f"Backup done: {stats['files']} files, {stats['bytes']} bytes, "
           f"{len(stats['errors'])} errors")
    out.result({"remote": args.remote, "local": args.local, **stats})
    return 0


def cmd_push(args, out):
    with PS5FTP(args.host, args.port, args.timeout, out) as c:
        stats = c.push(args.local, args.remote)
    out.ok(f"Upload done: {stats['files']} files, {stats['bytes']} bytes, "
           f"{len(stats['errors'])} errors")
    out.result({"local": args.local, "remote": args.remote, **stats})
    return 0


def cmd_payload(args, out):
    res = send_payload(args.host, args.payload_port, args.elf, args.timeout, out)
    out.ok(f"Payload sent ({res['sent']} bytes)"
           + (f", reply: {res['reply']}" if res["reply"] else ""))
    out.result(res)
    return 0


def cmd_test(args, out):
    """Connection / self test, usable for automated testing."""
    report = {"host": args.host, "checks": [], "ok": True}

    def add(name, ok, detail=""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            report["ok"] = False
        (out.ok if ok else out.err)(f"[{'OK  ' if ok else 'FAIL'}] {name} {detail}")

    if not args.host:
        add("host given", False, "set PS5_IP or --host")
        out.result(report)
        return 1
    add("host given", True, args.host)
    add(f"ftp port {args.port} reachable", check_port(args.host, args.port, args.timeout))
    add(f"payload port {args.payload_port} reachable",
        check_port(args.host, args.payload_port, args.timeout))

    if report["checks"][1]["ok"]:
        try:
            with PS5FTP(args.host, args.port, args.timeout, out) as c:
                entries = c.listdir("/")
                add("root listing", True, f"{len(entries)} items")
                report["root_entries"] = [e["name"] for e in entries]
        except Exception as e:
            add("root listing", False, str(e))
    out.result(report)
    return 0 if report["ok"] else 1


def cmd_shell(args, out):
    """Simple interactive browser."""
    c = PS5FTP(args.host, args.port, args.timeout, out).connect()
    cwd = "/"
    print("ps5fs shell — commands: ls, cd <path>, get <remote> [local], "
          "put <local> <remote>, pwd, quit")
    try:
        while True:
            try:
                line = input(f"ps5:{cwd}$ ").strip()
            except EOFError:
                break
            if not line:
                continue
            parts = line.split()
            cmd = parts[0]
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd == "pwd":
                print(cwd)
            elif cmd == "ls":
                target = parts[1] if len(parts) > 1 else cwd
                for e in sorted(c.listdir(target), key=lambda x: (x["type"] != "dir", x["name"])):
                    print(("[d] " if e["type"] == "dir" else "    ") + e["name"])
            elif cmd == "cd":
                if len(parts) > 1:
                    cwd = posixpath.normpath(posixpath.join(cwd, parts[1]))
                    if not cwd.startswith("/"):
                        cwd = "/" + cwd
            elif cmd == "get":
                remote = posixpath.join(cwd, parts[1])
                local = parts[2] if len(parts) > 2 else posixpath.basename(parts[1])
                n = c.download(remote, local)
                print(f"-> {local} ({n} bytes)")
            elif cmd == "put":
                local = parts[1]
                remote = posixpath.join(cwd, parts[2]) if len(parts) > 2 else \
                    posixpath.join(cwd, posixpath.basename(local))
                n = c.upload(local, remote)
                print(f"-> {remote} ({n} bytes)")
            else:
                print("unknown command")
    finally:
        c.close()
    return 0


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(prog="ps5fs", description="PS5 filesystem and payload access")
    p.add_argument("--host", default=os.environ.get("PS5_IP"), help="PS5 IP (or $PS5_IP)")
    p.add_argument("--port", type=int, default=DEFAULT_FTP_PORT, help="FTP port")
    p.add_argument("--payload-port", type=int, default=DEFAULT_PAYLOAD_PORT, help="ELF loader port")
    p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    p.add_argument("--json", action="store_true", help="JSON output")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info", help="port check / overview").set_defaults(fn=cmd_info)

    s = sub.add_parser("ls", help="list a directory"); s.add_argument("path", nargs="?", default="/")
    s.set_defaults(fn=cmd_ls)

    s = sub.add_parser("tree", help="recursive listing")
    s.add_argument("path", nargs="?", default="/"); s.add_argument("-d", "--depth", type=int, default=2)
    s.set_defaults(fn=cmd_tree)

    s = sub.add_parser("get", help="download a file")
    s.add_argument("remote"); s.add_argument("local"); s.set_defaults(fn=cmd_get)

    s = sub.add_parser("put", help="upload a file")
    s.add_argument("local"); s.add_argument("remote"); s.set_defaults(fn=cmd_put)

    s = sub.add_parser("pull", help="recursive download (backup)")
    s.add_argument("remote"); s.add_argument("local"); s.add_argument("-d", "--depth", type=int, default=64)
    s.set_defaults(fn=cmd_pull)

    s = sub.add_parser("push", help="recursive upload")
    s.add_argument("local"); s.add_argument("remote"); s.set_defaults(fn=cmd_push)

    s = sub.add_parser("payload", help="send an ELF to the loader")
    s.add_argument("elf"); s.set_defaults(fn=cmd_payload)

    sub.add_parser("shell", help="interactive browser").set_defaults(fn=cmd_shell)
    sub.add_parser("test", help="connection / self test").set_defaults(fn=cmd_test)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    out = Out(args.json)
    try:
        return args.fn(args, out)
    except KeyboardInterrupt:
        out.err("aborted")
        return 130
    except Exception as e:
        out.err(f"Error: {e}")
        if args.json:
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
