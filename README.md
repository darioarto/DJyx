<img src="djyx/assets/djyx.svg" width="96" alt="DJyx logo">

# DJyx

A real-time DJ panel and signal processor for Spotify on Linux. It creates a virtual PipeWire output, runs only Spotify's audio through it and sends the result back to your speakers. It is not built for beginners.

![Panel](docs/panel.png)

## Signal path

```
Spotify → TRIM → [ ISO · PEQ · FILT · DECK · CRUSH · MOD · GATE · ECHO · VERB · COMP ] → WIDTH → OUT → DEVICE EQ → LIMITER
                   └───────────── any order: drag the modules ─────────────┘
```

| Module | What it does |
|---|---|
| ISO | 3-band isolator, 4th-order Linkwitz-Riley, with adjustable crossovers and kills |
| PEQ | 8 bands, 7 shapes, stereo / mid / side / L / R, with a dynamic range per band |
| FILT | One-knob LP–HP sweep, 12 or 24 dB/oct, with resonance and saturation |
| DECK | Quantized roll, reverse and brake; releasing returns to the live position |
| CRUSH · MOD · GATE | Bit depth and sample rate · flanger, phaser, chorus · 16-step gate |
| ECHO · VERB | Tempo-synced tape echo with ducking and freeze · 8-line FDN reverb |
| DEVICE EQ | A second 8-band EQ for the output in use, with its own preamp. Each output keeps its own, loaded automatically |
| COMP · LIMITER | Bus compressor with sidechain filter · lookahead true-peak limiter |

The matrix has 16 routes: 4 LFOs, an envelope follower (full band and lows), the step sequence and 4 macros, to any parameter outside the matrix itself. There are 8 scenes, which never change the device EQ, with morph times set in beats.

![Matrix](docs/matrix.png)

## Viewing mode

`I` or **VIEW** opens a separate, read-only screen for listening: nothing on it changes the sound. It shows the EQ with the mix and device curves and their sum, a large stereo field with phosphor trails, levels, and the song with its cover, album and progress. Around them are a spectrogram, a one-third-octave analyser, loudness, gain reduction and stereo histories, plus tempo, key (with its Camelot code), integrated loudness, loudness range, peak to loudness ratio, maximum true peak, distance from Spotify's −14 LUFS, width and brightness. `F11` fills the screen; `I` or `Esc` returns to the desk. It refreshes as often as the screen allows, up to 120 times a second; `--fps` changes that limit.

![Viewing mode](docs/view.png)

## Install

On Arch Linux:

```
git clone https://github.com/darioarto/DJyx.git
cd DJyx
./install.sh
```

The menu offers to install, update, repair or uninstall, and lets you choose each part. It asks for `sudo` only to install packages from the official repositories. DJyx stays in the folder you cloned, so keep it.

| Command | What it does |
|---|---|
| `./install.sh install --yes` | Installs with the default choices |
| `./install.sh install --portable` | Builds for any 64-bit PC from about 2009 on, for example for a USB drive |
| `./install.sh update` | Downloads the latest version and rebuilds |
| `./install.sh check` | Looks for problems without changing anything |
| `./install.sh repair` | Finds problems and lets you choose what to fix |
| `./install.sh uninstall` | Removes DJyx and asks before deleting your settings |

To run it without installing, use `make run`.

Press **CAPTURE SPOTIFY** to bring the music into the panel. When you close it, Spotify goes back to its normal output.

`python -m djyx --quantum 256` lowers the latency. `--fresh` ignores the saved session.

## Control

`?` lists every shortcut and `:` opens the console. Rest the pointer on any control for 3 seconds to see what it does; `hints off` disables that. `Ctrl+Z` undoes and `Ctrl+Shift+Z` redoes, up to 200 steps.

```
filt.pos -0.4
eq3.gain += 3
map lfo1 filt.pos 0.35
chain deck filt echo
store 2 DROP
scene 2 8
```

On the EQ, `M` switches between the mix and the device equaliser, `C` compares two versions, and holding `B` or dragging a point with the middle button plays only that band.

Sessions, banks and device equalisers are stored in `~/.config/djyx`.

## Limits

- Spotify plays one track per account at a time, so there are no two decks.
- The audio arrives live: a track cannot be sped up or skipped ahead from the panel's buffer.

## Code

- `engine/`: C++20 engine. `params.hpp` is the only parameter table; the interface reads it from there.
- `djyx/`: Python interface built with PySide6.
- `make test`: measures the engine (response, limiter, LUFS, tempo) and tests the interface without touching the system audio.

## Credits

The interface uses [Geist](https://github.com/vercel/geist-font), under the SIL Open Font License (`djyx/assets/Geist-OFL.txt`).

## License

Copyright (C) 2026 Darío Arto

DJyx is free software: you can redistribute it and modify it under the terms of the [GNU General Public License](LICENSE), version 3 or any later version. It comes without any warranty.

The Geist font keeps its own license, the SIL Open Font License 1.1.
