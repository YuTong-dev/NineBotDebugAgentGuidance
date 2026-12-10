#!/usr/bin/env python3
# ---------------------------------------------------------------------------
# Portions of this file are a Python port of NinebotTea.java from the
# NinebotDebug project, used under the MIT License:
#
#     Copyright (c) 2026 ReaWork
#     https://github.com/EVWD1337/NinebotDebug
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
# THE SOFTWARE.
#
# NOTE: this file is MIT-licensed. It must NOT be relicensed under the
# CC BY-NC-ND terms used by the public notes repository.
# ---------------------------------------------------------------------------
"""NinebotTea port (from NinebotDebug/app/src/main/java/.../NinebotTea.java).

Usage:
  python nbtea.py id   <file> [more files...]   # identify container
  python nbtea.py dec  <in.bin> <out.bin>       # decrypt TEA container
  python nbtea.py enc  <in.bin> <out.bin>       # wrap plain image into TEA container
"""
import sys, struct, hashlib, os

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass


def _safe(b):
    return ''.join(chr(c) if 32 <= c < 127 else '.' for c in b)

KEY = bytes([0xFE, 0x80, 0x1C, 0xB2, 0xD1, 0xEF, 0x41, 0xA6,
             0xA4, 0x17, 0x31, 0xF5, 0xA0, 0x68, 0x24, 0xF0])
DELTA, ROUNDS, M = 0x9E3779B9, 32, 0xFFFFFFFF


def initial_key():
    return list(struct.unpack('<4I', KEY))


def _update_key(k):
    out = []
    for i, v in enumerate(k):
        u = 0
        for b in range(4):
            src = (v >> (b * 8)) & 0xFF
            u |= ((src + i * 4 + b) & 0xFF) << (b * 8)
        out.append(u)
    return out


def checksum(data, length):
    s = 0
    for o in range(0, length, 4):
        s = (s + struct.unpack_from('<I', data, o)[0]) & M
    folded = ((s >> 16) & 0xFFFF) | ((s & 0xFFFF) << 16)
    return (~folded) & M


def _blocks(buf, key_state, prev, forward):
    """Iterate 8-byte blocks; yields (offset, y, z) with key rotation every 1024 bytes."""
    k = initial_key()
    processed = 0
    for off in range(0, len(buf), 8):
        if processed == 1024:
            k = _update_key(k)
            processed = 0
        y, z = struct.unpack_from('<2I', buf, off)
        processed += 8
        yield off, y, z, k


def decrypt(buf):
    if not buf or len(buf) % 8:
        raise ValueError('size must be a non-zero multiple of 8')
    out = bytearray(len(buf))
    prev = b'\x00' * 8
    for off, y, z, k in _blocks(buf, None, None, False):
        s = (DELTA * ROUNDS) & M
        for _ in range(ROUNDS):
            z = (z - (((y << 4) + k[2]) ^ (y + s) ^ ((y >> 5) + k[3]))) & M
            y = (y - (((z << 4) + k[0]) ^ (z + s) ^ ((z >> 5) + k[1]))) & M
            s = (s - DELTA) & M
        py, pz = struct.unpack_from('<2I', prev, 0)
        struct.pack_into('<2I', out, off, y ^ py, z ^ pz)
        prev = buf[off:off + 8]
    expected = struct.unpack_from('<I', out, len(out) - 4)[0]
    if expected != checksum(out, len(out) - 4):
        raise ValueError('TEA checksum mismatch')
    return bytes(out[:-4])


def encrypt(data):
    aligned = (len(data) + 3) & ~3
    if aligned & 7 == 0:
        aligned += 4
    padded = bytearray(data) + b'\x00' * (aligned - len(data))
    padded += struct.pack('<I', checksum(padded, len(padded)))
    out = bytearray(len(padded))
    prev = b'\x00' * 8
    k = initial_key()
    processed = 0
    for off in range(0, len(padded), 8):
        if processed == 1024:
            k = _update_key(k)
            processed = 0
        py, pz = struct.unpack_from('<2I', prev, 0)
        y, z = struct.unpack_from('<2I', padded, off)
        y ^= py
        z ^= pz
        s = 0
        for _ in range(ROUNDS):
            s = (s + DELTA) & M
            y = (y + (((z << 4) + k[0]) ^ (z + s) ^ ((z >> 5) + k[1]))) & M
            z = (z + (((y << 4) + k[2]) ^ (y + s) ^ ((y >> 5) + k[3]))) & M
        struct.pack_into('<2I', out, off, y, z)
        prev = bytes(out[off:off + 8])
        processed += 8
    return bytes(out)


def identify(path):
    b = open(path, 'rb').read()
    head = b[:16]
    print(f'{os.path.basename(path)}  size={len(b)}  sha256={hashlib.sha256(b).hexdigest()}')
    print(f'  head: {head.hex()}  ascii: {_safe(head)}')
    if head[:2] == b'PK':
        print('  -> ZIP archive')
        return
    if head[:3] == b'RAW':
        print('  -> plain RAW container (not TEA-wrapped)')
        return
    try:
        d = decrypt(b)
    except Exception as e:
        print(f'  -> not a Ninebot TEA container ({e})')
        return
    name = d[:12].rstrip(b'\x00').decode('latin1')
    print(f'  -> TEA container OK: name={name} plain_size={len(d)} '
          f'plain_sha256={hashlib.sha256(d).hexdigest()}')


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    if cmd == 'id':
        for p in sys.argv[2:]:
            identify(p)
    elif cmd == 'dec':
        open(sys.argv[3], 'wb').write(decrypt(open(sys.argv[2], 'rb').read()))
        print('decrypted ->', sys.argv[3])
    elif cmd == 'enc':
        open(sys.argv[3], 'wb').write(encrypt(open(sys.argv[2], 'rb').read()))
        print('encrypted ->', sys.argv[3])
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
