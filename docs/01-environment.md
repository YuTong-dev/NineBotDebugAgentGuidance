# 01 · Windows 环境搭建与已知坑

> 目标：让 `pymobiledevice3` 能通过 USB 和 iPhone 通信（usbmuxd 可用 + lockdown 能配对）。
> 经验值：**这是整个任务里最容易卡住的一段**，坑几乎全在这里。

---

## 1. Python

`pymobiledevice3` 要求 Python ≥ 3.9。

```powershell
winget install --id Python.Python.3.12 -e --scope user
```

**坑：Windows 自带 `python.exe` 是 Microsoft Store 的「应用执行别名」，0 字节。**
症状是 `python --version` 没有任何输出、退出码却是 0。检查：

```powershell
where python
Get-Item "$env:LOCALAPPDATA\Microsoft\WindowsApps\python.exe" | Select Length   # 0 = 占位符
```

真实解释器通常在：

```
%LOCALAPPDATA%\Programs\Python\Python312\python.exe
```

装完**必须新开终端**才有 PATH。脚本里建议显式用绝对路径，或用 `py` 启动器。

```bash
pip install -r requirements.txt      # 见同目录 requirements.txt
```

---

## 2. Apple 移动设备服务（usbmuxd）

`pymobiledevice3` 依赖 `127.0.0.1:27015` 上的 usbmuxd。Windows 上它由
**Apple Mobile Device Support (AMDS)** 提供。

### 检查

```powershell
Get-Service | Where-Object { $_.Name -match 'Apple|Bonjour' }
Get-NetTCPConnection -LocalPort 27015 -ErrorAction SilentlyContinue
```

### 坑 1：装完 iTunes 仍然没有 usbmuxd

实测：**iTunes 安装程序静默安装时只装了主程序，依赖组件被跳过。**
注册表里能看到 iTunes 已安装，但：

- `Apple Mobile Device Support` / `Bonjour` 服务**不存在**
- `C:\Program Files\Common Files\Apple\Mobile Device Support` **不存在**
- 27015 **不监听**

### 解法：从安装包里手工解出 MSI 并安装

iTunes 安装器是一个自解压 EXE，内嵌一个 CAB：

```bash
# 1) 下载官方安装器
curl -L -o iTunes64Setup.exe "https://secure-appldnld.apple.com/itunes12/.../iTunes64Setup.exe"

# 2) 找到内嵌 CAB：搜 'MSCF' 魔数，读 CAB 头里的 cbCabinet 长度
python - <<'EOF'
import struct
b = open('iTunes64Setup.exe','rb').read()
off = b.find(b'MSCF')
cb  = struct.unpack_from('<I', b, off+8)[0]
open('payload.cab','wb').write(b[off:off+cb])
print('cab at', off, 'size', cb)
EOF

# 3) 列出并解出
expand -D payload.cab
expand -F:* payload.cab .\itunes_msi\

# 4) 静默安装（需要管理员）
msiexec /i AppleApplicationSupport.msi     /qn /norestart /l*v log1.txt
msiexec /i AppleMobileDeviceSupport64.msi  /qn /norestart /l*v log2.txt
msiexec /i Bonjour64.msi                   /qn /norestart /l*v log3.txt
```

> **必须用管理员权限**（要装服务和驱动）。`msiexec` 全部返回 `0` 才算成功。

### 坑 2：服务名不是你想的那个

不同 AMDS 版本服务名不一样：

| 版本 | 服务名 |
|---|---|
| 很老的版本（iTunes 12 早期那代随附） | **`Apple Mobile Device`** |
| 新版 | `Apple Mobile Device Service` |

写死服务名会导致自检脚本误报「服务没装」。**用通配符匹配**，并且**额外探测 27015 端口** ——
端口才是 pymobiledevice3 真正依赖的东西。

### 坑 3：老 usbmuxd 拒绝 `SavePairRecord`

很老的那代 AMDS（iTunes 12 早期随附）的 usbmuxd 不认识 `SavePairRecord` 消息，返回：

```
{'MessageType': 'Result', 'Number': 22}
```

而 pymobiledevice3 在**重新配对**时会顺带把配对记录写给 usbmuxd，被拒后**整个进程崩溃**，
表现为：`syslog`/`pcap` 等命令秒退，日志里只有这一行 ERROR。

配对本身是成功的，记录也已经写到磁盘（`~/.pymobiledevice3/<UDID>.plist`），
pmd3 后续读的就是磁盘那份 —— 所以这个拒绝**是无害的**。

**补丁**（改 `pymobiledevice3/lockdown.py` 里 `PlistUsbmuxLockdownClient.save_pair_record`）：

```python
await super().save_pair_record()
assert self.pair_record is not None and self.identifier is not None
record_data = plistlib.dumps(self.pair_record)
async with await usbmux.create_mux() as client:
    if isinstance(client, PlistMuxConnection) and self.service.mux_device is not None:
        try:
            await client.save_pair_record(self.identifier, self.service.mux_device.devid, record_data)
        except MuxException as e:
            # 老 usbmuxd 拒绝 SavePairRecord（Number 22）；磁盘记录已写好，无害
            self.logger.warning("usbmuxd rejected SavePairRecord (%s); keeping the on-disk pair record", e)
```

> ⚠️ **升级/重装 pymobiledevice3 会丢这个补丁**，需要重新打。
> 建议把补丁存成 `.patch` 文件跟项目一起放。

---

## 3. 设备状态要求

| 状态 | 现象 | 处理 |
|---|---|---|
| 锁屏（有密码） | `Device is password protected. Please unlock and retry.` | 解锁并保持亮屏；建议「设置 → 显示与亮度 → 自动锁定 → 永不」 |
| 未点「信任」 | 配对失败 / lockdown 报错 | 解锁后在弹窗点「信任」 |
| 重启后未解锁过一次 | 任何服务都起不来 | 手动输密码解锁一次 |
| 只充电线 | `usbmux list` 为空 | 换数据线 |

**注意**：`usbmux list` 只需要 usbmuxd 报设备列表，**锁屏也能过**；
但任何实际服务（syslog / pcap / AFC / house_arrest）都要**已解锁 + 已配对**的 lockdown 会话。
所以「`usbmux list` 有输出」**不等于**「能抓数据」。

---

## 4. 环境自检脚本该长什么样

一个靠谱的自检应该**逐层**检查并给出可操作的提示：

1. Python 版本 + 解释器绝对路径（区分 Store 占位符）
2. pymobiledevice3 版本
3. Apple 服务状态（通配符匹配服务名）
4. **27015 端口是否监听**
5. `usbmux list --usb --simple` → 只有 UDID 列表，不碰 lockdown，最稳
6. `usbmux list --usb`（完整）→ 这一步才需要配对，用来暴露「锁屏 / 未信任」

第 5、6 步要分开：先用第 5 步判断「线通不通」，再用第 6 步判断「会话能不能建」。
