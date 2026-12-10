#!/usr/bin/env python3
"""Walk the Ninebot app's sandbox over house_arrest/AFC and list the big files.

Usage:
  python find_app_fw.py            # list files > 256 KB
  python find_app_fw.py 1000000    # only >= 1 MB
  python find_app_fw.py --pull out/app_pull 1          # download every >=1 MB file
"""
import asyncio
import os
import sys

from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.house_arrest import HouseArrestService

BUNDLE_IDS = ["cn.ninebot.segway", "com.ninebot.segway"]
MIN_SIZE_DEFAULT = 256 * 1024


async def walk(service, root="/", skip=("/Library/Caches/com.apple", "/tmp")):
    out = []
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            names = await service.listdir(cur)
        except Exception:
            continue
        for name in names:
            if name in (".", ".."):
                continue
            path = os.path.join(cur, name)
            if any(path.startswith(s) for s in skip):
                continue
            try:
                st = await service.stat(path)
            except Exception:
                continue
            if st.get("st_ifmt") == "S_IFDIR":
                stack.append(path)
            else:
                out.append((int(st.get("st_size", 0)), path))
    return out


async def main():
    args = [a for a in sys.argv[1:]]
    pull_dir = None
    min_size = MIN_SIZE_DEFAULT
    if "--pull" in args:
        i = args.index("--pull")
        pull_dir = args[i + 1]
        del args[i:i + 2]
    if args:
        min_size = int(args[0])

    lockdown = await create_using_usbmux()
    try:
        for bid in BUNDLE_IDS:
            try:
                svc = await HouseArrestService.create(lockdown, bid)
            except Exception as e:
                print(f'[skip] {bid}: {e}')
                continue
            print(f'=== {bid} ===')
            async with svc:
                files = await walk(svc)
                files.sort(reverse=True)
                big = [f for f in files if f[0] >= min_size]
                print(f'{len(files)} files, {len(big)} >= {min_size} bytes')
                for size, path in big[:60]:
                    print(f'{size:>12}  {path}')
                if pull_dir and big:
                    for size, path in big:
                        dst = os.path.join(pull_dir, bid, path.lstrip('/').replace('/', '_'))
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        try:
                            async for chunk in svc.pull(path):
                                with open(dst, 'ab') as f:
                                    f.write(chunk)
                            print(f'pulled {size:>12} -> {dst}')
                        except Exception as e:
                            print(f'pull failed {path}: {e}')
            return 0
    finally:
        await lockdown.close()
    return 1


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))