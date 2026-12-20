#!/usr/bin/env python3
"""Build the flash image of the KALLSUP yobikomi firmware.

  pack.py --dump DUMP --app app.bin --res DIR --tone NAME=FILE [--tone ...] --out OUT

DUMP   a 1 MiB flash dump of the unit itself, as flash/kallsup-flash dump writes it (raw = encrypted).
       Only two parts of it are used, and they stay where they are:
         0x00000-0x01FFF  flash header, uboot.boot, isd_config.ini (the unit's chip key)
         0x0FE000-        BTIF and key_mac (Bluetooth address and calibration of this unit)
       Everything in 0x2000-0xFDFFF is built here, from the SDK build output and the sound files.
       The dump never leaves the machine, and nothing of it goes into this repository.
app    app.bin of the SDK build (sections of sdk.elf, as scripts/build.sh makes it)
res    directory with the SDK's cfg_tool.bin, eq_cfg_hw.bin and p11_code.bin
tone   files of the tone directory (mnt/sdfile/res/tone/NAME), in this order
OUT    prefix: OUT_dec.bin (decrypted) and OUT_raw.bin (encrypted with the unit's chip key)

Layout written (the same structure JieLi's isd_download gives a BR28 "new flash fs" image):
  0x2000  app_area_head (dir; load address 0x6000100)
            app.bin  (at 0x2100)
            VM       reserved: settings storage, erased here; the firmware formats it
            PRCT     reserved: 0 .. start of VM
            BTIF     reserved: 0xFE000, 4 KiB (kept from the dump)
          tone (dir), cfg_tool.bin, eq_cfg_hw.bin, p11_code.bin  (chained, last index = 1)
  VM      from the first 4 KiB boundary at least 32 bytes after the chain, to 0xFE000
          (the 32 bytes below it are left erased: isd_download keeps them for a production
          record, the "burn code", which this firmware does not use)

Formats: kagaimiq/jielie (datafmt/newfw.md) and kagaimiq/jl-misctools (MIT, vendored in
third_party/jltech for the CRC and the ciphers).

SPDX-License-Identifier: MIT
"""
import argparse
import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'third_party'))
from jltech.crc import jl_crc16                         # noqa: E402
from jltech.cipher import jl_enc_cipher, jl_sfc_cipher  # noqa: E402
from jltech.chipkeybin import chipkeybin_decode         # noqa: E402

FLASH_SIZE = 0x100000
APP_BASE = 0x2000           # app_dir_head of the boot area points here
APP_LOAD = 0x6000100        # ENTRY of the SDK's isd_config.ini; app.bin is at APP_BASE + 0x100
BTIF_ADDR, BTIF_LEN = 0xFE000, 0x1000
VM_MIN = 0x8000             # 32 KiB, VM_LEN of the SDK's isd_config (a minimum; the VM gets all the rest)
HDRKEY = 0xFFFF

F_FILE, F_DIR = 0x82, 0x83  # flags of files and directories as isd_download writes them to flash


def align(v, a):
    return (v + a - 1) // a * a


def header(off, size, flags, resvd, index, name, data_crc=0, tail=b''):
    """32-byte JLFS entry. data_crc 0 here = to be filled by fixcrc; 0xFFFF = no data CRC.
    tail: the last bytes of the 16-byte name field. isd_download puts the reserved area's
    setting from isd_config.ini there (VM: its minimum length, PRCT: "CODE", BTIF: "AUTO")."""
    raw = name.encode('ascii') + b'\0'
    assert len(raw) + len(tail) <= 16, name
    field = raw + b'\xff' * (16 - len(raw) - len(tail)) + tail
    body = struct.pack('<HIIBBH16s', data_crc, off, size, flags, resvd, index, field)
    return struct.pack('<H', jl_crc16(body)) + body


class Entry:
    def __init__(self, buf, off, base, interleaved):
        hcrc, body = struct.unpack_from('<H30s', buf, off)
        if jl_crc16(body) != hcrc:
            raise ValueError(f'JLFS header CRC mismatch at 0x{off:X}')
        (self.data_crc, self.offset, self.size, self.flags, self.resvd, self.index,
         rawname) = struct.unpack('<HIIBBH16s', body)
        self.name = rawname.split(b'\0')[0].decode('ascii', 'replace')
        self.hdr = off
        if self.flags & 0x10:               # reserved area: absolute flash address
            self.data, self.len = self.offset, self.size
        elif interleaved:                   # chained entry: data right after its header
            self.data, self.len = off + 32, self.size - 32
        else:
            self.data, self.len = base + self.offset, self.size
        self.children = []

    @property
    def reserved(self):
        return bool(self.flags & 0x10)


def entries(buf, base, first, interleaved):
    out, off = [], first
    while True:
        e = Entry(buf, base + off, base, interleaved)
        out.append(e)
        off += e.size if interleaved else 32
        if e.index != 0:
            return out, base + off


class Layout:
    def __init__(self, dec):
        self.top, _ = entries(dec, 0, 32, False)
        names = [e.name for e in self.top]
        if names[:3] != ['uboot.boot', 'isd_config.ini', 'app_dir_head']:
            raise ValueError(f'unexpected boot area entries {names}')
        self.uboot, ini, app = self.top[:3]
        if app.offset != APP_BASE:
            raise ValueError(f'app_dir_head points at 0x{app.offset:X}, not 0x{APP_BASE:X}')
        ck, ckcrc = struct.unpack_from('<32sH', dec, ini.data)
        self.chipkey = chipkeybin_decode(ck) if jl_crc16(ck) == ckcrc else None
        self.chain, self.end = entries(dec, APP_BASE, 0, True)
        self.sfc_end = max(self.end, align(self.chain[-1].hdr + 32, 32))
        for e in self.chain:
            if e.flags == F_DIR:
                e.children, _ = entries(dec, e.hdr, 32, False)
        self.banks = []                     # uboot.boot: BANKCB headers and bodies
        count, i, base = 1, 0, self.uboot.data
        while i < count:
            h = base + 16 * i
            hdr, hcrc = struct.unpack_from('<14sH', dec, h)
            if jl_crc16(hdr) != hcrc:
                raise ValueError('uboot.boot bank header CRC mismatch')
            n, size, _load, off, _crc = struct.unpack('<HHIIH', hdr)
            count = n if i == 0 else count
            self.banks.append((h, base + off, size))
            i += 1

    def files(self):
        for e in self.chain:
            yield e
            yield from e.children


def cipher(buf, lay, key):
    """The same XOR operation encrypts and decrypts."""
    for e in lay.top:
        jl_enc_cipher(buf, e.hdr, 32, HDRKEY)
    for h, body, n in lay.banks:
        jl_enc_cipher(buf, h, 16, HDRKEY)
        jl_enc_cipher(buf, body, n, HDRKEY)
    jl_sfc_cipher(buf, APP_BASE, lay.sfc_end - APP_BASE, APP_BASE, key)


def decrypt_dump(raw):
    """Raw dump -> decrypted image (the boot area tells where the app area ends)."""
    dec = bytearray(raw)
    off = 32
    while True:                             # top list
        jl_enc_cipher(dec, off, 32, HDRKEY)
        e = Entry(dec, off, 0, False)
        off += 32
        if e.index != 0:
            break
    ub = Entry(dec, 32, 0, False)
    count, i = 1, 0
    while i < count:                        # uboot.boot banks
        h = ub.data + 16 * i
        jl_enc_cipher(dec, h, 16, HDRKEY)
        n, size, _l, boff, _c = struct.unpack_from('<HHIIH', dec, h)
        count = n if i == 0 else count
        jl_enc_cipher(dec, ub.data + boff, size, HDRKEY)
        i += 1
    tops, _ = entries(dec, 0, 32, False)
    ini = [e for e in tops if e.name == 'isd_config.ini'][0]
    ck, ckcrc = struct.unpack_from('<32sH', dec, ini.data)
    if jl_crc16(ck) != ckcrc:
        raise ValueError('no chip key in the dump\'s isd_config.ini')
    key = chipkeybin_decode(ck)
    scratch = bytearray(dec)                # positional cipher: find the chain end first
    jl_sfc_cipher(scratch, APP_BASE, FLASH_SIZE - APP_BASE, APP_BASE, key)
    chain, end = entries(scratch, APP_BASE, 0, True)
    jl_sfc_cipher(dec, APP_BASE, max(end, align(chain[-1].hdr + 32, 32)) - APP_BASE, APP_BASE, key)
    return dec


def fixcrc(dec):
    lay = Layout(dec)

    def fix(e):
        if not e.reserved and e.data_crc != 0xFFFF:
            struct.pack_into('<H', dec, e.hdr + 2, jl_crc16(bytes(dec[e.data:e.data + e.len])))
        struct.pack_into('<H', dec, e.hdr, jl_crc16(bytes(dec[e.hdr + 2:e.hdr + 32])))

    for e in lay.chain:                     # files first: a directory's data holds their headers
        for c in e.children:
            fix(c)
    for e in lay.chain:
        fix(e)


def check_crcs(dec):
    bad = []
    for e in Layout(dec).files():
        if not e.reserved and e.data_crc != 0xFFFF:
            c = jl_crc16(bytes(dec[e.data:e.data + e.len]))
            if c != e.data_crc:
                bad.append(f'{e.name} {e.data_crc:04X}!={c:04X}')
    return bad


def build(dump_dec, app, files_after, tones):
    """files_after: [(name, data)] chained after the tone dir; tones: [(name, data)]."""
    img = bytearray(b'\xff' * FLASH_SIZE)
    img[:APP_BASE] = dump_dec[:APP_BASE]
    img[BTIF_ADDR:] = dump_dec[BTIF_ADDR:]

    # app_area_head + its four children + app.bin
    p = APP_BASE
    img[p + 0x100:p + 0x100 + len(app)] = app
    kids = [('app.bin', 0x100, len(app), F_FILE, 0xFF, 0, b''),
            ('VM', 0, 0, 0x12, 0x81, 0, struct.pack('<I', VM_MIN)),    # place and size set below
            ('PRCT', 0, 0, 0x92, 0x82, 0, b'CODE'),
            ('BTIF', BTIF_ADDR, BTIF_LEN, 0x92, 0x81, 1, b'AUTO')]
    for i, (name, off, size, fl, rs, idx, tail) in enumerate(kids):
        img[p + 32 + 32 * i:p + 64 + 32 * i] = header(off, size, fl, rs, idx, name,
                                                     0xFFFF if fl & 0x10 else 0, tail)
    img[p:p + 32] = header(APP_LOAD, 0x100 + len(app), F_DIR, 0xFF, 0, 'app_area_head')
    p += 0x100 + len(app)

    # tone directory: child headers, then the files, each 16-aligned from the directory header
    t = p
    rel = 32 + 32 * len(tones)
    for i, (name, data) in enumerate(tones):
        rel = align(rel, 16)
        img[t + 32 + 32 * i:t + 64 + 32 * i] = header(rel, len(data), F_FILE, 0xFF,
                                                     1 if i == len(tones) - 1 else 0, name)
        img[t + rel:t + rel + len(data)] = data
        rel += len(data)
    img[t:t + 32] = header(0x20, rel, F_DIR, 0xFF, 0, 'tone')
    p += rel

    # the other files, each header followed by its data
    for i, (name, data) in enumerate(files_after):
        img[p:p + 32] = header(0x20, 32 + len(data), F_FILE, 0xFF,
                               1 if i == len(files_after) - 1 else 0, name)
        img[p + 32:p + 32 + len(data)] = data
        p += 32 + len(data)
    end = p

    # VM: from the first 4 KiB boundary at least 32 bytes after the chain
    vm = ((end + 31) // 0x1000 + 1) * 0x1000
    if BTIF_ADDR - vm < VM_MIN:
        raise SystemExit(f'does not fit: the app area ends at 0x{end:X}, which leaves '
                         f'{BTIF_ADDR - vm} B for the VM (at least {VM_MIN} B needed)')
    for i, (off, size) in ((1, (vm, BTIF_ADDR - vm)), (2, (0, vm))):
        h = APP_BASE + 32 + 32 * i
        struct.pack_into('<II', img, h + 4, off, size)
        struct.pack_into('<H', img, h, jl_crc16(bytes(img[h + 2:h + 32])))
    fixcrc(img)
    return img, end, vm


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--dump', required=True, type=Path)
    ap.add_argument('--app', required=True, type=Path)
    ap.add_argument('--res', required=True, type=Path)
    ap.add_argument('--tone', action='append', default=[], metavar='NAME=FILE')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()

    raw_dump = Path(a.dump).read_bytes()
    if len(raw_dump) != FLASH_SIZE:
        raise SystemExit(f'{a.dump}: {len(raw_dump)} bytes, not a 1 MiB KALLSUP flash dump')
    dump = decrypt_dump(raw_dump)
    dlay = Layout(dump)
    key = dlay.chipkey
    btif = [c for c in dlay.chain[0].children if c.name == 'BTIF']
    if not btif or (btif[0].data, btif[0].len) != (BTIF_ADDR, BTIF_LEN):
        raise SystemExit('the dump has no BTIF at 0xFE000; not a KALLSUP dump this tool knows')
    print(f'dump: chip key {key:04X}, boot area and 0x{BTIF_ADDR:X}- kept')

    app = Path(a.app).read_bytes()
    after = [(n, (a.res / n).read_bytes()) for n in ('cfg_tool.bin', 'eq_cfg_hw.bin', 'p11_code.bin')]
    tones = []
    for spec in a.tone:
        name, _, path = spec.partition('=')
        tones.append((name, Path(path).read_bytes()))

    img, end, vm = build(dump, app, after, tones)
    lay = Layout(img)
    bad = check_crcs(img)
    if bad:
        raise SystemExit('CRC mismatch after building: ' + ', '.join(bad))
    raw = bytearray(img)
    cipher(raw, lay, key)
    if decrypt_dump(raw) != img:
        raise SystemExit('encrypt -> decrypt does not give the image back')
    for e in lay.files():               # every file reads back as given
        want = {'app.bin': app, **dict(after), **dict(tones)}.get(e.name)
        if want is not None and bytes(img[e.data:e.data + e.len]) != want:
            raise SystemExit(f'{e.name} does not read back')

    Path(a.out + '_dec.bin').write_bytes(img)
    Path(a.out + '_raw.bin').write_bytes(raw)
    print(f'app.bin {len(app)} B at 0x{APP_BASE + 0x100:X}; chain ends at 0x{end:X}')
    for e in lay.chain:
        print(f'  {e.name:14s} 0x{e.hdr:06X} {e.size:7d} B')
        for c in e.children:
            where = f'0x{c.data:06X}' if c.reserved else f'0x{c.data:06X}'
            print(f'    {c.name:14s} {where} {c.len:7d} B')
    print(f'VM 0x{vm:X}-0x{BTIF_ADDR - 1:X} ({(BTIF_ADDR - vm) // 1024} KiB, erased)')
    print(f'{a.out}_raw.bin sha256 {hashlib.sha256(raw).hexdigest()}')
    print(f'KEY=0x{key:04X}')


if __name__ == '__main__':
    main()
