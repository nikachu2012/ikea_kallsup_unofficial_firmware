#!/usr/bin/env bash
# Run by scripts/build.sh in the build container:
#   /w     patched SDK tree        /opt/jieli  toolchain     /src  this repository (read-only)
#   /out   output                  /in/dump.bin, /in/sound1, /in/sound2
set -euo pipefail
ulimit -n 8192
bin=/opt/jieli/pi32v2/bin
res=/out/res
tone=/out/tone
mkdir -p $res $tone

echo "=== compile ==="
cd /w
# pre_build makes the linker script; the SDK's post-build step needs JieLi-internal tools, so
# only the ELF is built and app.bin is made below, the same way that step does.
make pre_build >/dev/null
make -j"$(nproc)" cpu/br28/tools/sdk.elf 2>&1 | grep -v '^+CC\|^+AS\|stack size limit exceeded\|different target triples' || true
[[ -f cpu/br28/tools/sdk.elf ]] || { echo "build failed" >&2; exit 1; }
cd cpu/br28/tools
for s in text data moveable_slot data_code overlay_aec overlay_aac ps_ram_data_code; do
  $bin/objcopy -O binary -j .$s sdk.elf $res/sec_$s.bin
done
cat $res/sec_{text,data,moveable_slot,data_code,overlay_aec,overlay_aac,ps_ram_data_code}.bin > $res/app.bin
rm -f $res/sec_*.bin
cp cfg_tool.bin p11_code.bin $res/
cp effect_file/music_base.bin $res/eq_cfg_hw.bin     # what download.c picks for this configuration
$bin/objdump -section-headers -address-mask=0x7ffffff sdk.elf | sed -n '/\.text\|\.data \|\.bss/p'
ls -l $res/app.bin

echo "=== sounds (${RATE} kHz mono, ${KBPS} kbit/s) ==="
enc() { lame --quiet -m m --resample "$RATE" -b "$KBPS" --cbr -q 0 -t "$@"; }
enc --scale 0.89 /in/sound1 $tone/no4.mp3
enc --scale 0.89 /in/sound2 $tone/no2.mp3
for t in power_off low_power; do
  python3 -I /src/tools/beep.py $t /tmp/$t.wav
  enc /tmp/$t.wav $tone/$t.mp3      # same format as the sounds: no sample rate change between them
done
ls -l $tone

echo "=== image ==="
python3 -I /src/tools/pack.py --dump /in/dump.bin --app $res/app.bin --res $res \
  --tone no4.mp3=$tone/no4.mp3 --tone no2.mp3=$tone/no2.mp3 \
  --tone power_off.mp3=$tone/power_off.mp3 --tone low_power.mp3=$tone/low_power.mp3 \
  --out /out/kallsup_yobikomi
