#!/usr/bin/env python3
"""Reassemble TCP streams from a pcapng and dump a D2X5 firmware blob found in them.

Usage:
  python extract_fw_from_pcap.py out/ota_transfer.pcapng [out_dir]

Handles the link types pymobiledevice3's pcapd emits (synthetic Ethernet with a
BEEF..BEEF MAC pair, raw IPv4/IPv6). Reassembles per 4-tuple, drops duplicate
segments, and writes every stream that contains the D2X5 magic (plus a few
hundred bytes of context) so a whole plaintext OTA transfer can be recovered.
"""
import os
import struct
import sys

D2X5 = b'D2X5'


def iter_pcapng(path):
    """Yield (interface_id, linktype, packet_bytes)."""
    with open(path, 'rb') as f:
        data = f.read()
    if data[:4] == b'\xd4\xc3\xb2\xa1' or data[:4] == b'\xa1\xb2\xc3\xd4':
        raise SystemExit('classic pcap not supported, convert to pcapng first')
    pos = 0
    ifaces = {}
    while pos + 8 <= len(data):
        btype, blen = struct.unpack_from('<II', data, pos)
        if blen < 12 or pos + blen > len(data):
            break
        body = data[pos + 8: pos + blen - 4]
        if btype == 0x0A0D0D0A:  # SHB
            ifaces = {}
        elif btype == 0x00000001:  # IDB
            linktype, _reserved, snaplen = struct.unpack_from('<HHI', body, 0)
            ifaces[len(ifaces)] = linktype
        elif btype == 0x00000006:  # EPB
            if_id, _tsh, _tsl, caplen, _origlen = struct.unpack_from('<IIIII', body, 0)
            pkt = body[20:20 + caplen]
            yield if_id, ifaces.get(if_id, 1), pkt
        elif btype == 0x00000003:  # SPB
            origlen = struct.unpack_from('<I', body, 0)[0]
            yield 0, ifaces.get(0, 1), body[4:4 + origlen]
        pos += blen
        if btype == 0x0A0D0D0A and blen == 0:
            break


def parse_packet(linktype, pkt):
    """Return (src, dst, sport, dport, seq, payload) or None."""
    off = 0
    if linktype == 1:  # Ethernet
        if len(pkt) < 14:
            return None
        ethertype = struct.unpack_from('>H', pkt, 12)[0]
        off = 14
        if ethertype == 0x8100:
            ethertype = struct.unpack_from('>H', pkt, 16)[0]
            off = 18
    elif linktype in (101, 12, 228):  # RAW
        ethertype = 0x0800 if (pkt[0] >> 4) == 4 else 0x86DD
    else:
        ethertype = 0x0800 if pkt and (pkt[0] >> 4) == 4 else 0x86DD

    if ethertype == 0x0800:
        if len(pkt) < off + 20:
            return None
        ihl = (pkt[off] & 0x0F) * 4
        proto = pkt[off + 9]
        src = pkt[off + 12: off + 16]
        dst = pkt[off + 16: off + 20]
        off += ihl
    elif ethertype == 0x86DD:
        if len(pkt) < off + 40:
            return None
        proto = pkt[off + 6]
        src = pkt[off + 8: off + 24]
        dst = pkt[off + 24: off + 40]
        off += 40
    else:
        return None

    if proto != 6 or len(pkt) < off + 20:
        return None
    sport, dport, seq = struct.unpack_from('>HHI', pkt, off)
    doff = (pkt[off + 12] >> 4) * 4
    payload = pkt[off + doff:]
    return src, dst, sport, dport, seq, payload


def reassemble(segments):
    """segments: list of (seq, payload). Returns contiguous bytes (best effort)."""
    if not segments:
        return b''
    segments.sort(key=lambda s: s[0])
    base = segments[0][0]
    out = bytearray()
    nxt = base
    for seq, payload in segments:
        if seq + len(payload) <= nxt:
            continue  # fully retransmitted
        if seq > nxt:
            gap = seq - nxt
            if gap < 1 << 20:
                out += b'\x00' * gap
                nxt = seq
            else:
                continue
        skip = max(0, nxt - seq)
        out += payload[skip:]
        nxt = seq + len(payload)
    return bytes(out)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    path = sys.argv[1]
    outdir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(path), 'pcap_streams')
    os.makedirs(outdir, exist_ok=True)

    streams = {}
    pkts = 0
    for _ifid, linktype, pkt in iter_pcapng(path):
        pkts += 1
        parsed = parse_packet(linktype, pkt)
        if not parsed:
            continue
        src, dst, sport, dport, seq, payload = parsed
        if not payload:
            continue
        key = (src, sport, dst, dport)
        streams.setdefault(key, []).append((seq, payload))

    print(f'{pkts} packets, {len(streams)} TCP streams')
    found = 0
    for key, segs in streams.items():
        blob = reassemble(segs)
        idx = blob.find(D2X5)
        if idx < 0:
            continue
        found += 1
        src = '.'.join(str(b) for b in key[0]) if len(key[0]) == 4 else key[0].hex()
        dst = '.'.join(str(b) for b in key[2]) if len(key[2]) == 4 else key[2].hex()
        name = f'stream_{src}_{key[1]}_{dst}_{key[3]}_off{idx}.bin'
        out = os.path.join(outdir, name)
        with open(out, 'wb') as f:
            f.write(blob[idx:])
        print(f'  D2X5 at {idx} in {src}:{key[1]} -> {dst}:{key[3]}  '
              f'stream={len(blob)} bytes  wrote {out} ({len(blob) - idx} bytes)')
        head = blob[idx:idx + 32]
        print(f'    head: {head.hex()}')
    if not found:
        print('no D2X5 magic in any stream (transfer may be TLS, compressed, or BLE)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
