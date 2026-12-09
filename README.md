# claudepsftpconnect

Browse, back up, and send payloads to a **jailbroken PlayStation 5** from your PC — with automatic discovery of the console and an agent for automating the whole thing.

> For your **own** console. This is homebrew tooling (file access + a payload loader). It contains **no** tools to decrypt or rip games or to bypass DRM.

## ⚠️ Tested firmware / support

- **Only tested on PS5 system software 13.60** (on a single CFI-2016 console).
- **No other firmware versions are officially supported.** They may work, but this is untested — use them at your own risk.
- The project assumes the console is already jailbroken (e.g. via Relapse, which covers 7.00–13.60) with [ps5-payload-elfldr](https://github.com/ps5-payload-dev/elfldr) running. Setting up the jailbreak itself is out of scope here.

## How it works

A PS5 payload (`ftp_payload.c` → `ps5-ftp.elf`) runs on the console and opens an FTP server on port **1337**. It also broadcasts a small UDP beacon every 2 seconds (port **1338**) so the PC side can find the console automatically — including after the IP changes on a reboot. On the PC, the client `ps5fs.py` talks to that FTP server.

```
   PS5 (jailbroken)                         PC
 ┌────────────────────┐   FTP 1337    ┌─────────────────────┐
 │  ps5-ftp.elf        │◀─────────────│  ps5fs.py (client)   │
 │   • FTP server      │              │  ps5-discover.py     │
 │   • UDP beacon 1338 │──broadcast──▶│  ps5-agent.sh        │
 └────────────────────┘              └─────────────────────┘
        ▲ elfldr 9021
        └── payload is sent here
```

## Components

| File | Side | Purpose |
|------|------|---------|
| `ftp_payload.c` | PS5 | Source of the payload: FTP server + UDP beacon (plain BSD sockets / POSIX only) |
| `Makefile` | PS5 | Builds `ps5-ftp.elf` with the PS5 Payload SDK |
| `ps5-ftp.elf` | PS5 | Prebuilt payload (reproducible via the `Makefile`) |
| `ps5fs.py` | PC | FTP client: `info`, `ls`, `tree`, `get`, `put`, `pull`, `push`, `payload`, `shell`, `test` |
| `ps5-discover.py` | PC | Listens for the UDP beacon and reports the console's IP |
| `ps5-agent.sh` | PC | Runs commands from `cmd.txt` (ftp/build/run) and logs to `out.txt` — for automation |

## Requirements

- A jailbroken PS5 with **[ps5-payload-elfldr](https://github.com/ps5-payload-dev/elfldr)** active (ELF loader on port 9021). Tested on firmware 13.60 only (see above).
- Python 3 on the PC (standard library only — no `pip` needed).
- Only to build the payload yourself: the **[ps5-payload-sdk](https://github.com/ps5-payload-dev/sdk)**.

## Building the payload (optional — `ps5-ftp.elf` is included)

```bash
sudo apt-get install bash clang-15 lld-15
wget https://github.com/ps5-payload-dev/sdk/releases/latest/download/ps5-payload-sdk.zip
sudo unzip -d /opt ps5-payload-sdk.zip
export PS5_PAYLOAD_SDK=/opt/ps5-payload-sdk
make                       # -> ps5-ftp.elf
```

## Usage

**1. Send the payload to the console** (elfldr listens on 9021):

```bash
make send PS5_HOST=192.168.x.x
# or manually:
nc -q0 192.168.x.x 9021 < ps5-ftp.elf
```

**2. Connect from the PC** (IP found automatically via the beacon):

```bash
eval "$(python3 ps5-discover.py --export)"
python3 ps5fs.py info
python3 ps5fs.py ls /
```

Or pass the IP by hand:

```bash
python3 ps5fs.py --host 192.168.x.x ls /user/home
```

**3. Common commands:**

```bash
python3 ps5fs.py tree /user/home -d 3        # browse
python3 ps5fs.py pull /user/home ./backup    # back up to the PC
python3 ps5fs.py put ./file /data/file        # upload
python3 ps5fs.py payload ./homebrew.elf       # send an ELF to the loader (9021)
python3 ps5fs.py shell                         # interactive: cd/ls/get/put
```

## Automating with the agent

Start `ps5-agent.sh` once; after that it runs jobs you (or an assistant) place in `cmd.txt` and writes the result to `out.txt`. Each job ends with a line `END`.

```bash
bash ps5-agent.sh
```

Example `cmd.txt`:

```
ftp ls /user/home
sample hello_stdio          # builds an SDK sample
run build/hello_stdio/hello_stdio.elf 8
END
```

Verbs: `ftp <args>`, `build <dir> [target]`, `sample <name>`, `run <elf> [sec]`, `runurl <url> [sec]`, `runfile <path> [sec]`.

## Ports

| Port | Service |
|------|---------|
| 1337 | FTP server (the payload) |
| 1338 | UDP beacon (automatic discovery) |
| 9021 | elfldr — send payloads here |

## Limitations & honest notes

- **Only tested on firmware 13.60.** Anything else is untested; paths, APIs, and behaviour may differ on other versions.
- **No authentication, no encryption.** The FTP server gives *anyone on your local network* full read/write access to the console's filesystem while it runs. The UDP beacon also announces the console on the LAN. Only run this on a network you trust, and stop the payload (reboot the console) when you're done.
- **Tethered jailbreak.** It does not survive a reboot — after each restart you must re-run the kernel exploit, elfldr, and this payload. The beacon helps the PC rediscover the console afterwards.
- **Permissions.** The FTP server runs with whatever privileges the loader grants it. Protected system paths may return `550`.
- **The agent's `cmd.txt` is a local command channel.** It only invokes `ps5fs.py` and the build/run verbs (not arbitrary shell), but anyone who can write to that file in your project folder can drive it. Keep the folder private.
- **Not exhaustively tested.** The client commands were exercised against this payload on 13.60; edge cases, other loaders, and other firmware are not covered.
- **Jailbreaking carries risk** (instability, data loss, account bans). Use at your own risk; there is no warranty.

## License

GNU Affero General Public License v3.0 — see [`LICENSE`](LICENSE).
