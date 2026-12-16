CXX      ?= g++
CXXFLAGS ?= -O3 -march=native
CXXFLAGS += -std=c++20 -fPIC -fno-math-errno -Wall -Wextra
PW_FLAGS := $(shell pkg-config --cflags libpipewire-0.3 | sed 's/-I/-isystem /g')
PW_LIBS  := $(shell pkg-config --libs libpipewire-0.3)
LIB      := build/libdjyx.so

$(LIB): engine/capi.cpp $(wildcard engine/*.hpp)
	@mkdir -p build
	$(CXX) $(CXXFLAGS) $(PW_FLAGS) -shared -o $@ $< $(PW_LIBS)

run: $(LIB)
	python -m djyx

test: $(LIB)
	python tests/test_engine.py
	python tests/test_ui.py

clean:
	rm -rf build

.PHONY: run test clean
