#!/usr/bin/env bash
# ps5-agent — start dit ÉÉN keer en laat de terminal openstaan.
#
# Zoekt je PS5 (via het UDP-baken) en voert jobs uit die Claude in "cmd.txt" zet.
# Een job = één of meer regels, met als laatste regel exact:  END
# (die markering voorkomt dat een half-geschreven bestand wordt uitgevoerd.)
#
# Werkwoorden per regel:
#   ftp <args...>        ->  python3 ps5fs.py --host <IP> <args>
#   build <dir> [target] ->  make in <dir>; staat <dir> in /opt (alleen-lezen),
#                            dan wordt hij eerst naar ./build/<naam> gekopieerd
#   sample <naam> [tgt]  ->  bouw SDK-sample /opt/ps5-payload-sdk/samples/<naam>
#   run <elf> [secs]     ->  stuur <elf> naar de elfldr (9021), vang output op (default 15s)
#   runurl <url> [secs]  ->  laat de elfldr een payload van een URL draaien
#   runfile <pad> [secs] ->  laat de elfldr een payload van console-opslag draaien
#
# Resultaat -> out.txt (Claude leest dat). Starten: bash ps5-agent.sh  / Stoppen: Ctrl-C
# Scope: alleen deze werkwoorden, geen willekeurige shell.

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

# bouw in een schrijfbare map (kopieer indien nodig uit /opt); echo het elf-pad-dir
build_dir() {  # $1=bronmap $2=target  -> zet BUILT_DIR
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
  ls -la "$bdir"/*.elf 2>/dev/null || echo "(geen .elf)"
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
        print(f"[kan elf niet openen: {e}]"); sys.exit(1)
else:
    payload = (what + "\n").encode()
try:
    s = socket.create_connection((ip, port), timeout=10)
except OSError as e:
    print(f"[verbinden mislukt: {e}]"); sys.exit(1)
s.sendall(payload)
print(f"[verstuurd: {len(payload)} bytes naar {ip}:{port}]")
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
    print(f"\n[socket-output: {len(buf)} bytes]")
else:
    print("[geen socket-output — payload draait wrsch. op de achtergrond; check PS5-scherm/klog]")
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
echo "map: $DIR   SDK: $PS5_PAYLOAD_SDK   loader-poort: $LOADER_PORT"
echo "PS5 zoeken via baken ..."
IP="$(get_ip)"
echo "PS5 IP: ${IP:-onbekend}"
echo "Klaar. Wacht op opdrachten (cmd.txt, afgesloten met END). Ctrl-C om te stoppen."
echo "idle $(date -Is)" > "$STATUS"

while true; do
  if [ -f "$CMD" ]; then
    # alleen verwerken als de job compleet is (laatste niet-lege regel == END)
    last="$(grep -v '^[[:space:]]*$' "$CMD" | tail -n1)"
    if [ "$last" != "END" ]; then
      sleep 1; continue
    fi
    mapfile -t ALL < "$CMD"
    rm -f "$CMD"
    LINES=()
    for l in "${ALL[@]}"; do [ "$l" = "END" ] && continue; LINES+=("$l"); done
    [ -z "${IP:-}" ] && IP="$(get_ip)"
    echo "-> job met ${#LINES[@]} regel(s)"
    echo "running ($(date -Is))" > "$STATUS"
    {
      echo "=== job time: $(date -Is)  ps5_ip: ${IP:-?} ==="
      for ln in "${LINES[@]}"; do
        echo ""; echo "===== regel: $ln ====="
        run_line "$ln"
      done
      echo ""; echo "=== job klaar ==="
    } > "$OUT" 2>&1
    echo "done $(date -Is)" > "$STATUS"
    echo "   resultaat -> out.txt"
  fi
  sleep 2
done
