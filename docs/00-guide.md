# Agent 操作指南：从 iOS 设备提取车联网 OTA 固件

> 目标读者：被分配「把某台车/设备的 OTA 固件从手机里弄出来」这个任务的 Agent 或工程师。
>
> 阅读顺序：本文 → `04-winning-route.md`（核心）→ 需要时查 `06-failure-modes.md`。

---

## 0. 三条铁律

1. **OTA 一旦在车端开始不要中断** —— 可能变砖，且不可远程恢复。本文所有取证动作都不需要中断它。
2. **只对自己的设备**操作，用于分析 / 维修 / 归档。
3. **不要公开分发固件本体**；文档里的 UDID、SN、任务号、带签名的直链一律用占位符。

## 1. 先判断：这个任务到底有几种解法

```
目标：拿到 App 为某设备下载的 OTA 固件原件
│
├─ A. 抓 App 的下载 URL
│   └─ 只有 App 自己把 URL 打到日志里才可行
│      ├─ 用 NSLog/print/自研 logger → 明文可见  ← 可试
│      └─ 用 URLSession/nw_connection → 主机名被哈希，路径不可见  ← 白费力气
│
├─ B. 手机备份（iTunes/Finder/idevicebackup2）
│   └─ 固件在 Library/Caches 吗？
│      ├─ 是 → 备份不含 Caches，死路
│      └─ 否 → 可以，直接解 Manifest.db
│
├─ C. 直接读 App 沙盒（house_arrest / CoreDevice）
│   ├─ VendContainer（整个容器）→ iOS 17+ 对 App Store 应用基本都拒
│   └─ VendDocuments（仅 Documents）→ 通常可用   ← 关键抓手
│
├─ D. App 把「解密后的 API 响应」缓存进 Documents 里的 SQLite
│   └─ 里面就有下载直链  ← ★ 最高性价比，先试这个
│
├─ E. 传输阶段抓包（手机 ↔ 车机）
│   └─ 仅当传输是明文（HTTP/自定义 TCP）且你赶在传输时抓到
│
└─ F. 越狱 / 重签 App / 注入 frida
    └─ 门槛高，衍生风险大，作为最后手段
```

**优先级建议：D → C → B → A → E → F。**
**先花几分钟试 D，比花几小时抓日志划算得多。**

---

## 2. 阶段一：环境先跑通

**别急着抓数据，先让 `usbmuxd` 和 Python 都通。**
详细步骤见 [01-environment.md](01-environment.md)。

验收标准（三条全绿才往下走）：

```bash
python -m pymobiledevice3 usbmux list --usb --simple      # 至少一个 UDID
python -m pymobiledevice3 lockdown info                   # 能打出 JSON，不报 password protected
nc -z 127.0.0.1 27015 || echo "usbmuxd 没起"
```

> Windows 上最容易卡住的两点：
> ① 装了 iTunes 但**没有 Apple Mobile Device Support**（服务不存在、27015 不监听）；
> ② `python` 只是 Microsoft Store 的占位符（`python --version` 无输出）。

---

## 3. 阶段二：定位固件到底落在哪（纯日志技巧）

**不要猜路径。** iOS 的 FSEvents 会把所有文件写入事件打到 `UserEventAgent` 的日志里，
连完整绝对路径都带出来 —— 这是定位 App 沙盒文件最快的手段。

```bash
# 1) 开抓日志（两个通道都开，见 02-log-capture.md）
pymobiledevice3 syslog live --out syslog.log      # os_trace，含 DEBUG
pymobiledevice3 syslog live-old --out syslog_old.log   # syslog_relay

# 2) 在手机上触发下载（点升级）

# 3) 从日志里捞 App 容器内的写入路径
grep -a "FSEvent" syslog.log \
  | grep -ao "/private/var/mobile/Containers/Data/Application/[^ ,\"]*" \
  | sort -u
```

你会看到类似：

```
.../Data/Application/<APP-CONTAINER-UUID>/Library/Caches/<Feature>/<vehicle>/<task>/<part>/firmware.bin
.../Data/Application/<APP-CONTAINER-UUID>/Documents/<cache-id>/manifest.sqlite
```

**验收标准**：能说出「固件文件的绝对路径」和「它是否在 `Documents` 下」。

- 在 `Documents` 下 → 直接跳到阶段三，AFC 就能拉。
- 在 `Library/Caches` 下 → **备份和 house_arrest 都救不了**，只能靠阶段四（缓存 DB）或抓包。

---

## 4. 阶段三：挨个试沙盒访问方式

沙盒边界详见 [03-sandbox-limits.md](03-sandbox-limits.md)。按顺序试：

```bash
BUNDLE=<app-bundle-id>            # 从 `apps list` 里找，别信记忆
pymobiledevice3 apps list --type User | grep -i <关键词>

# ① 只要 Documents（成功率最高）
MSYS_NO_PATHCONV=1 pymobiledevice3 apps pull --documents $BUNDLE /Documents ./app_docs

# ② 整个容器（iOS 17+ 对商店应用常报 InstallationLookupFailed，正常）
MSYS_NO_PATHCONV=1 pymobiledevice3 apps pull $BUNDLE /Library/Caches ./app_caches
```

判定：

| 结果 | 含义 |
|---|---|
| `VendDocuments` 成功、`VendContainer` 报 `InstallationLookupFailed` | 正常，iOS 17+ 的默认行为 |
| `ContainerLookupErrorDomain` | 走的是 CoreDevice 通道；`list-apps` 里 `isContainerAccessible:false` 就无解 |
| `PERM_DENIED`（路径穿越 `../Library/Caches`） | 正常，别浪费时间 |
| 两个都成功 | 直接拿 `Library/Caches`，收工 |

> **Shell 陷阱**：Git Bash / MSYS 会把 `/Documents` 改写成 `C:/Program Files/Git/Documents`。
> 命令里必须加 `MSYS_NO_PATHCONV=1`（PowerShell 用户无此问题）。

---

## 5. 阶段四：从 `Documents` 的网络缓存里挖直链（核心）

见 [04-winning-route.md](04-winning-route.md)。要点：

1. 在拉下来的 `Documents/` 里找 SQLite：`find . -name "*.sqlite*"`。
   名字常是 `manifest.sqlite` / `cache.db` / `network_cache.sqlite`，**旁边还有 `-wal`/`-shm`，必须一起拷**，
   否则读到的是旧数据。
2. 看表结构：

   ```sql
   select name from sqlite_master where type='table';
   pragma table_info(<table>);
   ```

   典型形态是 `key TEXT, filename TEXT, size INT, inline_data BLOB, ...`。
3. 按关键字筛：

   ```sql
   select key, size from <table>
    where key like '%ota%' or key like '%firmware%' or key like '%upgrade%' or key like '%update%';
   ```
4. `inline_data` 若是 `bplist00` 开头 —— 那是 `NSKeyedArchiver` 归档，
   **字符串是明文的**，直接扫可打印字节就能看到 URL：

   ```bash
   sqlite3 cache.db "select writefile('blob.bin', inline_data) from <table> where key='...';"
   strings -n 8 blob.bin | grep -E '^https?://'
   ```

5. 拿到的直链常是**云存储预签名 URL**（`X-Amz-Expires=<秒>`）。
   **立刻下载**，不要等。同时记录元数据：

   ```
   task_code / file_size / md5 / verify_code / pn / last_version / down_url
   ```

   **`md5` 字段是后面校验原件真实性的关键。**

**验收标准**：能打印出一条 `https://...` 直链 + 一个 32 位 hex 的 md5 字段。

---

## 6. 阶段五：下载 + 三层校验

```bash
curl -sS -o fw.bin -A "Mozilla/5.0" "<直链>"
ls -l fw.bin
md5sum fw.bin        # 必须等于元数据里的 md5  ← 第 1 层
```

格式判定（见 [05-container-format.md](05-container-format.md)）：

| 魔数 | 含义 |
|---|---|
| `PK\x03\x04` | 裸 zip，直接解 |
| `D2X5`（偏移 0） | 明文容器，直接解 zipfs |
| 其它 + 长度是 8 的倍数 | 可能是自研加密外壳（TEA 家族），需先解密 |
| 其它 + 长度非 8 倍数 | 可能是 `RAW`/自定义头，先 dump 头部再看 |

解密/解包后，**必须逐个比对各文件自带的 md5**（或容器内 `.md5` 文件）：

```
第 1 层：外层文件 md5 == 服务端元数据 md5
第 2 层：外壳校验和（如 TEA 尾部 4 字节 checksum）通过
第 3 层：容器内每个镜像 md5 == 容器内 .md5 条目
```

三层全绿才算「拿到的是原件」。**只有第 3 层也能过但第 1 层不过，说明你拿到的是不同构建。**

---

## 7. 阶段六：如果 D 路线失败，怎么办

按成功率从高到低：

1. **换一个 App 版本 / 换一台设备再试**：老版本的 App 更爱把 URL 打到日志里。
2. **杀进程重启 App 触发重新缓存**：有些 App 只在首次拉取时写缓存。
3. **再走一次 OTA 流程触发新下载**：注意车上可能已是最新版本，没有第二次机会 ——
   这就是为什么**第 4 步（挖缓存）必须在下楼之前想清楚**。
4. **传输阶段抓包**：仅当传输明文。iOS 侧可用 `pymobiledevice3 pcap --out x.pcapng`，
   然后自己重组 TCP 流找魔数（见 `code/extract_fw_from_pcap.py`）。
5. **MITM**：手机连 WiFi + 设代理到本机（mitmproxy）+ 装并信任 CA。
   对使用证书固定（pinning）的 App 无效。
6. **越狱/重签/frida**：最后手段，门槛与风险都高。

---

## 8. Agent 自查清单（交付前逐项打勾）

- [ ] 固件文件 md5 == 服务端元数据 md5
- [ ] 外壳校验和通过；解出的载荷魔数/版本字段合理
- [ ] 容器内所有镜像的 md5 全部匹配
- [ ] 记录了：直链（脱敏后）、文件大小、sha256、元数据字段
- [ ] **没有**把 UDID / 设备名 / SN / 账号 / 带签名的完整直链 / 云厂商 AccessKey 写进文档
- [ ] 记录了失败路径与报错原文（对后来者最有价值的部分）
- [ ] 提醒用户：升级不要中断；固件不要公开分发
