#!/usr/bin/env python3
"""Compare or write the KALLSUP's flash through UBOOT (run as root, via kallsup-flash).

  jlflash.py --device usb:B:A --expect-key 0xKKKK --backup OUT verify IMAGE
  jlflash.py --device usb:B:A --expect-key 0xKKKK --backup OUT write  IMAGE
  option: --only 0x2000-0xFE000   compare/write only the sectors in this range; outside it the
                                  flash is left as it is (and checked to be unchanged at the end)

IMAGE must be a raw (encrypted) image the size of the flash; fwimage.py prepare makes one.
--expect-key is the chip key in IMAGE: a chip with another key is not touched.
Both modes read the whole flash twice first and save it to --backup.
write then erases and programs only the 4 KiB sectors that differ, reads each
one back, and finally reads the whole flash again and compares it to IMAGE.

The UBOOT protocol and the RAM loader come from kagaimiq/jl-uboot-tool, fetched by
"kallsup-flash setup" (JL_UBOOT_TOOL points at it).

SPDX-License-Identifier: MIT
"""
import os
import argparse
import hashlib
import sys
import time
from pathlib import Path

TOOL = Path(os.environ.get('JL_UBOOT_TOOL') or Path(__file__).resolve().parent.parent / 'build' / 'jl-uboot-tool')
sys.path.insert(0, str(TOOL))

import yaml                                                    # noqa: E402
from jltech.uboot import JL_MSCDevice, JL_UBOOT, JL_LoaderV2  # noqa: E402

SECTOR = 0x1000

ap = argparse.ArgumentParser()
ap.add_argument('--device', required=True)
ap.add_argument('--expect-key', type=lambda s: int(s, 0), required=True)
ap.add_argument('--backup', required=True)
ap.add_argument('--only', help='START-END, e.g. 0x0-0x2000 (sector aligned)')
ap.add_argument('mode', choices=['verify', 'write'])
ap.add_argument('image')
args = ap.parse_args()

img = Path(args.image).read_bytes()
only = None
if args.only:
    a_, b_ = (int(x, 0) for x in args.only.split('-'))
    if a_ % 0x1000 or b_ % 0x1000 or not a_ < b_ <= len(img):
        print(f'ABORT: --only {args.only}: need 4 KiB aligned START < END <= image size')
        sys.exit(1)
    only = (a_, b_)


def die(msg, code=1):
    print('ABORT:', msg)
    sys.exit(code)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read_flash(ldr, size, step, start=0, quiet=False):
    out = bytearray()
    t = time.time()
    while len(out) < size:
        out += ldr.flash_read(start + len(out), min(step, size - len(out)))
    if not quiet:
        print(f'  read {size} bytes in {time.time() - t:.1f} s')
    return bytes(out)


def start_loader(dev):
    vendor, product, _rev = dev.inquiry()
    chip = vendor.lower()
    if chip != 'br28':
        die(f'chip is "{vendor}", this tool is only for the KALLSUP\'s BR28')
    if product == 'UBOOT1.00':
        spec = yaml.safe_load(open(TOOL / 'data' / 'usb-loaders.yaml'))[chip]
        boot = JL_UBOOT(dev.dev)
        addr = spec['address']
        # BR28's UBOOT1.00 takes the MengLi-scrambled loader as stored: no re-scrambling
        with open(TOOL / 'data' / spec['file'], 'rb') as f:
            while block := f.read(spec.get('block-size', 512)):
                boot.mem_write(addr, block)
                addr += len(block)
        boot.mem_jump(spec['address'], 0x0001)   # target 1 = SPI NOR, as for the dump
        print('loader started')
    else:
        print(f'device says "{product}": assuming the loader is already running')
    return JL_LoaderV2(dev.dev)


def sectors_differing(a, b):
    return [o for o in range(0, len(a), SECTOR) if a[o:o + SECTOR] != b[o:o + SECTOR]]


def ranges(secs):
    out = []
    for s in secs:
        if out and out[-1][1] == s:
            out[-1][1] = s + SECTOR
        else:
            out.append([s, s + SECTOR])
    return ', '.join(f'0x{a:06X}-0x{b - 1:06X}' for a, b in out)


with JL_MSCDevice(args.device) as dev:
    ldr = start_loader(dev)

    key = ldr.chip_key()
    print(f'chip key 0x{key:04X}')
    if key != args.expect_key:
        die(f'the image is for chip key 0x{args.expect_key:04X}, this chip has 0x{key:04X}')

    fid = ldr.online_device()['id']
    size = 1 << (fid & 0xFF)
    print(f'flash ID 0x{fid:06X} = {size // 1024} KiB')
    if len(img) != size:
        die(f'image is {len(img)} bytes, flash is {size}')

    try:
        step = ldr.usb_buffer_size() or 512
    except Exception:
        step = 512

    print('reading the flash twice (backup)')
    cur = read_flash(ldr, size, step)
    cur2 = read_flash(ldr, size, step)
    if cur != cur2:
        die('the two reads differ: the link is not reliable, nothing was written')
    Path(args.backup).write_bytes(cur)
    print(f'backup: {args.backup}  sha256 {sha(cur)}')

    diff = sectors_differing(cur, img)
    if only:
        outside = [o for o in diff if not only[0] <= o < only[1]]
        diff = [o for o in diff if only[0] <= o < only[1]]
        print(f'--only 0x{only[0]:X}-0x{only[1]:X}: '
              + (f'{len(outside)} sector(s) outside differ and are left alone: {ranges(outside)}'
                 if outside else 'nothing outside it differs'))
    if not diff:
        print('RESULT: the flash already matches the image, nothing to write')
        sys.exit(0)
    print(f'{len(diff)} sector(s) of 4 KiB differ: {ranges(diff)}')

    if args.mode == 'verify':
        print('RESULT: verify only, nothing was written')
        sys.exit(0)

    t = time.time()
    for n, off in enumerate(diff, 1):
        want = img[off:off + SECTOR]
        for attempt in (1, 2):
            ldr.flash_erase_sector(off)
            for p in range(0, SECTOR, step):
                chunk = want[p:p + step]
                if chunk != b'\xff' * len(chunk):     # erased flash already reads 0xFF
                    ldr.flash_write(off + p, chunk)
            got = read_flash(ldr, SECTOR, step, start=off, quiet=True)
            if got == want:
                break
            print(f'  0x{off:06X}: read-back mismatch (attempt {attempt})')
        else:
            same_as_before = got == cur[off:off + SECTOR]
            die(f'sector 0x{off:06X} would not take the data'
                + (' (unchanged: the flash may be write-protected)' if same_as_before else '')
                + f'. Write the backup back with: sudo flash/kallsup-flash write {args.backup}', 4)
        print(f'  [{n}/{len(diff)}] 0x{off:06X} ok')
    print(f'wrote {len(diff)} sector(s) in {time.time() - t:.1f} s')

    print('reading the whole flash back')
    final = read_flash(ldr, size, step)
    if only:
        expect = cur[:only[0]] + img[only[0]:only[1]] + cur[only[1]:]
        if final != expect:
            die(f'final read is not "backup with 0x{only[0]:X}-0x{only[1]:X} from the image": '
                f'{ranges(sectors_differing(final, expect))}. '
                f'Write the backup back with: sudo flash/kallsup-flash write {args.backup}', 5)
        print(f'RESULT: 0x{only[0]:X}-0x{only[1]:X} == image, the rest unchanged; flash sha256 {sha(final)}')
    elif final != img:
        die(f'final read does not match the image: {ranges(sectors_differing(final, img))}. '
            f'Write the backup back with: sudo flash/kallsup-flash write {args.backup}', 5)
    else:
        print(f'RESULT: flash == image, sha256 {sha(final)}')
    print('Unplug the battery and plug it back in to boot the new firmware.')
