# 06 · 失败模式速查表

> 按「你看到的症状」查。每条都来自实测。
> 格式：**现象 → 根因 → 应对**。

---

## A. 环境 / 连接

| 现象 | 根因 | 应对 |
|---|---|---|
| `python --version` 无输出，退出码却是 0 | Microsoft Store 的 `python.exe` 占位符（0 字节） | `winget install --id Python.Python.3.12 -e`，用绝对路径调用 |
| `Failed to connect to usbmuxd socket. Make sure it's running.` | 没有 AMDS / 服务没起 | 见 `01-environment.md` §2；检查 27015 |
| `Get-Service 'Apple Mobile Device Service'` 找不到 | 该版本服务名叫 `Apple Mobile Device` | 通配符匹配 `Apple*` |
| 装了 iTunes 但 `Common Files\Apple\Mobile Device Support` 不存在 | 静默安装跳过了依赖组件 | 手工解内嵌 CAB → 装 3 个 MSI |
| `usbmux list` 为空 | 只充电线 / 未解锁信任 / 驱动没装 | 换**数据线**；解锁点信任；重装 AMDS |
| `Device is password protected. Please unlock and retry.` | 锁屏 | 解锁 + 自动锁定设为「永不」 |
| `usbmux list` 有设备，但任何服务都失败 | `usbmux list` 不建 lockdown 会话 | 用完整 `usbmux list`（不带 `--simple`）暴露配对错误 |
| `usbmuxd rejected the SavePairRecord request: {'Number': 22}` 后进程崩溃 | 老 usbmuxd 不支持该消息 | 打补丁吞掉异常（见 `01-environment.md` 坑 3） |
| `Device is not connected.`（core-device / dvt） | 缺 RSD 隧道，不是设备掉了 | 加 `--userspace` |
| Git Bash 下报 `... for file: C:/Program Files/Git/...` | MSYS 改写了 `/xxx` 路径参数 | 命令前加 `MSYS_NO_PATHCONV=1` |

---

## B. 日志抓取

| 现象 | 根因 | 应对 |
|---|---|---|
| 子进程立刻退出，脚本只打印一行「ended」就退出 0 | 未检查 `proc.poll()` | 启动 3 秒存活检查 + 打印 stderr 尾部 + 自动重启 |
| URL 迟迟不出现，进程被杀后全丢 | 子进程 stdout 块缓冲 | 加 `-u`，或用 `syslog live --out FILE` |
| 日志里 grep 不到下载 URL | iOS 把主机名哈希成 `Hostname#xxxxxxxx:443` | 放弃该路线，改挖缓存（`04-winning-route.md`） |
| 明明在抓，但 App 日志里一个明文 URL 都没有 | 该版本 App 的 logger 脱敏/不打 URL | 同上，转缓存路线 |
| 日志很快涨到 GB 级 | `live` 通道输出量很大 | 抓完立刻裁剪删除；或用 `--regex` 服务端过滤 |
| `hits` 文件全是 `total`/`rotation` 之类的误命中 | 关键字 `ota` 没有词边界 | 用 `\bota\b` / `ota_` / `_ota` |
| 抓取中途流断了没发现 | 没有心跳 | 每 30 秒打一行行数统计 |

---

## C. 沙盒访问

| 现象 | 根因 | 应对 |
|---|---|---|
| `InstallationLookupFailed`（VendContainer） | App 无文件共享能力（iOS 17+ 常态） | 改用 `--documents` |
| `ApplicationLookupFailed` | bundle id 写错了 | 用 `core-device list-apps` / `apps list` 核实 |
| `ContainerLookupErrorDomain: 3` | 商店应用 `isContainerAccessible: false` | 无解，换路线 |
| `ContainerLookupErrorDomain: 7` | App Group 容器不可访问 | 同上 |
| `AFC status PERM_DENIED`（路径穿越） | AFC 做了规范化检查 | 别试了 |
| `Failed to list directory: /private/var/mobile/Media` | DVT directoryListing 受限 | 别把 DVT 当文件浏览器 |
| 备份里找不到固件 | 文件在 `Library/Caches`，备份排除 | 结构性死路，换路线 |
| `apps pull` 拉了很大体积但没找到目标文件 | 目标不在 `Documents` 下 | 只能走缓存 DB 或抓包 |
| 读完 SQLite 数据是旧的 | 只拷了 `.sqlite`，没拷 `-wal`/`-shm` | 三个文件一起拷再读 |

---

## D. 拿到 URL 之后

| 现象 | 根因 | 应对 |
|---|---|---|
| 403 / 404 | 预签名过期（常见 24h）或一次性 | 重新触发 App 拉一次固件信息，取新链接 |
| 下到一半断了 | 网络抖动 | 重试；比对 md5 确认完整 |
| `md5(fw.bin)` ≠ 元数据 `md5` | 文件不完整 / 不是同一构建 | 重下；仍不符则说明是别的构建 |
| 长度不是 8 的倍数、但头部像随机 | 非 TEA（可能是流式加密） | dump 头部找特征，别硬套 TEA |
| 解密报 `checksum mismatch` | 密钥错 / 长度错 / 文件残缺 | 先核对长度关系（`cipher_len - 4 == plain_len`） |
| 解出的容器魔数不对 | 外壳还有第二层 | 先 dump 解密后的前 64 字节 |
| zip 里 `.md5` 解析出乱码 | 它是 **16 字节二进制**，不是文本 | 用 `md5(...).digest()` 比，不要比字符串 |
| 版本字段和界面显示不一致 | 界面文案是运营配置 | 以元数据 `last_version` + 镜像 md5 为准 |

---

## E. 判断与流程上的坑（最容易犯）

| 坑 | 说明 |
|---|---|
| **相信"应该有"的日志** | 交接文档里的 `downloadBinContent... url:` 日志**根本不存在**。任何"文档说会打某条日志"的假设，都要先 grep 验证再投入时间 |
| **信了错误的 bundle id** | 交接文档里写的 bundle id 是错的（把 `cn.<vendor>.<app>` 写成了 `cn.<vendor>.<vendor>` 之类的旧命名），白跑一轮。日志里的另一个标识（`com.` 前缀）**不是第二个 App**，只是 SpringBoard 图标 / 网络扩展的缓存键。用 `core-device list-apps` 核实 |
| **把「界面上显示的大小」当字节数** | 界面的 MB 数是四舍五入估算，不能用来推断容器对齐 |
| **混淆外壳尺寸与明文尺寸** | 因此错误推断"两个包差几个字节 → 不同构建"。比较必须在同一层级 |
| **在环境没跑通时就去车旁边** | 到现场才发现锁屏/未配对/服务没起，白跑一趟。**先在能坐下来的地方把环境跑通** |
| **没有 Plan B 就动手** | 一旦车升级完成、App 不再提供升级入口，就**没有第二次下载机会**。动手前必须确认「缓存路线可用」或有抓包预案 |
| **忘了 WAL** | SQLite 的增量数据在 `-wal` 里，只拷主库会读到旧状态 |
| **忘了脱敏** | 缓存 `key` 里含设备序列号、直链里含云厂商 AccessKey 和签名 —— 都会被顺手写进文档 |

---

## F. 效率上的唯一建议：调整顺序

本实验最大的一笔沉没成本，是**先花了大量时间在「抓 URL」上，最后才发现走错了方向**。

如果重来一次，正确顺序是：

1. 环境先跑通（Python + usbmuxd + 配对）
2. **先 `apps pull --documents` 看一眼有没有网络缓存 DB**
3. 有 → 直接按 [`04-winning-route.md`](04-winning-route.md) 走，**根本不用抓日志**
4. 没有 → 再考虑抓日志 / 抓包 / 备份 / 注入

> 把「验证 D 路线是否存在」提前到最前面，是这份文档最省时间的建议。
