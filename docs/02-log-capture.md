# 02 · iOS 日志抓取：能抓到什么，抓不到什么

> 结论先行：**日志是定位「文件落在哪」的神器，但基本抓不到「下载 URL」。**
> 别把时间浪费在从日志里捞 URL 上。

---

## 1. 两个通道，别只开一个

`pymobiledevice3` 有两个日志子命令，走**不同的系统服务**：

| 命令 | 后端服务 | 内容 | 特点 |
|---|---|---|---|
| `syslog live` | `com.apple.os_trace_relay` | 与 Console.app 相同，**含 DEBUG/INFO** | 量很大，最全 |
| `syslog live-old` | `com.apple.syslog_relay` | 传统 relay 文本流 | 量小（~1/10），可能缺 os_log 条目 |

**建议两个都开**（本实验里 App 的自研日志在 `live` 通道里更全）。

```bash
pymobiledevice3 syslog live     --out syslog.log
pymobiledevice3 syslog live-old --out syslog_old.log
```

### 坑 1：块缓冲会吞掉你的日志

`live-old` 的实现是 `print(line)`（**没有 flush**）。如果你把子进程 stdout 重定向到文件，
Python 会块缓冲 —— 数据要攒到 4–8 KB 才落盘；进程被杀时缓冲区里的行直接丢。

**必须给子进程加 `-u`**：

```bash
python -u -m pymobiledevice3 syslog live-old > syslog.log
# 或者用 syslog live 自带的 tee： --out FILE
```

### 坑 2：子进程秒退时你什么都看不到

如果设备锁屏 / 未配对，子进程会立刻退出。一个「忠实执行」的包装脚本会打印
`syslog ended` 然后安静退出 0 —— 让人误以为"抓到了但没数据"。**必须**：

1. 启动后 2–3 秒检查 `proc.poll()`；
2. 失败时把子进程 stderr 的**尾部**打出来；
3. 支持**自动重启**（升级/传输过程中掉一次流，否则前功尽弃）。

### 坑 3：日志会刷爆磁盘

`live` 通道的输出量很大，几十分钟就能涨到 GB 级。长时间挂着务必：
- 抓完立刻按关键字裁剪，原始大文件及时删；
- 或者用服务端过滤：`--regex`/`--invert-match`（`live` 支持）。

---

## 2. 能抓到的：文件系统事件（定位落盘路径）

这是**最有价值**的用法。iOS 的 FSEvents 会打到 `UserEventAgent` 的日志里，**带完整绝对路径**：

```
UserEventAgent{com.apple.fsevents.matching} <INFO>: Received FSEvent about
  /private/var/mobile/Containers/Data/Application/<CONTAINER-UUID>/Library/Caches/<feature>/<task>/<part>/firmware.bin
```

捞法：

```bash
grep -a "FSEvent" syslog.log \
  | grep -ao "/private/var/mobile/Containers/Data/Application/[^ ,\"]*" \
  | sort -u
```

顺带能拿到：

- 文件**创建 → 完成**的时间跨度（判断下载耗时、是否真的下完）
- 临时文件名（如 `download.tmp`）→ 说明是"先下 tmp 再改名"的模式
- 沙盒拒绝记录：`Sandbox: <process> deny(1) file-read-data <path>`
  —— **这行反过来证明文件确实存在**，而且告诉你哪个进程被拒了

---

## 3. 抓不到的：HTTP 请求的 URL

三个层面都会被拦：

| 层面 | 现象 | 原因 |
|---|---|---|
| `Network`/`nw_connection` 子系统 | `Hostname#deadbeef:443`、`IPv4#a1b2c3d4:443` | 主机名被**哈希**，路径/查询串完全不出现 |
| `CFNetwork`/`URLSession` | 只有连接状态、字节数统计 | 不打印 URL |
| 系统 `nsurlsessiond` | 只报 task 状态和进程 | 同上 |

因此**凡是「从日志里 grep 出 OTA 下载 URL」的方案都不靠谱** ——
除非目标 App 自己用 `NSLog`/`print`/自研 logger 把 URL 打了出来。

> 本实验里，HANDOFF 文档**假设**存在一条
> `downloadBinContentToFile start, url: https://...` 的日志。实测**全量日志 0 命中** ——
> 这条日志根本不存在。**教训：不要相信"应该会有"的日志，先 grep 验证。**

### 但 App 自己的日志通常不脱敏

好消息：App 通过 os_log 输出的**业务日志是明文**的（包括中文、JSON、甚至 API 的 token 请求 URL）。
唯一被系统脱敏的是 `%{private}` 标注的字段和网络框架自身的字段。

所以：

- ✅ 能拿到 App 的业务日志（请求哪个接口、返回什么状态）
- ❌ 拿不到系统网络层看到的 URL 路径

---

## 4. 一条实用判据：怎么判断"这个 App 会不会打 URL"

```bash
# 先看 App 有没有自己的 logger subsystem
grep -ao "[A-Za-z]*{[A-Za-z0-9_.]*}\[[0-9]*\]" syslog.log | sort | uniq -c | sort -rn | head

# 再看它打出的内容里有没有明文 URL
grep -a "<AppName>{" syslog.log | grep -aoE "https?://[^\"' ]{10,}" | sort -u | head
```

如果 App 的日志里出现过**任何**明文 URL，说明它的 logger 没脱敏，**值得**继续在日志里找下载 URL。
如果一个都没有（本实验就是这样），立刻放弃 A 路线，转 `04-winning-route.md`。

---

## 5. 抓取脚本的必备特性（清单）

- [ ] 子进程加 `-u`，或直接 `--out` 落盘 + 自己 tail
- [ ] 设备检测用 `usbmux list --usb --simple`，**不要把异常字符串当成"设备已找到"**
- [ ] 启动 3 秒存活检查 + 打印错误尾部
- [ ] 子进程退出后**自动重启**（升级/传输中断流很常见）
- [ ] 关键字行单独落一份（避免事后 grep 一个 GB 级的大文件）
- [ ] URL 去重（同一 URL 会出现几十次）
- [ ] 关键字加**词边界**（`ota` 会命中 `total`/`rotation`/`quota`）
- [ ] `finally` 里 terminate 子进程，别留孤儿进程占着设备
- [ ] 心跳日志（每 30 秒报行数），方便判断"还活着吗"

---

## 6. 磁盘与后处理

抓完先裁剪，再决定留什么：

```bash
# 只留和 OTA 相关的行，去掉内核/蓝牙/定位噪音
grep -aiE "(<app-bundle>|ota|firmware|\.bin\b|download|FirmwareUpgrade)" syslog.log \
  | grep -aivE "(kernel|bluetoothd|locationd|SpringBoard|IO80211|symptomsd)" \
  > hits_relevant.txt
```

通常能压掉两个数量级以上。原始大日志可以直接删，只把筛选结果作为证据归档。
