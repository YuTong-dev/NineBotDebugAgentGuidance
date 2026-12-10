#!/usr/bin/env python3
"""Wait for an iPhone over usbmux, then stream its syslog and fish out firmware URLs.

Two streams run at once (belt and braces):
  * syslog live      -> os_trace_relay  (same source as Console.app, includes DEBUG/INFO)
  * syslog live-old  -> syslog_relay    (legacy relay, plain text)

Writes (all under ./out):
  syslog.log      - raw os_trace stream
  syslog_old.log  - raw legacy syslog stream
  hits.txt        - lines mentioning download/firmware/ota/bin/nvp (word-boundary matched)
  urls.txt        - every distinct http(s) URL seen (deduplicated, first-seen order)

Usage:
  python capture_ios.py              # wait for device, then capture until Ctrl+C
  python capture_ios.py --no-old     # only the os_trace stream
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
os.makedirs(OUT, exist_ok=True)

LOG_NEW = os.path.join(OUT, 'syslog.log')
LOG_OLD = os.path.join(OUT, 'syslog_old.log')
HITS = os.path.join(OUT, 'hits.txt')
URLS = os.path.join(OUT, 'urls.txt')

PY = sys.executable
ARGS = sys.argv[1:]
USE_OLD = '--no-old' not in ARGS

# 18+ chars so short generic URLs do not flood the file
URL_RE = re.compile(rb'https?://[^\s"\'<>()\[\]{}\\]{18,}')
# word boundaries: plain "ota" also matches "total"/"rotation"/"quota" otherwise
FW_RE = re.compile(
    rb'(?i)(downloadBinContent|downloadWifiProtected|firmware|\.bin\b|nvp|down_url|'
    rb'bin_content|\bota\b|ota_|_ota|upgrade|get-new-firmware)'
)

CHILD_ENV = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8', NO_COLOR='1')


def say(msg):
    print('[capture]', msg, flush=True)


def usbmux_udids(timeout=25):
    """Return (udids, error_text). Only USB devices; never contacts lockdownd."""
    try:
        r = subprocess.run(
            [PY, '-u', '-m', 'pymobiledevice3', 'usbmux', 'list', '--usb', '--simple'],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
            env=CHILD_ENV,
        )
    except subprocess.TimeoutExpired:
        return [], 'usbmux list timed out'
    except Exception as e:  # pmd3 not installed, etc.
        return [], f'{type(e).__name__}: {e}'
    if r.returncode != 0:
        return [], (r.stderr or r.stdout or '').strip()[:400]
    try:
        data = json.loads(r.stdout or '[]')
    except ValueError:
        return [], f'bad JSON from usbmux list: {r.stdout[:200]!r}'
    if not isinstance(data, list):
        return [], f'unexpected usbmux list payload: {data!r}'
    return [u for u in data if isinstance(u, str)], ''


def wait_for_device(deadline):
    last_err = ''
    while time.time() < deadline:
        udids, err = usbmux_udids()
        if udids:
            return udids, ''
        if err:
            last_err = err
        time.sleep(2)
    return [], last_err


class Stream:
    """One pymobiledevice3 syslog child process plus a byte-offset tail of its log file."""

    def __init__(self, name, argv, log_path):
        self.name = name
        self.argv = argv
        self.log_path = log_path
        self.proc = None
        self.fh = None
        self.pos = 0
        self.pending = b''
        self.lines = 0
        self.partial = ''

    def start(self):
        self.fh = open(self.log_path, 'ab')
        self.proc = subprocess.Popen(
            [PY, '-u', '-m', 'pymobiledevice3', *self.argv],
            stdout=self.fh, stderr=subprocess.STDOUT, env=CHILD_ENV,
        )
        self.pos = 0
        self.pending = b''

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def poll(self):
        """Read new bytes; return list of complete lines (bytes)."""
        try:
            with open(self.log_path, 'rb') as f:
                f.seek(self.pos)
                chunk = f.read()
                self.pos = f.tell()
        except OSError:
            return []
        if not chunk:
            return []
        data = self.pending + chunk
        parts = data.split(b'\n')
        self.pending = parts.pop()  # incomplete trailing line stays buffered
        self.lines += len(parts)
        return parts

    def tail(self, n=12):
        try:
            with open(self.log_path, 'rb') as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 4096))
                return b''.join(f.read().splitlines()[-n:]).decode('utf-8', 'replace')
        except OSError:
            return ''

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.fh is not None:
            try:
                self.fh.close()
            except OSError:
                pass


def main():
    # fresh files for this run; hits/urls are appended so reruns do not lose earlier findings
    for p in (LOG_NEW, LOG_OLD):
        open(p, 'wb').close()
    hits = open(HITS, 'a', encoding='utf-8')
    urls = open(URLS, 'a', encoding='utf-8')

    say('waiting for iPhone (USB, unlocked, 信任) ...')
    udids, err = wait_for_device(time.time() + 1800)
    if not udids:
        say(f'no USB device after 30 min ({err or "no usbmux devices"}) -> exit')
        return 1
    say(f'device found: {", ".join(udids)}')

    streams = [Stream('os_trace', ['syslog', 'live'], LOG_NEW)]
    if USE_OLD:
        streams.append(Stream('syslog_relay', ['syslog', 'live-old'], LOG_OLD))

    seen_urls = set()
    try:
        with open(URLS, 'r', encoding='utf-8', errors='replace') as f:
            seen_urls = {ln.strip() for ln in f if ln.strip()}

        for s in streams:
            s.start()
            say(f'{s.name}: started pid {s.proc.pid} -> {os.path.relpath(s.log_path, HERE)}')

        # liveness check: a locked device / bad CLI / a re-pair hiccup makes the child die within a second or two
        for attempt in range(1, 6):
            time.sleep(3)
            for s in streams:
                if not s.alive():
                    say(f'{s.name}: child exited (rc={s.proc.returncode}), attempt {attempt}/5')
                    for line in s.tail(6).splitlines():
                        say(f'  {line}')
            dead = [s for s in streams if not s.alive()]
            if not dead:
                break
            if attempt == 5:
                say('no syslog stream could be started. Unlock the iPhone (keep the screen on), '
                    'tap 信任 if asked, then rerun.')
                return 1
            say(f'retrying {len(dead)} stream(s) in 3s ...')
            time.sleep(3)
            for s in dead:
                s.stop()
                s.start()
                say(f'{s.name}: restarted pid {s.proc.pid}')

        say('capturing. Trigger the upgrade on the iPhone now. Ctrl+C to stop.')
        last_beat = time.time()
        while True:
            time.sleep(0.25)
            for s in streams:
                for raw in s.poll():
                    if FW_RE.search(raw):
                        hits.write(raw.decode('utf-8', 'replace') + '\n')
                        hits.flush()
                    for m in URL_RE.finditer(raw):
                        u = m.group(0).decode('ascii', 'replace')
                        if u in seen_urls:
                            continue
                        seen_urls.add(u)
                        urls.write(u + '\n')
                        urls.flush()
                        print('[URL]', u, flush=True)

            # restart a stream that died (device locked / cable bumped) instead of giving up
            for s in streams:
                if s.alive():
                    continue
                say(f'{s.name}: ended (rc={s.proc.returncode}); last lines:')
                for line in s.tail(4).splitlines():
                    say(f'  {line}')
                s.stop()
                s.start()
                say(f'{s.name}: restarted pid {s.proc.pid}')

            now = time.time()
            if now - last_beat >= 30:
                last_beat = now
                say('heartbeat: ' + ', '.join(f'{s.name}={s.lines} lines' for s in streams)
                    + f', urls={len(seen_urls)}')
    except KeyboardInterrupt:
        say('interrupted')
    finally:
        for s in streams:
            s.stop()
        hits.close()
        urls.close()
        say(f'done. logs: {LOG_NEW}' + (f', {LOG_OLD}' if USE_OLD else ''))
        say(f'hits: {HITS}   urls: {URLS}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
