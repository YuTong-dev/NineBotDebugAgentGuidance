#!/usr/bin/env python3
"""Unpack a Ninebot dashboard firmware container (D2X5 + zipfs), with optional TEA layer.

Usage:
  python unpack_d2x5.py <firmware_file> [out_dir]

Handles both shapes:
  - raw TEA container (size % 8 == 0)  -> decrypt first (NEVERIGHT TEA from nbtea.py)
  - plain D2X5 container               -> parse directly

It prints the header fields (incl. version like 02 05 0f = v2.5.15), extracts every
zipfs entry, and verifies each *.bin against the matching *.md5 entry when present.
"""
import hashlib
import io
import os
import struct
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import nbtea
except Exception:
    nbtea = None


def looks_tea(b):
    if len(b) % 8 or b[:4] == b'D2X5':
        return False
    return nbtea is not None


def parse_d2x5(d, outdir):
    print('magic        :', d[:4].decode('latin1'))
    print('marker       :', d[4:12].hex())
    f0c, f10, f14 = struct.unpack_from('<I', d, 0x0c)[0], struct.unpack_from('<I', d, 0x10)[0], d[0x14:0x18]
    print(f'field@0x0c   : {f0c}   field@0x10: {f10:#x}')
    print(f'version      : {f14.hex()}  ({".".join(str(x) for x in f14[1:])} if 0x02 0x05 0x0f style)')
    i = d.find(b'PK\x03\x04')
    if i < 0:
        print('no zip payload found')
        return 1
    print(f'zip payload  : offset {i} (0x{i:x}), header area {i} bytes')
    os.makedirs(outdir, exist_ok=True)
    zf = zipfile.ZipFile(io.BytesIO(d[i:]))
    md5s = {}
    for zi in zf.infolist():
        data = zf.read(zi.filename)
        path = os.path.join(outdir, zi.filename)
        os.makedirs(os.path.dirname(path) or outdir, exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        digest = hashlib.md5(data).digest()
        print(f'  {zi.filename:26} comp={zi.compress_size:>8} uncomp={zi.file_size:>9} '
              f'md5={digest.hex()}')
        if zi.filename.endswith('.md5'):
            md5s[zi.filename[:-4]] = data
    ok = True
    for name, want in md5s.items():
        path = os.path.join(outdir, name)
        if not os.path.exists(path):
            print(f'  !! {name} missing for {name}.md5')
            ok = False
            continue
        got = hashlib.md5(open(path, 'rb').read()).digest()
        status = 'OK' if got == want else 'MISMATCH'
        if got != want:
            ok = False
        print(f'  verify {name:24} {status} (want {want.hex()} got {got.hex()})')
    print('all md5 verified' if ok else 'MD5 VERIFICATION FAILED')
    return 0 if ok else 2


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    src = sys.argv[1]
    outdir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)),'out','unpacked')
    raw = open(src, 'rb').read()
    print(f'file         : {src}')
    print(f'size         : {len(raw)}')
    print(f'sha256       : {hashlib.sha256(raw).hexdigest()}')
    data = raw
    if looks_tea(raw):
        print('tea          : container detected, decrypting...')
        try:
            data = nbtea.decrypt(raw)
            print(f'tea plain    : {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}')
        except Exception as e:
            print('tea decrypt failed:', e)
            return 1
    if data[:4] != b'D2X5':
        print('not a D2X5 container; head =', data[:16].hex())
        if data[:3] == b'RAW':
            print('looks like a RAW (DIS/TFT) container of the NinebotDebug family:', data[:12])
        return 1
    return parse_d2x5(data, outdir)


if __name__ == '__main__':
    sys.exit(main())