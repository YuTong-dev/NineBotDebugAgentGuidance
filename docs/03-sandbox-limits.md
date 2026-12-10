# 03 · iOS 沙盒访问边界：谁能读什么

> 这一节是整个任务里**最反直觉**的部分。四个看起来都能用的入口，实际只有一个是通的。

环境：iOS 17+ / 27.x（App Store 安装的第三方 App）。

---

## 总览表

| 方式 | 能读到 | 第三方商店应用实测 |
|---|---|---|
| iTunes/Finder 本地备份 | `Documents`、`Library`（**除 Caches**）、`tmp` 例外 | ⚠️ Caches 内文件**永远拿不到** |
| `house_arrest` → `VendContainer` | 整个数据容器 | ❌ `InstallationLookupFailed` |
| `house_arrest` → `VendDocuments` | **仅 `Documents/`** | ✅ 唯一可用 |
| AFC 路径穿越 `Documents/../Library` | 理论上容器内 | ❌ `PERM_DENIED` |
| CoreDevice `filesystemoperation` | 数据容器 / App Group | ❌ 商店应用 `isContainerAccessible: false` |
| DVT (`developer dvt ls <abs path>`) | 设备文件系统 | ❌ 连 `/private/var/mobile/Media` 都列不出来 |
| `afc`（媒体目录服务） | `/var/mobile/Media` | 读不到 App 容器 |

**一句话：iOS 上"读一个商店 App 的任意文件"这件事，官方渠道已经封死到只剩 `Documents/`。**

---

## 1. `house_arrest`：两个命令的区别是决定性的

```bash
BUNDLE=<app-bundle-id>
PY="python -m pymobiledevice3"

# 整个容器
MSYS_NO_PATHCONV=1 $PY apps pull $BUNDLE /Library/Caches out/
# -> ERROR The device refused to open the container of <bundle>: InstallationLookupFailed

# 只要 Documents
MSYS_NO_PATHCONV=1 $PY apps pull --documents $BUNDLE /Documents out_docs/
# -> 成功
```

### 为什么 `VendContainer` 被拒

`VendContainer` 需要 App 具备「iTunes 文件共享」能力（`UIFileSharingEnabled`）或相应授权。
绝大多数 App 没有，于是 iOS 直接回 `InstallationLookupFailed`
（注意：**不是** `ApplicationLookupFailed`，后者才是"App 没装"）。

枚举过的无效尝试（全部失败，别重复）：

```
{"Command":"VendContainer","Identifier":B}
{"Command":"VendContainer","Identifier":B,"ClientOptions":{"ApplicationIdentifier":"<team>."+B}}
{"Command":"VendContainer","Identifier":B,"ApplicationIdentifier":"<team>."+B}
{"Command":"VendContainer","Identifier":B,"ContainerType":"Data"}
{"Command":"VendDocuments","Identifier":B,"ContainerType":"Data"}   ← 只有这个 OK
```

### 路径穿越也没用

```
/Documents/../Library/Caches/X   -> AFC status PERM_DENIED
/../Library/Caches/X             -> AFC status INVALID_ARG
/Documents/..%2fLibrary/...      -> AFC status OBJECT_NOT_FOUND
```

AFC 服务端做了规范化检查。**不要在这上面花时间。**

### ⚠️ Shell 陷阱：Git Bash 会改写路径

```bash
pymobiledevice3 apps pull --documents <bundle> /Documents out/
# ERROR Opcode: GET_FILE_INFO failed ... for file: C:/Program Files/Git/  (OBJECT_NOT_FOUND)
```

MSYS 把 `/Documents` 当成 Windows 绝对路径重写了。加 `MSYS_NO_PATHCONV=1` 前缀即可。

---

## 2. CoreDevice（iOS 17+ 的 Xcode 通道）

`developer core-device list-directory/read-file` 支持四个 domain：

```
appDataContainer | appGroupDataContainer | temporary | systemCrashLogs
```

看起来完美，实际：

```bash
pymobiledevice3 developer core-device list-directory appDataContainer "" \
    --identifier <bundle> --userspace
# -> {'ErrorCode': 3, 'ErrorDomain': 'ContainerLookupErrorDomain'}
```

先看 App 列表里的开关：

```bash
pymobiledevice3 developer core-device list-apps --userspace
```

```json
{
  "bundleIdentifier": "<app-bundle-id>",
  "isContainerAccessible": false,          // ← 决定命运的就是这一行
  "isDeveloperApp": false,
  ...
}
```

**只有开发者自签名的 App 才会是 `true`。**
**商店应用一律 false**，CoreDevice 的容器通道对它们不可用。

错误码对照（实测）：

| ErrorCode | 场景 |
|---|---|
| 2 | 系统 App / 无数据容器 |
| 3 | 第三方商店应用（容器不可访问） |
| 7 | App Group 容器不可访问 |

### 副产品：`list-apps` 是找 bundle id 的最佳来源

比 `apps list` 更结构化，且字段里直接给出
`bundleIdentifier` / `version` / `path` / `isContainerAccessible`。
**先在这里确认 bundle id，再动手**（本实验就因为交接文档里写错了 bundle id 而白跑）：

```bash
pymobiledevice3 developer core-device list-apps --userspace > apps.json
```

> 另一个坑：`--userspace` 是必需的无 root 隧道。不带它会报
> `Device is not connected.`（因为缺 RSD 隧道，不是设备真掉了）。

---

## 3. 备份：Caches 是结构性盲区

iOS 备份（含 iTunes/Finder/`idevicebackup2`/`pymobiledevice3 backup2`）**按设计排除**：

```
Library/Caches/**
tmp/**
```

而 App 下载的大文件，**默认几乎都落在 `Library/Caches`**（因为 Apple 要求可再生数据放 Caches，
避免把备份撑大）。所以：

> **只要固件在 `Library/Caches`，"备份提取"这条路 100% 走不通，不要尝试。**

判断方法很简单：`02-log-capture.md` 里的 FSEvents 一抓，路径就出来了。

`pymobiledevice3 backup2` 的相关选项（`--only` / `--only-regex` / `--patch-manifest`）
是用来**裁剪备份产物**的，不是用来扩大备份范围的 —— 别指望它们能捞出 Caches。

---

## 4. DVT（Instruments 通道）

```bash
MSYS_NO_PATHCONV=1 pymobiledevice3 developer dvt ls "/private/var/mobile/Media" --userspace
# -> Failed to list directory: /private/var/mobile/Media
```

连公开媒体目录都列不出来，说明这条 `directoryListing` 通道在实测的 iOS 版本上不可用/受限。
**不要把它当成"万能文件浏览器"。**

---

## 5. 结论：可用的只有 `Documents/`

于是任务的重心从「怎么读到任意文件」变成：

> **怎么让目标数据出现在 `Documents/` 里。**

答案通常不是你去搬它，而是**App 自己已经搬过了** ——
App 的网络层缓存、SQLite、导出目录，大量落在 `Documents/` 下。
详见 [04-winning-route.md](04-winning-route.md)。

### 一个反例（本实验实测）

拉下来的 `Documents/` 体积往往很可观，内容很杂，其中：

- 地图 SDK 缓存（几十 MB 的二进制）
- RN/JS bundle
- 一堆 `DynamicFile_*`（其实是 ZIP，`PK\x03\x04` 开头）
- **一个小体积的 `manifest.sqlite` + 一个大体积的 `-wal`** ← 就是这个

**教训：`Documents/` 看着很杂，但"小体积的 SQLite + 大体积 WAL"这个组合，
往往就是最近活动过的缓存库，优先查它。**
