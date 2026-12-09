# Makefile voor ps5-ftp-payload — bouwt met de PS5 Payload SDK (prospero-clang).
#
# Vereist dat de SDK geïnstalleerd is en $PS5_PAYLOAD_SDK gezet is, bv:
#   export PS5_PAYLOAD_SDK=$HOME/ps5env/ps5-payload-sdk   (pas aan naar jouw pad)
#
# Bouwen:   make
# Sturen:   make send PS5_HOST=192.168.1.xx     (stuurt .elf naar loader poort 9021)
# Opruimen: make clean

ELF      := ps5-ftp.elf
SRC      := ftp_payload.c

# poort waarop de loader op de PS5 luistert
PS5_HOST ?= ps5
LOADER_PORT ?= 9021

ifdef PS5_PAYLOAD_SDK
    include $(PS5_PAYLOAD_SDK)/toolchain/prospero.mk
else
    $(error Zet eerst PS5_PAYLOAD_SDK, bv. export PS5_PAYLOAD_SDK=$$HOME/ps5env/ps5-payload-sdk)
endif

CFLAGS ?= -Wall -O2

all: $(ELF)

$(ELF): $(SRC)
	$(CC) $(CFLAGS) -o $@ $<

# stuur de payload naar de ELF-loader op de PS5
send: $(ELF)
	@echo "Payload sturen naar $(PS5_HOST):$(LOADER_PORT) ..."
	@if command -v nc >/dev/null 2>&1; then \
		nc -q0 $(PS5_HOST) $(LOADER_PORT) < $(ELF) || nc $(PS5_HOST) $(LOADER_PORT) < $(ELF); \
	else \
		python3 -c "import socket,sys; d=open('$(ELF)','rb').read(); s=socket.create_connection(('$(PS5_HOST)',$(LOADER_PORT))); s.sendall(d); s.close(); print('verstuurd', len(d), 'bytes')"; \
	fi

clean:
	rm -f $(ELF)

.PHONY: all send clean
