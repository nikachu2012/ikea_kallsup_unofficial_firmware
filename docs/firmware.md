# How the firmware is put together

[日本語](firmware.ja.md)

## Overview

- The base is JieLi's AC701N soundbox SDK V1.4.2 (`sdk.lock`) with its demo board
  (`board_jl701n_demo`), cut down: no Bluetooth, USB, SD card, microphone, line-in or recording.
- `src/yobikomi.c` adds one app task, `APP_YOBIKOMI_TASK`. The SDK's power-on task switches to it
  as soon as it has started; it plays the clip with the SDK's tone player as an endless list
  (`TONE_REPEAT_BEGIN(-1)`) and handles the two buttons.
- `yobikomi_boot()` runs first in `app_main()`, before any sound: Sound held for 2 s → download
  mode; battery just connected (power-on reset) and no USB power → soft-off; then it starts
  watching the battery temperature.
- With USB power at start-up the SDK goes to its idle task instead, which charges; a long press
  of System switches from there to the power-on task, and so to the player.

## Changes to the SDK (`patches/0001-kallsup-yobikomi.patch`)

| File | Change |
|---|---|
| `board_jl701n_demo_cfg.h` | Bluetooth, music player, PC, UART, USB disk, SD, AD keys, microphone, line-in and recording off; unused decoders (G729, WMA, M4A, ALAC, AMR, DTS) out. Two IO keys: System = PB1, Sound (the SDK's "previous" key) = PG8. Amplifier enable = PA1. DAC `DAC_MODE_L_SINGLE` (LP-RP differential, mono). `ALL_KEY_EVENT_CLICK_ONLY`. Charger on, also while playing. `TCFG_APP_YOBIKOMI_EN` |
| `board_jl701n_demo.c` | two IO keys (the demo's "next" key removed) |
| `app_task.h`, `app_main.c`, `task_key.c`, `Makefile` | the new task and its key table; `yobikomi_boot()` at the start of `app_main()` |
| `power_on.c` | go to the new task after power-on |
| `bt_event_fun.c` | without Bluetooth, `sys_enter_soft_poweroff()` did not set `goto_poweroff_flag`, so the power-off task did nothing and the speaker never switched off; two functions missing from a Bluetooth-less link |
| `app_power_manage.c` | without Bluetooth, an empty battery only went to the idle task; it switches off instead (a Li-ion cell must not be run flat) |
| `audio_dec_tone.c` | tones start at the saved volume instead of the maximum, and use the volume table of `src/yobikomi.c` |

## Things found in the SDK, and what was done

- **Authorization check in some SDK copies.** Copies of V1.4.2 passed around by distributors
  have `cpu/br28/liba/lib_cpu.a`, whose `app_main_init()` hashes the flash's UUID with a built-in
  key and compares it with a value in the chip's OTP; only on a match does it call `app_main()`.
  On other chips the firmware starts, returns without `app_main()`, and resets about every two
  seconds. JieLi's own release has no such library. This project uses JieLi's release and does
  not touch the check or the OTP.
- **Volume.** Tones open their digital volume at `get_max_sys_vol()`, after the volume was
  applied, so they always played at full volume. And without a table the SDK's digital volume
  (`audio_dig_vol_set()`) is linear in the step (`step × 16384 / max`): the
  upper steps differ by less than 1 dB and cannot be told apart, the more so as the amplifier
  limits. The patch starts tones at the saved volume; `yb_vol_list` makes each step 3 dB
  (16 = 0 dB, 12 = −12 dB, 1 = −45 dB). A volume change is also applied to the tone that is playing.
- **DAC mode.** The demo's H2 mode gives about 1.7 Vrms differential at full scale; with the
  amplifier's gain of about 14 that is far beyond what it can deliver, so it clips and its ALC
  pumps all the time. `DAC_MODE_L_SINGLE` (LP-RP, at most 2 Vpp) leaves headroom.
- **Buttons.** The key driver waits for double clicks (about 0.2 s after release), so quick
  presses arrived together. `ALL_KEY_EVENT_CLICK_ONLY` (honoured by `key_driver.c`) sends every
  click at once. Long press and hold events still come; power-off is a long press plus 8 holds,
  about 2 s.
- **Staying off when the battery is connected.** `yobikomi_boot()` checks the reset source
  (`P33_VDDIO_POR_RST` or `P33_VDDIO_LVD_RST`: power from nothing) and calls
  `power_set_soft_poweroff()`, as the SDK's own `TCFG_POWER_ON_NEED_KEY` does.
- **Download mode from the firmware.** `go_mask_usb_updata()` (`apps/common/device/usb/device/msd_upgrade.c`)
  is what the SDK uses for the PC tool's forced upgrade: boot state `UPGRADE_USB_SOFT_KEY` for
  the ROM, then a reset.
- **Charging.** With `TCFG_CHARGE_ENABLE` and `TCFG_CHARGE_POWERON_ENABLE`, the SDK charges while
  playing; plugged in while off it starts in the idle task and charges; switching off with
  the cable in resets into that idle task; unplugging in the idle task switches off.
  Low-battery warnings are ignored while the charger is connected.
- **Battery temperature** (not in the SDK; the stock firmware has it, see
  [hardware.md](hardware.md#battery-temperature)). A 100 ms `sys_timer` (it runs in every task
  and wakes the system) reads PA8, and once a second judges the mean with the stock firmware's
  limits; a change takes effect after 2 s in a row. Differences from the stock firmware:
  - a reading below 16 (the SDK's ADC value before its first sample is 1; or a short) is not a
    temperature: charging is held off, the speaker is not switched off;
  - while charging is held off, it is stopped again if the SDK restarts it (it does when the
    cable is plugged in);
  - in the idle task the LED shows the state: red charging, green full, blinking red held off.
- **Building.** The SDK's post-build step (`download.sh`) needs JieLi-internal tools, so only
  `sdk.elf` is built; `app.bin` is made from its sections in the order the linker script expects
  (`text`, `data`, `moveable_slot`, `data_code`, `overlay_aec`, `overlay_aac`, `ps_ram_data_code`),
  as that step does. `cfg_tool.bin`, `p11_code.bin` and `effect_file/music_base.bin` (as
  `eq_cfg_hw.bin`) come from the SDK tree.

## The image (`tools/pack.py`)

- Built from scratch for `0x2000-0xFDFFF`: `app_area_head` (load address `0x6000100`) with
  `app.bin` and the reserved areas (VM, PRCT, BTIF), then the `tone` directory and the SDK's
  three files, chained as JieLi's `isd_download` does it. The VM starts at the first 4 KiB
  boundary after the chain and is left erased; the firmware formats it.
- The boot area (`0x0-0x1FFF`) and `0xFE000-` come from the dump unchanged: the second-stage
  loader, the chip key, the Bluetooth address and calibration of the unit.
- Encrypted with the chip key from the dump (`kallsup_yobikomi_raw.bin`); also written decrypted
  (`kallsup_yobikomi_dec.bin`).
- Checked: given the stock files, `pack.py` reproduces the stock image's app area byte for byte
  up to the end of its chain.
- Sounds: the two clips as `tone/no4.mp3` and `tone/no2.mp3` (24 kHz mono 32 kbit/s, scaled by
  0.89 against clipping); the power-off and low-battery sounds are made by `tools/beep.py`.
