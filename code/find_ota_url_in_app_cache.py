#!/usr/bin/env python3
"""Find OTA / firmware download URLs inside an app's on-disk network cache.

Generic helper distilled from a real experiment. It does NOT contain any vendor
key or algorithm: it only reads local SQLite cache databases that an iOS app
wrote into its own `Documents/` directory.

Typical flow:

    # 1) pull the app's Documents folder off the device (only Documents is
    #    readable for App Store apps on iOS 17+)
    pymobiledevice3 apps pull --documents <bundle-id> /Documents ./app_docs

    # 2) hunt for URLs
    python find_ota_url_in_app_cache.py ./app_docs

    # 3) focus on one database / one key
    python find_ota_url_in_app_cache.py ./app_docs --db manifest.sqlite -v

What it looks for
-----------------
* every *.sqlite / *.db (plus their -wal/-shm siblings, which are copied next to
  the original so SQLite replays recent writes)
* columns that look like a cache blob (`inline_data`, `data`, `value`, `content`)
  and text columns that look like a cache key (`key`, `url`, `path`, `name`)
* inside blobs: printable runs -> http(s) URLs, 32/64 char hex digests,
  and "interesting" tokens (ota / firmware / upgrade / down_url / version ...)

Everything is printed with the source database + key, so you can trace a URL
back to the exact row.
"""
import argparse
import os
import re
import shutil
import sqlite3
import sys
import tempfile

BLOB_HINTS = ("inline_data", "data", "value", "content", "blob", "body", "payload")
KEY_HINTS = ("key", "url", "path", "name", "identifier", "request")
INTERESTING = re.compile(
    rb"(?i)(ota|firmware|fw_?update|upgrade|down_?url|download|"
    rb"\.bin\b|\.fw\b|version|md5|sha256|checksum|verify)"
)
URL_RE = re.compile(rb"https?://[^\s\"'<>()\[\]{}\\,]{10,}")
HEX32 = re.compile(rb"^[0-9a-fA-F]{32}$")
HEX64 = re.compile(rb"^[0-9a-fA-F]{64}$")
PRINTABLE = re.compile(rb"[\x20-\x7e]{8,}")


def find_dbs(root):
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.endswith((".sqlite", ".db", ".sqlite3")):
                out.append(os.path.join(dirpath, name))
    return sorted(out)


def stage_db(path):
    """Copy a database together with its -wal/-shm so recent writes are visible."""
    if not os.path.exists(path + "-wal"):
        return path
    tmp = tempfile.mkdtemp(prefix="cache_")
    dst = os.path.join(tmp, os.path.basename(path))
    for suffix in ("", "-wal", "-shm"):
        src = path + suffix
        if os.path.exists(src):
            shutil.copy2(src, dst + suffix)
    return dst


def tables(con):
    return [r[0] for r in con.execute("select name from sqlite_master where type='table'")]


def columns(con, table):
    return [d[1] for d in con.execute(f'pragma table_info("{table}")')]


def pick_columns(cols):
    blob_cols = [c for c in cols if any(h in c.lower() for h in BLOB_HINTS)]
    key_cols = [c for c in cols if any(h in c.lower() for h in KEY_HINTS)]
    return key_cols or ([cols[0]] if cols else []), blob_cols or cols


#: part codes are usually an all-caps path segment, e.g. .../blueEncrypt/TFT/<sn>/...
PART_SEG_RE = re.compile(r"^[A-Z]{2,6}$")


def part_from_url(url):
    """Extract the module code from a URL path (DIS / TFT / MCU ...), or None."""
    for seg in url.split("?")[0].split("/")[3:]:
        if PART_SEG_RE.match(seg):
            return seg
    return None


def scan_blob(blob, verbose):
    """Yield ('url'|'part'|'md5'|'sha256'|'token', text) for things worth reporting."""
    if not isinstance(blob, (bytes, bytearray)):
        return
    seen = set()
    for m in URL_RE.finditer(blob):
        u = m.group(0).decode("ascii", "replace")
        if u not in seen:
            seen.add(u)
            yield "url", u
            part = part_from_url(u)
            if part:
                yield "part", part
    for m in PRINTABLE.finditer(blob):
        s = m.group(0)
        stripped = s.strip()
        if HEX32.match(stripped):
            yield "md5", stripped.decode()
        elif HEX64.match(stripped):
            yield "sha256", stripped.decode()
        elif INTERESTING.search(s):
            yield "token", s.decode("utf-8", "replace")[:160]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", help="Directory containing the pulled Documents/ folder (or a single .sqlite)")
    ap.add_argument("--db", help="Only inspect databases whose path contains this substring")
    ap.add_argument("--key", help="Only inspect rows whose key column contains this substring (case-insensitive)")
    ap.add_argument("-v", "--verbose", action="store_true", help="Also print candidate tokens/hex digests")
    args = ap.parse_args()

    dbs = [args.root] if args.root.endswith((".sqlite", ".db", ".sqlite3")) else find_dbs(args.root)
    if args.db:
        dbs = [d for d in dbs if args.db in d]
    if not dbs:
        print(f"no sqlite database under {args.root}", file=sys.stderr)
        return 1

    print(f"scanning {len(dbs)} database(s)\n")
    urls_total = 0
    for db in dbs:
        try:
            con = sqlite3.connect(stage_db(db))
        except sqlite3.Error as e:
            print(f"!! {db}: {e}")
            continue
        print("=" * 78)
        print(db)
        for table in tables(con):
            try:
                cols = columns(con, table)
                rows = con.execute(f'select count(*) from "{table}"').fetchone()[0]
            except sqlite3.Error as e:
                print(f"  [{table}] {e}")
                continue
            key_cols, blob_cols = pick_columns(cols)
            print(f"  [{table}] {rows} rows  cols={cols}")
            if not rows:
                continue
            sel = ", ".join(f'"{c}"' for c in dict.fromkeys(key_cols + blob_cols))
            try:
                cur = con.execute(f'select {sel} from "{table}"')
            except sqlite3.Error as e:
                print(f"     query failed: {e}")
                continue
            for row in cur:
                key = " | ".join(str(v)[:80] for v in row[:len(key_cols)])
                if args.key and args.key.lower() not in key.lower():
                    continue
                emitted = False
                for value in row[len(key_cols):]:
                    for kind, text in scan_blob(value, args.verbose):
                        if kind == "url":
                            urls_total += 1
                            print(f"     URL   {text}")
                            emitted = True
                        elif kind == "part":
                            print(f"       part  {text}")
                            emitted = True
                        elif args.verbose:
                            print(f"     {kind:<6} {text}")
                            emitted = True
                if emitted and not args.verbose:
                    print(f"       ^ key: {key}")
        con.close()

    print()
    print(f"done. {urls_total} URL(s) found.")
    if urls_total:
        print("tip: a firmware link usually lives on a cloud-storage host, has a signed query "
              "string (e.g. X-Amz-Expires=<seconds>) and points at a *.bin/*.fw file. The "
              "part lines show the module code taken from the link path (DIS / TFT / ...), so you can "
              "modules apart — download it "
              "right away, and compare its md5 with the 'md5' field cached in the same record.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
