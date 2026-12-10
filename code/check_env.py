#!/usr/bin/env python3
"""环境自检：Python / pymobiledevice3 / Apple Mobile Device 服务 / 是否能看到 iPhone。"""
import json
import os
import subprocess
import sys

OK, BAD = 'OK  ', 'FAIL'


def line(status, label, detail=''):
    print(f'{status}  {label:<22} {detail}')


print(f'python  : {sys.version.split()[0]}  {sys.executable}')

try:
    import pymobiledevice3  # noqa: F401
    from importlib.metadata import version
    try:
        line(OK, 'pymobiledevice3', version('pymobiledevice3'))
    except Exception:
        line(OK, 'pymobiledevice3', '(version unknown)')
except Exception as e:
    line(BAD, 'pymobiledevice3', f'MISSING ({e})')
    print('         请先运行:  pip install -r requirements.txt')
    sys.exit(1)

def usbmuxd_port_open(timeout=3.0):
    """usbmuxd 在 127.0.0.1:27015 上监听；这才是 pymobiledevice3 真正依赖的东西。"""
    import socket
    try:
        with socket.create_connection(('127.0.0.1', 27015), timeout=timeout):
            return True
    except OSError:
        return False


# 服务名在不同 AMDS 版本里不一样："Apple Mobile Device" / "Apple Mobile Device Service"
def apple_service_state():
    for name in ('Apple Mobile Device', 'Apple Mobile Device Service', 'AppleMobileDeviceService'):
        try:
            r = subprocess.run(['sc', 'query', name], capture_output=True, text=True,
                               encoding='utf-8', errors='replace', timeout=20)
        except Exception:
            continue
        if r.returncode == 0 and r.stdout:
            running = 'RUNNING' in r.stdout or '运行' in r.stdout
            return name, ('Running' if running else 'not running')
    return None, 'not installed'

if os.name == 'nt':
    svc_name, svc_state = apple_service_state()
    if svc_name:
        line(OK if svc_state == 'Running' else BAD, 'Apple mobile service', f'{svc_name}: {svc_state}')
    else:
        line(BAD, 'Apple mobile service', 'not installed (装 iTunes / Apple Devices)')

if usbmuxd_port_open():
    line(OK, 'usbmuxd :27015', 'listening')
else:
    line(BAD, 'usbmuxd :27015', 'closed -> pymobiledevice3 连不上设备')
    print('  -> 启动 “Apple Mobile Device” 服务，或重装 iTunes / Apple Devices')
    sys.exit(1)

env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')

# 1) 只列 USB 设备的 UDID：不连 lockdownd，不会因“未信任/锁屏”而失败
try:
    r = subprocess.run([sys.executable, '-u', '-m', 'pymobiledevice3', 'usbmux', 'list',
                        '--usb', '--simple'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace',
                       timeout=40, env=env)
except subprocess.TimeoutExpired:
    line(BAD, 'usbmux list', 'timeout 40s (usbmuxd 没响应？)')
    sys.exit(1)

if r.returncode != 0:
    err = (r.stderr or r.stdout or '').strip().splitlines()
    line(BAD, 'usbmux list', f'rc={r.returncode}')
    for ln in err[-6:]:
        print('         ', ln)
    print('  -> usbmuxd 不可用：确认已安装 iTunes / Apple Devices，'
          '且 “Apple Mobile Device Service” 正在运行')
    sys.exit(1)

try:
    udids = json.loads(r.stdout or '[]')
except ValueError:
    udids = []

if not udids:
    line(BAD, 'devices', '(none)')
    print('  -> 没检测到 iPhone：换数据线（必须数据线，不能只充电）；'
          '手机解锁后点“信任”；确认 Apple Mobile Device Service 正在运行')
    sys.exit(1)

line(OK, 'devices', f'{len(udids)} 台 USB: {", ".join(udids)}')

# 2) 完整信息需要 lockdown 配对，这里顺带把“锁屏/未信任”的错误讲清楚
r = subprocess.run([sys.executable, '-u', '-m', 'pymobiledevice3', 'usbmux', 'list', '--usb'],
                   capture_output=True, text=True, encoding='utf-8', errors='replace',
                   timeout=60, env=env)
if r.returncode != 0:
    err = (r.stderr or r.stdout or '').strip()
    low = err.lower()
    if 'password protected' in low or 'unlock' in low:
        line(BAD, 'pairing', '设备锁屏/有密码保护 -> 请解锁 iPhone 并保持屏幕常亮')
    elif 'pair' in low or 'trust' in low:
        line(BAD, 'pairing', '未配对 -> 解锁手机，弹出“信任这台电脑”时点“信任”')
    else:
        line(BAD, 'pairing', err.splitlines()[-1] if err else 'unknown error')
    sys.exit(1)

print(r.stdout.strip())
line(OK, 'pairing', '可以正常建立 lockdown 会话')
print('\n  -> 设备可见且已配对，可以开始抓日志: python capture_ios.py')