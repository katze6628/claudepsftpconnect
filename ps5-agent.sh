#!/usr/bin/env bash
# ps5-agent — start this ONCE and leave the terminal open.
#
# Finds your PS5 (via the UDP beacon) and runs jobs that are placed in "cmd.txt"
# in this folder. A job = one or more lines, with the last line being exactly:  END
# (that marker prevents a half-written file from being executed.)
#
# Verbs, one per line:
#   ftp <args...>        ->  python3 ps5fs.py --host <IP> <args>
#   build <dir> [target] ->  make in <dir>; if <dir> is in /opt (read-only),
#                            it is first copied to ./build/<name>
#   sample <name> [tgt]  ->  build SDK sample /opt/ps5-payload-sdk/samples/<name>
#   run <elf> [secs]     ->  send <elf> to the elfldr (9021), capture output (default 15s)
#   runurl <url> [secs]  ->  make the elfldr fetch and run a payload from a URL
#   runfile <path> [secs]->  make the elfldr run a payload from console storage
#
# Result -> out.txt (read by the client). Start: bash ps5-agent.sh  / Stop: Ctrl-C
# Scope: only these verbs run — no arbitrary shell.

set -u
cd "$(dirname "$0")"
DIR="$(pwd)"
CMD="$DIR/cmd.txt"
OUT="$DIR/out.txt"
STATUS="$DIR/status.txt"
IPCACHE="$DIR/.ps5_ip"
BUILD="$DIR/build"

: "${PS5_PAYLOAD_SDK:=/opt/ps5-payload-sdk}"
export PS5_PAYLOAD_SDK
LOADER_PORT="${LOADER_PORT:-9021}"

get_ip() {
  local ip=""
  ip="$(timeout 8 python3 ps5-discover.py 2>/dev/null | tail -n1)"
  if [ -z "$ip" ] && [ -f "$IPCACHE" ]; then ip="$(cat "$IPCACHE")"; fi
  [ -n "$ip" ] && echo "$ip" > "$IPCACHE"
  echo "$ip"
}

# build in a writable dir (copy out of /opt if needed); sets BUILT_DIR
build_dir() {  # $1=source dir $2=target
  local src="$1" tgt="${2:-}" bdir
  if [ -w "$src" ]; then
    bdir="$src"
  else
    bdir="$BUILD/$(basename "$src")"
    mkdir -p "$bdir"
    cp -rf "$src"/. "$bdir"/ 2>/dev/null
  fi
  echo "\$ make -C $bdir $tgt   (SDK=$PS5_PAYLOAD_SDK)"
  make -C "$bdir" $tgt
  local rc=$?
  echo "--- .elf in $bdir ---"
  ls -la "$bdir"/*.elf 2>/dev/null || echo "(no .elf)"
  BUILT_DIR="$bdir"
  return $rc
}

send_payload() {  # $1=mode(elf|line) $2=path-or-url $3=secs
  local mode="$1" what="$2" secs="${3:-15}"
  python3 - "$IP" "$LOADER_PORT" "$mode" "$what" "$secs" <<'PY'
import socket, sys
ip, port, mode, what, secs = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], float(sys.argv[5])
if mode == "elf":
    try:
        payload = open(what, "rb").read()
    except OSError as e:
        print(f"[cannot open elf: {e}]"); sys.exit(1)
else:
    payload = (what + "\n").encode()
try:
    s = socket.create_connection((ip, port), timeout=10)
except OSError as e:
    print(f"[connect failed: {e}]"); sys.exit(1)
s.sendall(payload)
print(f"[sent: {len(payload)} bytes to {ip}:{port}]")
s.settimeout(secs)
buf = b""
try:
    while True:
        d = s.recv(4096)
        if not d: break
        buf += d
except (socket.timeout, OSError):
    pass
s.close()
if buf:
    sys.stdout.write(buf.decode("latin-1", "replace"))
    print(f"\n[socket output: {len(buf)} bytes]")
else:
    print("[no socket output — payload probably runs in the background; check PS5 screen/klog]")
PY
}

run_line() {
  local line="$1" verb rest
  verb="${line%% *}"; rest="${line#"$verb"}"; rest="${rest# }"
  case "$verb" in
    ftp)
      echo "\$ ps5fs.py --host $IP $rest"
      # shellcheck disable=SC2086
      python3 ps5fs.py --host "$IP" $rest ;;
    build)
      local d t; d="${rest%% *}"; t="${rest#"$d"}"; t="${t# }"
      build_dir "$d" "$t" ;;
    sample)
      local n t; n="${rest%% *}"; t="${rest#"$n"}"; t="${t# }"
      build_dir "$PS5_PAYLOAD_SDK/samples/$n" "$t" ;;
    run)
      local elf secs; elf="${rest%% *}"; secs="${rest#"$elf"}"; secs="${secs# }"
      send_payload elf "$elf" "${secs:-15}" ;;
    runurl)
      local url secs; url="${rest%% *}"; secs="${rest#"$url"}"; secs="${secs# }"
      send_payload line "$url" "${secs:-15}" ;;
    runfile)
      local p secs; p="${rest%% *}"; secs="${rest#"$p"}"; secs="${secs# }"
      case "$p" in file:*) : ;; *) p="file:$p" ;; esac
      send_payload line "$p" "${secs:-15}" ;;
    "" ) : ;;
    \#* ) echo "# $line" ;;
    * )
      echo "\$ ps5fs.py --host $IP $line"
      # shellcheck disable=SC2086
      python3 ps5fs.py --host "$IP" $line ;;
  esac
}

echo "== ps5-agent (dev v2) =="
echo "dir: $DIR   SDK: $PS5_PAYLOAD_SDK   loader port: $LOADER_PORT"
echo "Looking for the PS5 via the beacon ..."
IP="$(get_ip)"
echo "PS5 IP: ${IP:-unknown}"
echo "Ready. Waiting for commands (cmd.txt, ending with END). Ctrl-C to stop."
echo "idle $(date -Is)" > "$STATUS"

while true; do
  if [ -f "$CMD" ]; then
    # only process when the job is complete (last non-empty line == END)
    last="$(grep -v '^[[:space:]]*$' "$CMD" | tail -n1)"
    if [ "$last" != "END" ]; then
      sleep 1; continue
    fi
    mapfile -t ALL < "$CMD"
    rm -f "$CMD"
    LINES=()
    for l in "${ALL[@]}"; do [ "$l" = "END" ] && continue; LINES+=("$l"); done
    [ -z "${IP:-}" ] && IP="$(get_ip)"
    echo "-> job with ${#LINES[@]} line(s)"
    echo "running ($(date -Is))" > "$STATUS"
    {
      echo "=== job time: $(date -Is)  ps5_ip: ${IP:-?} ==="
      for ln in "${LINES[@]}"; do
        echo ""; echo "===== line: $ln ====="
        run_line "$ln"
      done
      echo ""; echo "=== job done ==="
    } > "$OUT" 2>&1
    echo "done $(date -Is)" > "$STATUS"
    echo "   result -> out.txt"
  fi
  sleep 2
done
