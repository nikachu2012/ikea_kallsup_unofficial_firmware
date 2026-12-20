# ikea_kallsup_unofficial_firmware

[日本語](README.ja.md)

Unofficial replacement firmware for the IKEA KALLSUP Bluetooth speaker, built from scratch on the
chip maker's public SDK, with the tools to read, back up and write the speaker's flash.

What it does now: it turns the speaker into a *yobikomi* box, a small speaker that plays one of
two sound clips over and over, like the looping calls you hear at Japanese shop fronts and market
stalls. No Bluetooth, no phone: switch it on and it plays.

It is built from JieLi's public SDK for the speaker's chip (JL7016C8, AC701N family), with a
small patch and one source file of its own. The SDK, the toolchain and the built binaries are
not part of this repository: `scripts/build.sh` fetches them and builds the image in a container.

> **Status:** tested on one unit. Playback, both buttons, power on and off, the LED, entering the
> download mode from the buttons, and charging while switched off work. Charging up to "full"
> and charging while it plays have not been watched yet.
>
> This replaces the stock firmware (Bluetooth and all). The only way back is a dump of your own
> unit's flash, made before the first write (the procedure makes one). Opening the speaker and
> soldering to the board are needed once. Not affiliated with IKEA or JieLi. At your own risk.

## What it does

| Button | Action | Result |
|---|---|---|
| Sound | press | volume up one step (each press counts at once) |
| Sound | long press | switch to the other clip (every power-on starts with the first) |
| System (power) | press | volume down one step |
| System | hold about 2 s | power off (a short sound) |
| System | press while off | power on |
| Sound held | while off and with USB-C unplugged: press System (or connect the battery), keep both about 2 s | download mode (UBOOT) for reflashing; the LED is blue while held, then goes dark |

- Connecting the battery leaves it off; the System button switches it on.
- 16 volume steps of 3 dB; 12 at first; kept across power-offs.
- LED: on while playing (whitish); a short dark blink when the volume or the clip changes;
  red after a low-battery warning.
- Low battery: two short beeps every minute (about 3.4 V); it switches off at about 3.3 V.
- Charging from USB-C, with the chip's own charger and the same settings as the stock firmware
  (4.2 V, 200 mA), also while it plays. Plugged in while off, it only charges: LED red =
  charging, green = full, blinking red = held off by the battery temperature; hold System about
  2 s to play. Unplugging then switches it off. Switching off with System while plugged in
  also leaves it charging.
- The battery temperature is watched as the stock firmware does: charging stops below about 0 °C
  or above about 45 °C and resumes between about 10 and 30 °C; at about 60 °C it switches off.
  Without a usable temperature reading it does not charge.

## Caution

- It charges a Li-ion cell. The settings and the temperature limits are the stock firmware's,
  but this has been watched on one unit only, and not yet up to full. Stay near it while it
  charges; unplug at once if it gets hot or the battery swells.
- The pins (amplifier enable, LED, temperature) were checked on one board. Another board
  revision may differ.

## Getting it onto a speaker

The whole procedure, with the wiring, is in **[docs/flashing.md](docs/flashing.md)**. In short:

1. Open the speaker and wire a Raspberry Pi Pico and a USB cable to the test pads
   (D+, D-, GND, battery sense). The Pico sends the chip's USB_KEY at power-on, which puts its
   boot ROM into the USB download mode (UBOOT).
2. `flash/kallsup-flash setup`, `flash/kallsup-flash pico` (once).
3. `sudo flash/kallsup-flash dump`: read your unit's flash. **Keep this file**: it is the way back
   to the stock firmware, and the build takes the unit's boot area and calibration data from it.
4. Build (below) with that dump and two sound files.
5. `sudo flash/kallsup-flash write build/out/kallsup_yobikomi_dec.bin`, then reconnect the battery.

From then on the Pico is not needed: with the cable on the pads, hold Sound while switching on,
and use `--no-key`. The USB-C port is for charging only, so the cable on the pads stays.
Flashing has been done from macOS only (see the notes in docs/flashing.md).

## Build

Needs git, curl, tar and Docker (able to run linux/amd64 containers; Apple silicon is fine).

```sh
scripts/build.sh --dump backups/kallsup_YYYYMMDD-HHMMSS.bin --sound1 first.wav --sound2 second.wav
```

- Fetches the SDK (JieLi's own GitLab, the commit in `sdk.lock`), applies `patches/`, adds
  `src/yobikomi.c` and builds in a container. The toolchain comes from JieLi's public URL and is
  checked against its sha256; if that URL serves a newer version, get
  `jieli-linux-toolchains-20260730.1.tar.xz` and pass it with `--toolchain`.
- The sounds (WAV, AIFF, MP3: anything lame reads; about two minutes together at most) are
  converted to 24 kHz mono 32 kbit/s MP3 (`--kbps`, `--rate`).
- Output in `build/out/`: `kallsup_yobikomi_dec.bin` (decrypted image), `kallsup_yobikomi_raw.bin`
  (encrypted with your unit's chip key, exactly as in the flash), `tone/` (the converted sounds,
  to listen to before writing).
- Use your own unit's dump. Another unit's dump gives an image for that unit's chip key, and
  `kallsup-flash` refuses to write it.

## Documents

| | |
|---|---|
| [docs/flashing.md](docs/flashing.md) | wiring, the first dump and write, later writes, going back to stock, troubleshooting |
| [docs/hardware.md](docs/hardware.md) | what is known about the board: pins, LED, charger, battery temperature, flash layout, download mode; with sources |
| [docs/firmware.md](docs/firmware.md) | how the firmware is put together: the SDK changes and why, the image, what was found in the SDK |

## Repository

| Path | |
|---|---|
| `src/yobikomi.c` | the app: playback loop, buttons, volume, LED, start-up checks, battery temperature |
| `patches/0001-kallsup-yobikomi.patch` | changes to the SDK (board settings, the task, fixes for a build without Bluetooth) |
| `sdk.lock` | which SDK and toolchain `build.sh` fetches |
| `scripts/` | `build.sh` (host) and `in-container.sh` |
| `docker/` | the build container (Debian, lame) |
| `tools/pack.py` | builds the flash image from the SDK output, the sounds and the dump |
| `tools/beep.py` | makes the power-off and low-battery sounds |
| `tools/third_party/jltech/` | CRC and ciphers from kagaimiq/jl-misctools (MIT) |
| `flash/kallsup-flash` | dump, check, verify and write the flash through UBOOT |
| `flash/fwimage.py`, `flash/jlflash.py` | image check, and the sector-by-sector writer |
| `flash/pico/usbkey.py` | USB_KEY sender for a Raspberry Pi Pico (MicroPython) |
| `flash/jl-uboot-tool.lock`, `flash/jl-uboot-tool-macos.patch` | the UBOOT tool fetched by `setup`, and the macOS backend added to it |

## How it was made

- Used: JieLi's public SDK and toolchain; the JL7016C datasheet and reference schematic (in the
  SDK's `doc/`); kagaimiq's public documentation and code on JieLi flash formats, ciphers and the
  download mode (jielie, jl-misctools, jl-uboot-tool; MIT); public board notes; tests on the unit
  (buttons, the amplifier's enable pin).
- Read from the stock firmware, as facts only: the LED pins, timers and colour mix; the charger
  settings; how and where the battery temperature is read, and its limits. These were written
  down as pin numbers and values, and the code here was written from them with the SDK's public
  API. No code or data of the stock firmware (functions, tables, sounds) is used.
- Not distributed: the SDK and the toolchain (fetched at build time), anything built from them,
  JieLi's loader binaries (part of jl-uboot-tool, fetched by `setup`), dumps.
  `patches/` holds differences to SDK files, with a few lines of context.
- The SDK is the one JieLi publishes itself (`sdk.lock`). Some copies of the same release that
  distributors pass around add an authorization check (`app_main_init()` in
  `cpu/br28/liba/lib_cpu.a`) that keeps the firmware from starting on chips bought elsewhere,
  such as the KALLSUP's: built from those, it resets over and over and never plays.

## Licence

MIT (`LICENSE`), for everything in this repository except `tools/third_party/jltech/`
(kagaimiq/jl-misctools, MIT, see its `LICENSE` and `UPSTREAM.txt`).
The SDK and the toolchain are JieLi's and come under their terms (the SDK repository has no
licence file); they are not included.
You are responsible for the rights to the sounds you build in.

## Thanks

- [kagaimiq](https://github.com/kagaimiq): jielie (JieLi chip documentation), jl-misctools, jl-uboot-tool.
- [Tom-Rfid/jieli-usbkey-unbrick](https://github.com/Tom-Rfid/jieli-usbkey-unbrick): sending USB_KEY from a Raspberry Pi.
- [CaputoDavide93/Kallsup-Sendspin-Music-Assistant](https://github.com/CaputoDavide93/Kallsup-Sendspin-Music-Assistant): KALLSUP board notes.
