#!/usr/bin/env python3
"""Check a KALLSUP flash image (JieLi BR28 / AC701N, "new" firmware format) before it is written.

  fwimage.py info    IMAGE        chip key and layout of a raw (encrypted) or decrypted image
  fwimage.py prepare IMAGE OUT    check IMAGE and write the raw image that goes into the flash;
                                  the last line printed is KEY=0x.... (the image's chip key)

A raw image is what the flash holds (a dump, or build/out/kallsup_yobikomi_raw.bin).
A decrypted image is the same layout with the ciphers taken off (kallsup_yobikomi_dec.bin);
prepare encrypts it with the chip key stored in the image itself.

Every cipher here is a position-only XOR stream (kagaimiq/jielie, datafmt/newfw):
  0x000-0x01F  flash header: ENC key 0xFFFF, except VID/PID
  top list     32-byte entries, each ENC key 0xFFFF
  uboot.boot   bank headers and bodies, ENC key 0xFFFF
  app area     from app_dir_head to the end of the last chained entry: SFC cipher, chip key
  VM, BTIF, key_mac (reserved areas) are plain.

SPDX-License-Identifier: MIT
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools' / 'third_party'))
from jltech.crc import jl_crc16                         # noqa: E402
from jltech.cipher import jl_enc_cipher, jl_sfc_cipher  # noqa: E402
from jltech.chipkeybin import chipkeybin_decode         # noqa: E402

HDRKEY = 0xFFFF
FLASH_SIZE = 0x100000


def align_to(v, a):
    return (v + a - 1) // a * a


class Entry:
    """One 32-byte file-system entry, read from a decrypted buffer."""

    def __init__(self, buf, off, database, interleaved):
        hcrc, hdr = struct.unpack_from('<H30s', buf, off)
        if jl_crc16(hdr) != hcrc:
            raise ValueError(f'entry header CRC mismatch at 0x{off:X}')
        (self.data_crc, self.offset, self.size, self.flags,
         self.resvd, self.index, rawname) = struct.unpack('<HIIBBH16s', hdr)
        self.name = rawname.split(b'\0')[0].decode('ascii', 'replace')
        self.hdr_off = off
        if self.flags & 0x10:            # reserved area: absolute flash address
            self.data_offset, self.data_size = self.offset, self.size
        elif interleaved:                # data right after the header
            self.data_offset, self.data_size = off + 32, self.size - 32
        else:
            self.data_offset, self.data_size = database + self.offset, self.size
        self.children = []

    @property
    def reserved(self):
        return bool(self.flags & 0x10)

    @property
    def is_dir(self):
        return self.flags == 0x83

    def __str__(self):
        if self.data_size >= FLASH_SIZE:     # app_dir_head: the start of the app chain
            return f'{self.name:16s} chain    0x{self.data_offset:06X}-'
        kind = 'reserved' if self.reserved else ('dir' if self.is_dir else 'file')
        return (f'{self.name:16s} {kind:8s} 0x{self.data_offset:06X}-0x{self.data_offset + self.data_size - 1:06X}'
                f' ({self.data_size} B)')


def list_entries(buf, base, first, interleaved):
    """Walk a list. Sequential lists: entries at base+first, +32, ...
    Interleaved (the app chain): each entry's size covers its header and data."""
    out, off = [], first
    while True:
        e = Entry(buf, base + off, base, interleaved)
        out.append(e)
        off += e.size if interleaved else 32
        if e.index != 0:
            return out, base + off


def bank_ranges(dec, base):
    """Banks of uboot.boot in a decrypted buffer: [(header offset, body offset, body length)]"""
    out, count, i = [], 1, 0
    while i < count:
        h = base + i * 16
        hdr, hcrc = struct.unpack_from('<14sH', dec, h)
        if jl_crc16(hdr) != hcrc:
            raise ValueError(f'uboot.boot bank {i} header CRC mismatch')
        bankid, banksize, _load, bankoff, _crc = struct.unpack('<HHIIH', hdr)
        if i == 0:
            count = bankid
        out.append((h, base + bankoff, banksize))
        i += 1
    return out


class Layout:
    """Structure of a decrypted image."""

    def __init__(self, dec):
        self.top, _ = list_entries(dec, 0, 32, False)
        self.uboot = self.top[0]
        app = [e for e in self.top if e.flags == 0x81 and e.name == 'app_dir_head']
        if not app:
            raise ValueError('no app_dir_head')
        self.appbase = app[0].data_offset
        ini = [e for e in self.top if e.name == 'isd_config.ini']
        self.chipkey = None
        if ini:
            ck, ckcrc = struct.unpack_from('<32sH', dec, ini[0].data_offset)
            if jl_crc16(ck) == ckcrc:
                self.chipkey = chipkeybin_decode(ck)
        self.chain, self.chain_end = list_entries(dec, self.appbase, 0, True)
        # the boot loader deciphers ahead to the next 32-byte boundary after each header
        self.sfc_end = max(self.chain_end, align_to(self.chain[-1].hdr_off + 32, 32))
        for e in self.chain:
            if e.is_dir:
                e.children, _ = list_entries(dec, e.hdr_off, 32, False)
        self.banks = bank_ranges(dec, self.uboot.data_offset)

    def files(self):
        for e in self.top:
            yield e
        for e in self.chain:
            yield e
            yield from e.children


def decrypt(raw):
    """Raw flash image -> (decrypted image, layout)."""
    dec = bytearray(raw)
    off = 32
    while True:                          # top list, one 32-byte entry at a time
        jl_enc_cipher(dec, off, 32, HDRKEY)
        e = Entry(dec, off, 0, False)
        off += 32
        if e.index != 0:
            break
    first = Entry(dec, 32, 0, False)
    base, count, i = first.data_offset, 1, 0
    while i < count:                     # uboot.boot banks, header first, then body
        h = base + i * 16
        jl_enc_cipher(dec, h, 16, HDRKEY)
        bankid, banksize, _l, bankoff, _c = struct.unpack('<HHIIH', bytes(dec[h:h + 14]))
        if i == 0:
            count = bankid
        jl_enc_cipher(dec, base + bankoff, banksize, HDRKEY)
        i += 1
    tops, _ = list_entries(dec, 0, 32, False)
    appbase = [e for e in tops if e.flags == 0x81][0].data_offset
    ini = [e for e in tops if e.name == 'isd_config.ini'][0]
    ck, ckcrc = struct.unpack_from('<32sH', dec, ini.data_offset)
    if jl_crc16(ck) != ckcrc:
        raise ValueError('no chip key in isd_config.ini')
    key = chipkeybin_decode(ck)
    # the app area cipher depends on the position only: decipher a scratch copy to find its end
    scratch = bytearray(dec)
    jl_sfc_cipher(scratch, appbase, len(scratch) - appbase, appbase, key)
    chain, chain_end = list_entries(scratch, appbase, 0, True)
    sfc_end = max(chain_end, align_to(chain[-1].hdr_off + 32, 32))
    jl_sfc_cipher(dec, appbase, sfc_end - appbase, appbase, key)
    return dec, Layout(dec)


def encrypt(dec):
    lay = Layout(dec)
    if lay.chipkey is None:
        raise ValueError('no chip key in isd_config.ini')
    raw = bytearray(dec)
    for e in lay.top:
        jl_enc_cipher(raw, e.hdr_off, 32, HDRKEY)
    for h, body, n in lay.banks:
        jl_enc_cipher(raw, h, 16, HDRKEY)
        jl_enc_cipher(raw, body, n, HDRKEY)
    jl_sfc_cipher(raw, lay.appbase, lay.sfc_end - lay.appbase, lay.appbase, lay.chipkey)
    return raw


def check_crcs(dec):
    """[(name, stored CRC, computed CRC)] for every entry that carries a data CRC."""
    rows = []
    for e in Layout(dec).files():
        if e.reserved or e.data_crc == 0xFFFF:
            continue
        rows.append((e.name, e.data_crc, jl_crc16(bytes(dec[e.data_offset:e.data_offset + e.data_size]))))
    return rows


def is_raw(img):
    """A decrypted image has a readable top list at 0x20."""
    try:
        Entry(img, 32, 0, False)
        return False
    except ValueError:
        return True


def load(path):
    if not Path(path).is_file():
        raise SystemExit(f'no such file: {path}')
    img = bytearray(Path(path).read_bytes())
    if len(img) != FLASH_SIZE:
        raise SystemExit(f'{path} is {len(img)} bytes; the KALLSUP flash is {FLASH_SIZE}')
    return img


def cmd_info(path):
    img = load(path)
    if is_raw(img):
        print('raw (encrypted) image')
        img, lay = decrypt(img)
    else:
        print('decrypted image')
        lay = Layout(img)
    print(f'chip key: 0x{lay.chipkey:04X}' if lay.chipkey is not None else 'chip key: ?')
    for e in lay.top:
        print('  ', e)
    for e in lay.chain:
        print('  ', e)
        for c in e.children:
            print('     ', c)


def cmd_prepare(path, out):
    img = load(path)
    if is_raw(img):
        raw = img
        dec, lay = decrypt(raw)
        print('input: raw (encrypted) image')
    else:
        dec = img
        lay = Layout(dec)
        raw = encrypt(dec)
        print('input: decrypted image, encrypted here')
        if decrypt(raw)[0] != dec:
            raise SystemExit('encrypt -> decrypt did not give the input back; not writing this')
    rows = check_crcs(dec)
    bad = [r for r in rows if r[1] != r[2]]
    if bad:
        raise SystemExit('CRC mismatch: ' + ', '.join(f'{n} {s:04X}!={c:04X}' for n, s, c in bad))
    if raw[0x10:0x16] != b'JL701N':
        raise SystemExit('no JL701N product ID in the flash header: not a KALLSUP (AC701N) image')
    Path(out).write_bytes(raw)
    print(f'image ok: header, file list and {len(rows)} data CRCs check out')
    print(f'KEY=0x{lay.chipkey:04X}')


def main(argv):
    if len(argv) == 2 and argv[0] == 'info':
        cmd_info(argv[1])
    elif len(argv) == 3 and argv[0] == 'prepare':
        cmd_prepare(argv[1], argv[2])
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
