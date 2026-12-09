# Makefile for ps5-ftp-payload — builds with the PS5 Payload SDK (prospero-clang).
#
# Requires the SDK to be installed and PS5_PAYLOAD_SDK to be set, e.g.:
#   export PS5_PAYLOAD_SDK=/opt/ps5-payload-sdk
#
# Build:   make
# Send:    make send PS5_HOST=192.168.x.x     (sends the .elf to loader port 9021)
# Clean:   make clean

ELF      := ps5-ftp.elf
SRC      := ftp_payload.c

# port the loader listens on, on the PS5
PS5_HOST ?= ps5
LOADER_PORT ?= 9021

ifdef PS5_PAYLOAD_SDK
    include $(PS5_PAYLOAD_SDK)/toolchain/prospero.mk
else
    $(error Set PS5_PAYLOAD_SDK first, e.g. export PS5_PAYLOAD_SDK=/opt/ps5-payload-sdk)
endif

CFLAGS ?= -Wall -O2

all: $(ELF)

$(ELF): $(SRC)
	$(CC) $(CFLAGS) -o $@ $<

# send the payload to the ELF loader on the PS5
send: $(ELF)
	@echo "Sending payload to $(PS5_HOST):$(LOADER_PORT) ..."
	@if command -v nc >/dev/null 2>&1; then \
		nc -q0 $(PS5_HOST) $(LOADER_PORT) < $(ELF) || nc $(PS5_HOST) $(LOADER_PORT) < $(ELF); \
	else \
		python3 -c "import socket,sys; d=open('$(ELF)','rb').read(); s=socket.create_connection(('$(PS5_HOST)',$(LOADER_PORT))); s.sendall(d); s.close(); print('sent', len(d), 'bytes')"; \
	fi

clean:
	rm -f $(ELF)

.PHONY: all send clean
