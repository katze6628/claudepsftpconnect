# claudepsftpconnect

Bladeren door, back-uppen van en payloads sturen naar een **gejailbreakte PlayStation 5**, vanaf je pc — met automatische ontdekking van de console en een agent waarmee je het geheel kunt automatiseren.

> Voor je **eigen** console. Dit project is homebrew-gereedschap (bestandsbeheer + payload-loader). Het bevat geen tools om games te decrypten, te rippen of DRM te omzeilen.

## Hoe het werkt

Een PS5-payload (`ftp_payload.c` → `ps5-ftp.elf`) draait op de console en zet een FTP-server open op poort **1337**. Daarnaast zendt hij elke 2 seconden een UDP-baken uit (poort **1338**), zodat de pc-kant de console automatisch vindt — ook nadat het IP na een reboot verandert. Op de pc praat de client `ps5fs.py` over FTP met die server.

```
   PS5 (jailbroken)                         pc
 ┌────────────────────┐   FTP 1337    ┌─────────────────────┐
 │  ps5-ftp.elf        │◀─────────────│  ps5fs.py (client)   │
 │   • FTP-server      │              │  ps5-discover.py     │
 │   • UDP-baken 1338  │──broadcast──▶│  ps5-agent.sh        │
 └────────────────────┘              └─────────────────────┘
        ▲ elfldr 9021
        └── payload wordt hierheen gestuurd
```

## Onderdelen

| Bestand | Kant | Doel |
|---------|------|------|
| `ftp_payload.c` | PS5 | Broncode van de payload: FTP-server + UDP-baken (alleen BSD-sockets/POSIX) |
| `Makefile` | PS5 | Bouwt `ps5-ftp.elf` met de PS5 Payload SDK |
| `ps5-ftp.elf` | PS5 | Voorgebouwde payload (reproduceerbaar via de `Makefile`) |
| `ps5fs.py` | pc | FTP-client: `info`, `ls`, `tree`, `get`, `put`, `pull`, `push`, `payload`, `shell`, `test` |
| `ps5-discover.py` | pc | Vangt het UDP-baken op en geeft het IP van de console |
| `ps5-agent.sh` | pc | Draait opdrachten uit `cmd.txt` (ftp/build/run) en logt naar `out.txt` — voor automatisering |

## Vereisten

- Een gejailbreakte PS5 (firmware **7.00–13.60**, bv. via Relapse) met **[ps5-payload-elfldr](https://github.com/ps5-payload-dev/elfldr)** actief (ELF-loader op poort 9021).
- Python 3 op de pc (alleen standaardbibliotheek — geen `pip` nodig).
- Alleen om de payload zelf te bouwen: de **[ps5-payload-sdk](https://github.com/ps5-payload-dev/sdk)**.

## De payload bouwen (optioneel — `ps5-ftp.elf` is al meegeleverd)

```bash
sudo apt-get install bash clang-15 lld-15
wget https://github.com/ps5-payload-dev/sdk/releases/latest/download/ps5-payload-sdk.zip
sudo unzip -d /opt ps5-payload-sdk.zip
export PS5_PAYLOAD_SDK=/opt/ps5-payload-sdk
make                       # -> ps5-ftp.elf
```

## Gebruik

**1. Payload naar de console sturen** (elfldr luistert op 9021):

```bash
make send PS5_HOST=192.168.x.x
# of handmatig:
nc -q0 192.168.x.x 9021 < ps5-ftp.elf
```

**2. Verbinden vanaf de pc** (IP automatisch via het baken):

```bash
eval "$(python3 ps5-discover.py --export)"
python3 ps5fs.py info
python3 ps5fs.py ls /
```

Of geef het IP met de hand mee:

```bash
python3 ps5fs.py --host 192.168.x.x ls /user/home
```

**3. Veelgebruikte commando's:**

```bash
python3 ps5fs.py tree /user/home -d 3        # rondkijken
python3 ps5fs.py pull /user/home ./backup    # back-up naar de pc
python3 ps5fs.py put ./bestand /data/bestand # uploaden
python3 ps5fs.py payload ./homebrew.elf      # ELF naar de loader (9021)
python3 ps5fs.py shell                        # interactief: cd/ls/get/put
```

## Automatiseren met de agent

`ps5-agent.sh` start je één keer; daarna voert hij jobs uit die je (of een assistent) in `cmd.txt` zet, en schrijft het resultaat naar `out.txt`. Elke job eindigt met een regel `END`.

```bash
bash ps5-agent.sh
```

Voorbeeld van een `cmd.txt`:

```
ftp ls /user/home
sample hello_stdio          # bouwt een SDK-sample
run build/hello_stdio/hello_stdio.elf 8
END
```

Werkwoorden: `ftp <args>`, `build <dir> [target]`, `sample <naam>`, `run <elf> [sec]`, `runurl <url> [sec]`, `runfile <pad> [sec]`.

## Poorten

| Poort | Dienst |
|-------|--------|
| 1337  | FTP-server (de payload) |
| 1338  | UDP-baken (automatische ontdekking) |
| 9021  | elfldr — payloads hierheen sturen |

## Opmerkingen

- De jailbreak is *tethered*: hij overleeft geen herstart, dus na elke reboot moet je de kernel-exploit, elfldr en de payload opnieuw starten. Het baken zorgt dat de pc de console daarna weer vanzelf vindt.
- Rechten: de FTP-server draait met de rechten die de payload van de loader krijgt. Afgeschermde systeempaden kunnen `550` geven.

## Licentie

Zie [`LICENSE`](LICENSE).
