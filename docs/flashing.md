# Flashing

[日本語](flashing.ja.md)

How to read the KALLSUP's flash, write this firmware, and go back to the stock firmware.
Done from macOS (Apple silicon) on one unit; see [Platforms](#platforms) for other systems.

The chip's boot ROM has a USB download mode (UBOOT). It enters it in one of two ways:

- **USB_KEY:** a key clocked into the USB data lines right after power-on. The stock firmware has
  no other way in, so the first time needs a Raspberry Pi Pico wired to the board.
- **From this firmware:** hold the Sound button while switching on (`--no-key`). Once this
  firmware is on the speaker, the Pico is not needed.

Either way, the computer talks to the chip through a USB cable soldered to the board's test pads.
The speaker's USB-C port is for charging only: its data pins are not connected to the chip.

In UBOOT the chip shows up as a USB mass-storage device `4c4a:3442` ("BR28 UBOOT1.00").
`kallsup-flash` loads JieLi's RAM loader into it (through kagaimiq's jl-uboot-tool) and then
reads and writes the flash.

## You need

- A Raspberry Pi Pico (RP2040) with MicroPython, two 100 Ω resistors and one 10 kΩ resistor
  (4.7 k to 47 k is fine).
- A USB cable for the computer, cut open so the wires can go to the board (D+, D-, GND).
  Leave its VBUS (5 V) unconnected: the speaker runs on its battery.
  On a Mac with USB-C ports, a USB-A cable through a USB-C to USB-A adapter works: the adapter
  has the resistor that makes the Mac turn the data lines on.
- A soldering iron. The pads are on the back of the board.
- macOS, Python 3, git, `libusb` (`brew install libusb`); Docker for the build.

## Wiring

Test pads named as in the public board notes
([CaputoDavide93/Kallsup-Sendspin-Music-Assistant, docs/board-notes.md](https://github.com/CaputoDavide93/Kallsup-Sendspin-Music-Assistant/blob/main/docs/board-notes.md)).

| From | Through | To | What for |
|---|---|---|---|
| Pico GP6 (pin 9) | 100 Ω | `USB_DP1` | D+: USB_KEY clock |
| Pico GP7 (pin 10) | 100 Ω | `USB_DM1` | D-: USB_KEY data |
| Pico GND (pin 8) | | `GND1` | common ground |
| Pico GP8 (pin 11) | 10 kΩ | `VCC_BAT` | sees the battery being connected: the key starts at that moment |
| computer cable D+ (USB-A pin 3) | | `USB_DP1` | host |
| computer cable D- (USB-A pin 2) | | `USB_DM1` | host |
| computer cable GND (USB-A pin 4) | | `GND1` | host |
| computer cable VBUS (USB-A pin 1) | | **nothing** | |

- Check which wire of the cable is D+ and which is D- with a meter, not by colour.
- The battery connector is the power switch for the first steps: unplug and plug it.
- Plug the computer cable into a port of the computer itself, not into a hub shared with other
  devices: right after the key, the chip calibrates its clock from the host's 1 ms frames, and
  a busy single-TT hub can upset that. The Pico can go through a hub.
- Fix the wires so they do not move: a wire coming loose while the key is sent is the most
  common reason for a failed attempt.

## Once: software

```sh
flash/kallsup-flash setup     # .venv with the Python packages; jl-uboot-tool into build/ (+ macOS patch)
flash/kallsup-flash pico      # copies flash/pico/usbkey.py onto the Pico (MicroPython must be on it)
```

On macOS: System Settings → Privacy & Security → "Allow accessories to connect": set it to
"Always" while you work (with "Ask", a new USB device gets no data until it is approved, and
UBOOT does not wait). Set it back afterwards.

## 1. Read the stock firmware (keep it)

1. Unplug the battery and wait 10 seconds.
2. `sudo flash/kallsup-flash dump`
3. When the Pico prints `WAITING ... plug the battery in now`, plug the battery in (within 60 s).
   No button.
4. The flash (1 MiB) is read twice. When both reads match, it is kept as
   `backups/kallsup_YYYYMMDD-HHMMSS.bin`.

**Keep that file somewhere safe.** It is the only way back to the stock firmware: it holds the
unit's chip key, Bluetooth address and calibration, and a dump from another unit does not work.
It may also hold Bluetooth pairing data: do not publish it.

If macOS says it cannot read the disk, choose **Ignore**. Never initialise it.

## 2. Build

```sh
scripts/build.sh --dump backups/kallsup_YYYYMMDD-HHMMSS.bin --sound1 first.wav --sound2 second.wav
flash/kallsup-flash check build/out/kallsup_yobikomi_dec.bin
```

## 3. Write

```sh
sudo flash/kallsup-flash write build/out/kallsup_yobikomi_dec.bin
```

With the battery unplugged at the start, as for the dump. The tool then:

1. checks the image (layout, CRCs) and takes the chip key from it;
2. waits for UBOOT, loads the RAM loader, and refuses to go on if the chip's key is not the image's;
3. reads the whole flash twice and keeps it as `backups/flash_YYYYMMDD-HHMMSS.bin`;
4. erases and writes only the 4 KiB sectors that differ, within `0x2000-0xFE000`
   (the boot area below and the unit's own data above are never written), reading each one back;
5. reads the whole flash again and compares.

After `RESULT: ... == image`, the chip is still in UBOOT: unplug the battery and plug it back in.
The speaker stays off; press System to play. The first start formats the settings area, so the
volume starts at 12.

## Later writes

With this firmware on the speaker:

```sh
sudo flash/kallsup-flash write build/out/kallsup_yobikomi_dec.bin --no-key
```

The Pico is not needed any more: its three wires can be removed (if they stay, keep the Pico
plugged in). The computer cable on the pads stays: every write goes through it (the USB-C port
has no data lines).

First unplug the USB-C (charging) cable: while it is in, the chip keeps running in the charging
state even when the speaker looks off, so System does not restart it and the held Sound button
is never seen. Then, when the tool says so, with the speaker off: hold Sound, press System
(or connect the battery), keep holding about 2 s. The LED is blue while held and goes dark when UBOOT is entered.
`verify` instead of `write` only compares (nothing is written).

## Back to the stock firmware

```sh
sudo flash/kallsup-flash write backups/kallsup_YYYYMMDD-HHMMSS.bin            # with the Pico
sudo flash/kallsup-flash write backups/kallsup_YYYYMMDD-HHMMSS.bin --no-key   # while this firmware is on
```

A bad write is never final: UBOOT is in the chip's ROM, not in the flash, so the Pico key always
works, whatever the flash holds.

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| `no 4c4a device: UBOOT not reached` (with the Pico) | the battery was plugged in late or unsteadily, a wire moved, or the computer cable is on a busy hub | unplug the battery, wait, run it again; fix the wires |
| `no 4c4a device` (`--no-key`) | the speaker was on (playing), or the USB-C charging cable was in: the held Sound button is only seen when the chip starts from off | unplug USB-C; switch it off (hold System 2 s); then hold Sound and press System |
| `no 4c4a device`, although the LED went blue and then dark | the chip is in UBOOT, but the computer does not see it: the computer cable is not plugged in, or is on a hub | plug the computer cable into a port of the computer itself; if the Pico is wired to D+/D-, keep it plugged in too (unpowered, it may hold the lines down); reconnect the battery and run again |
| the Pico prints `ABORT: trigger GP8 is already high` | the battery is still connected | unplug it, run again |
| the Pico prints `ABORT: D+ already reads high` | the speaker is on (the stock firmware pulls D+ up) | unplug the battery |
| ACK, then the stock firmware starts | the key was cut short (the power sense or a data wire dropped) | fix the wires; `--ignore-drops` if only the sense wire is flaky |
| `run with sudo` | detaching the OS's disk driver from the device needs root | use sudo |
| `the image is for chip key ..., this chip has ...` | the image was built from another unit's dump | build with this unit's dump |

Never send the key to a chip without power (for instance by running the key with the battery
out and no power sense wired): the chip is then fed through its pins' protection diodes,
half-starts and gives false answers. `kallsup-flash` waits for `VCC_BAT` and lets go of the lines
whenever the power drops.

## Platforms

- **macOS:** tested. UBOOT is reached through pyusb (libusb), which needs sudo to detach the
  system's mass-storage driver; `jl-uboot-tool-macos.patch` adds this backend.
- **Linux:** not tested. jl-uboot-tool talks to UBOOT through `/dev/sg*` there, while
  `kallsup-flash` looks the device up with pyusb; it would need adapting.
- **Windows:** not tested; jl-uboot-tool has a Windows backend, `kallsup-flash` is a bash script.
- The build (`scripts/build.sh`) only needs Docker and runs anywhere Docker does.
