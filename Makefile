# Written by install.sh to remember a portable build.
-include config.mk

CXX      ?= g++
CXXFLAGS ?= -O3 -march=native
CXXFLAGS += -std=c++20 -fPIC -fno-math-errno -Wall -Wextra
PW_FLAGS := $(shell pkg-config --cflags libpipewire-0.3 | sed 's/-I/-isystem /g')
PW_LIBS  := $(shell pkg-config --libs libpipewire-0.3)
DATA     := $(or $(XDG_DATA_HOME),$(HOME)/.local/share)
LIB      := build/libdjyx.so

$(LIB): engine/capi.cpp $(wildcard engine/*.hpp config.mk)
	@mkdir -p build
	$(CXX) $(CXXFLAGS) $(PW_FLAGS) -shared -o $@ $< $(PW_LIBS)

all: $(LIB)

run: $(LIB)
	python -m djyx

test: $(LIB)
	python tests/test_engine.py
	python tests/test_ui.py

# Adds DJyx to the application menu for the current user.
install: $(LIB)
	install -Dm644 djyx/assets/djyx.svg "$(DATA)/icons/hicolor/scalable/apps/djyx.svg"
	mkdir -p "$(DATA)/applications"
	sed 's|@DIR@|$(CURDIR)|' djyx/assets/djyx.desktop.in > "$(DATA)/applications/djyx.desktop"
	-kbuildsycoca6 2>/dev/null
# A running Plasma remembers icons it failed to find; this asks it to look again.
	-dbus-send --session --type=signal /KIconLoader org.kde.KIconLoader.iconChanged int32:0

uninstall:
	rm -f "$(DATA)/icons/hicolor/scalable/apps/djyx.svg" "$(DATA)/applications/djyx.desktop"

clean:
	rm -rf build

.DEFAULT_GOAL := all

.PHONY: all run test install uninstall clean
