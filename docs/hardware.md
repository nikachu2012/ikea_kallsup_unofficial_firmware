# Hardware notes

[日本語](hardware.ja.md)

What this firmware relies on, and where each fact comes from. Everything was seen on one unit;
another board revision may differ.

Sources: **[notes]** the public board notes
([CaputoDavide93/Kallsup-Sendspin-Music-Assistant, docs/board-notes.md](https://github.com/CaputoDavide93/Kallsup-Sendspin-Music-Assistant/blob/main/docs/board-notes.md)),
**[ds]** the JL7016C datasheet and reference schematic (in the SDK's `doc/`),
**[sdk]** the SDK source, **[test]** tests on the unit, **[stock]** read from the stock firmware
(facts only; see the README).

## Parts

| | | |
|---|---|---|
| SoC | JieLi JL7016C8 (BR28, AC701N family), QFN32, 24 MHz crystal | [notes] |
| Flash | inside the SoC, SPI NOR, 1 MiB (ID `0x856014` on the unit tested) | [test] |
| Amplifier | Anatek ANT8817S. `CTRL` pin: above about 2.1 V class D with ALC, 1.3-1.8 V class AB, below 0.4 V or open: off. Gain about 22.8 dB with its 20 kΩ input | [notes] |
| Battery | Li-ion 3.6 V, 750 mAh; USB-C 5 V; speaker 4 Ω 3 W | IKEA |
| Charger | the SoC's own (there is no charger chip on the board) | [notes], [stock] |
| EEPROM | none; settings live in an area of the flash (the SDK's "VM") | [notes], [sdk] |

## Pins

| Pin | QFN32 | Use | Source |
|---|---|---|---|
| PB1 | 15 | System (power) button, to ground when pressed; wakes the chip from soft-off | [ds] reference schematic, [test] |
| PG8 | 4 | Sound button, to ground when pressed | [test] |
| PA1 | 29 | amplifier enable: high = on (to the amplifier's `CTRL`) | [test]: a diagnostic firmware drove each candidate pin high in turn and beeped its number; only PA1 gave sound. The reference schematic uses pins 13 and 14 for this; this board does not |
| DACLP / DACRP | 2 / 1 | audio to the amplifier (used as one differential pair) | [ds], [test] |
| PG6 | 5 | LED, red channel; low = lit | [stock] |
| PG2 | 6 | LED, green channel; low = lit | [stock] |
| PG1 | 7 | LED, blue channel; low = lit | [stock] |
| PA7 | 26 | feeds the battery-temperature divider (driven high while running) | [stock] |
| PA8 | 25 | battery-temperature divider, read by the ADC (`AD_CH_PA8`) | [stock] |
| USB DP / DM | 24 / 23 | test pads `USB_DP1` / `USB_DM1`; the download mode. Not on the USB-C connector | [test] |

The USB-C connector is for charging only: its data pins are not connected to the SoC's USB
(checked with a meter: no continuity to `USB_DP1`/`USB_DM1`; and with the chip in the download
mode, a USB-C cable to a Mac did not bring the device up). Reading and writing the flash always
go through a cable on the pads.

### LED

The board notes list one LED (LED1, "two-colour LED", with R12, R15 and R17): three resistors for
three drive pins. The stock firmware drives each pin with a timer's PWM at 1 kHz (red: TIMER5,
green: TIMER2, blue: TIMER4), duty 0-10000 of high time, so 10000 = off and 0 = fully lit.
Its everyday colour is red 100 %, green about 78 %, blue about 21 %; the colour names come from
its factory-test commands. This firmware does the same with the SDK's `timer_pwm_init()`.

## Charging [stock] [sdk]

The stock firmware uses the SDK's charger driver (`cpu/br28/charge.c`) with these settings,
which are the SDK demo board's, except that charging while switched on is enabled:

| Setting | Value |
|---|---|
| full voltage | 4.20 V (`CHARGE_FULL_V_4199`) |
| full when the current falls to | 10 mA |
| constant current | 200 mA (about 0.27 C for 750 mAh) |
| trickle current | 20 mA |
| charge while switched on | yes |
| LDO5V pull-down | on, 200 kΩ, kept in soft-off |

### Battery temperature

The test pad `BAT_NTC` [notes] belongs to a divider: PA7 (driven high) → upper resistor → PA8 →
NTC → ground. The stock firmware averages 10 ADC readings `adc` of PA8 and computes
`R = 470 × adc / (1024 − adc)`, the NTC against the upper resistor taken as 470. Then:

| R | About (°C) | What happens |
|---|---|---|
| ≤ 29 | 60 or above | switch off, charging or not |
| ≥ 283 for 1 s, while charging | 0 or below | charging stops |
| ≤ 47 for 1 s, while charging | 45 or above | charging stops |
| back to ≤ 181 | 10 | charging resumes after a cold stop |
| back to ≥ 83 | 30 | charging resumes after a hot stop |

The degrees assume a 10 kΩ NTC (B ≈ 3400) with 47 kΩ above it (R = 100 means 10 kΩ); with those,
the limits are the usual 0-45 °C charging range of a Li-ion cell. They are not measured.
This firmware uses the same limits (see [firmware.md](firmware.md)).

## Power and start-up [test] [sdk]

- Connecting the battery is a power-on reset: the SDK's reset sources read
  `MSYS_P11_RST`, `P11_P33_RST` and `P33_VDDIO_POR_RST`.
- From soft-off (the SDK's `power_set_soft_poweroff()`), a falling edge on PB1 wakes the chip; with charging enabled, so does USB power being plugged in or out (LDOIN).

## Flash layout

| Range | Stock | This firmware |
|---|---|---|
| `0x000000-0x001FFF` | flash header, `uboot.boot` (second-stage loader), `isd_config.ini` (with the chip key) | kept as it is, never written |
| `0x002000-` | app area: `app.bin`, `tone` (the stock prompts), `cfg_tool.bin`, `eq_cfg_hw.bin`, `p11_code.bin` | the same structure, built from the SDK and your sounds |
| VM | `0x0D9000-0x0FDFFF` (148 KiB) | from the end of the app area to `0x0FDFFF` (its size depends on the sounds) |
| `0x0FE000-0x0FEFFF` | BTIF: the unit's Bluetooth address and calibration | kept as it is, never written |
| `0x0FF000-0x0FFFFF` | `key_mac` (empty on the unit tested) | kept |

- Ciphers (all position-dependent XOR streams, [kagaimiq/jielie](https://github.com/kagaimiq/jielie)):
  header, file list and `uboot.boot` with the fixed key `0xFFFF`; the app area with the unit's
  16-bit chip key (an eFuse value, readable through UBOOT). VM, BTIF and `key_mac` are plain.
- The chip key differs from unit to unit, so an image only runs on the unit whose key it was
  encrypted with. `kallsup-flash` checks it before writing.
- CRCs: CRC16-CCITT (initial value 0) over each file's data and each 32-byte entry.
- No write protection was set: sectors inside the `PRCT` range (`0x0` up to the VM) could be written.
- VM records: `[crc8][u16 (length << 12) | id][u8][data]` after a `55 aa aa 55` bank header.
  The SDK stores the volume there (`CFG_MUSIC_VOL`, id 86).

## Download mode (UBOOT) [test]

- USB_KEY ([kagaimiq/jielie, isp/usb/usb-key](https://kagaimiq.github.io/jielie/isp/usb/usb-key.html)):
  `0x16EF`, MSB first, repeated; D+ is the clock (latched on the rising edge), D- the data.
  A slow clock (about 9 kHz from MicroPython) is fine.
- The boot ROM only takes the key right after a power-on reset (the battery being connected),
  about 18 ms after power. A wake-up from soft-off by the System button does not look for it.
- After the key it pulls D+ up and calibrates its clock from the host's start-of-frame packets,
  then enumerates as USB mass storage `4c4a:3442`, `BR28 UBOOT1.00`.
- jl-uboot-tool loads JieLi's `br28loader.bin` to RAM `0x120000` and starts it with argument
  `0x0001` (SPI NOR); the loader reads, erases and writes the flash.
- To leave it, reconnect the battery.
- From running firmware: the SDK's `go_mask_usb_updata()` (`msd_upgrade.c`) stores a "USB" boot
  state for the ROM (`nvram_set_boot_state(UPGRADE_USB_SOFT_KEY)`) and resets; the ROM then enters the same mode.
  This firmware calls it when Sound is held at start-up.

## Not known

- The NTC's real type and the upper resistor (the degrees above are an estimate).
- The 2.4 GHz scheme the stock firmware uses to link several speakers.
