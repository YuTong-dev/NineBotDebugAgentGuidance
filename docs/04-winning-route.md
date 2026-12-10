# 04 · 成功路线详解：从 App 的网络缓存里拿到 OTA 直链

> 这是本项目的**核心方法**。全程不需要抓包、不需要备份、不需要越狱，
> 也不需要碰厂商的链路加密（如易盾/NetEase HTProtect）。

---

## 原理

```
App 请求 OTA 接口  ──►  传输层加密（易盾/SM4/…）──►  App 内部解密
                                                        │
                                                        ├─► 业务逻辑（弹升级确认、开始下载）
                                                        │
                                                        └─► 网络缓存落盘（★ 明文）
                                                              Documents/<cache-id>/manifest.sqlite
                                                              key   = "/iot_ota/ota/get-last-firmware_<SN>"
                                                              value = NSKeyedArchiver bplist（含 down_url）
```

**关键洞察**：链路加密只保护传输；App 为了让离线/弱网可用，会把**解密后**的响应写进本地缓存，
而这个缓存目录恰好落在唯一可访问的 `Documents/` 下。

---

## 步骤 1 · 让 App 完成一次「获取固件信息」

不需要真的升级。只要 App 走到「检查是否有新固件」那一步，
对应的 API 响应就会被缓存。

> **这就是为什么必须在"没有第二次机会"之前做完这一步**：
> 一旦车已经升级到最高版本，App 可能不再请求/不再缓存这条记录。
> 所以**先确认方法可行，再去车旁边操作**（或者至少一次操作里并行做完取证）。

---

## 步骤 2 · 把 `Documents/` 拉下来

```bash
BUNDLE=<app-bundle-id>          # 先用 core-device list-apps 确认
MSYS_NO_PATHCONV=1 pymobiledevice3 apps pull --documents "$BUNDLE" /Documents ./app_docs
```

体积大的时候要等几分钟。

---

## 步骤 3 · 找网络缓存用的 SQLite

```bash
cd app_docs
find . -name "*.sqlite" -o -name "*.db" | xargs ls -la | sort -k5 -n | tail -20
```

**优先看这个组合**：

- 一个不大的 `.sqlite`（几十 KB 的索引）
- **旁边带一个很大的 `-wal`**（几十 MB）← 说明它最近写了很多东西

---

## 步骤 4 · 读表和键名

```bash
python - <<'EOF'
import sqlite3, sys
con = sqlite3.connect("app_docs/Documents/<cache-id>/manifest.sqlite")
tabs = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
print("tables:", tabs)
for t in tabs:
    cols = [d[1] for d in con.execute(f'pragma table_info("{t}")')]
    n = con.execute(f'select count(*) from "{t}"').fetchone()[0]
    print(f"  {t}: {n} rows  cols={cols}")
EOF
```

典型形态：

```
tables: ['manifest']
manifest: 73 rows  cols=['key', 'filename', 'size', 'inline_data',
                          'modification_time', 'last_access_time', 'extended_data']
```

按关键字筛：

```sql
select key, size from manifest
 where key like '%ota%'      or key like '%firmware%'
    or key like '%upgrade%'  or key like '%update%'
    or key like '%version%'
 order by size desc;
```

> `key` 常常是「路径/接口名 + 车辆或设备标识」的组合 —— **这个键里可能含设备序列号，
> 写进文档前要脱敏（UDID / SN / 任务号 / 带签名的直链 → 占位符）。

---

## 步骤 5 · 从 `inline_data` 里把 URL 挖出来

先看它是什么格式：

```bash
python - <<'EOF'
import sqlite3
con = sqlite3.connect(".../manifest.sqlite")
k = "/iot_ota/ota/get-last-firmware_<SN>"
data = con.execute("select inline_data from manifest where key=?", (k,)).fetchone()[0]
print(len(data), data[:16])
open("blob.bin","wb").write(data)
EOF
```

`bplist00` 开头 = `NSKeyedArchiver` 归档。**里面的字符串是明文的**，直接扫：

```bash
strings -n 8 blob.bin | grep -E '^https?://' 
# Windows 没有 strings 时用：
python -c "import re,sys;d=open('blob.bin','rb').read();print('\n'.join(s.decode('utf8','replace') for s in re.findall(rb'[\x20-\x7e]{16,}',d)))"
```

你会看到两类字符串：

1. **UI 用的图片 URL**（`.../device-config/images/...`）—— 干扰项，忽略
2. **固件直链**（路径里含 `bin`/`firmware`/`encrypt`/`ota`，查询串是云存储签名）← 目标

同一条记录里还会带齐元数据：

```
task_code / task_id / file_size / md5 / verify_code / pn / last_version / current_version
down_url / blue_down_url / ota_way / ota_status / part_name / part_type
```

**`md5` 字段务必抄下来 —— 它是第 1 层校验的依据。**

---

## 步骤 6 · 立刻下载并校验

```bash
curl -sS -o fw.bin -A "Mozilla/5.0" '<直链>'
ls -l fw.bin
md5sum fw.bin        # 必须等于元数据里的 md5
```

云存储预签名 URL 通常带 `X-Amz-Expires=<秒>`（常见从几小时到一天不等），
**不要拖到第二天**。若 403/404：

- 过期 → 重新触发 App 拉一次固件信息，缓存里的直链会更新
- 签名一次性 → 只能重新触发

---

## 步骤 7 · 格式判定与解包

见 [05-container-format.md](05-container-format.md)。

---

## 为什么这条路线比其它路线好

| 路线 | 需要 | 成功率 | 备注 |
|---|---|---|---|
| **Documents 缓存挖 URL** | 只要一次 API 请求被缓存 | **高** | 本案成功 |
| 日志抓 URL | App 自己打印 URL | 低 | 现代 App 基本不打 |
| 备份提取 | 文件不在 Caches | 低 | 固件几乎总在 Caches |
| `VendContainer` | App 有文件共享能力 | 低 | iOS 17+ 基本全拒 |
| 传输抓包 | 传输明文 + 正好在传 | 中 | 需要卡时机，且常被 TLS |
| MITM | 无证书固定 + 装 CA | 中 | 需要手机端多次手工操作 |

---

## 通用化：这个套路对别的 App 也成立

把它抽象成一句话：

> **在 `Documents/` 下找「小索引库 + 大 WAL」的 SQLite，按业务关键字查 `key`，
> 然后从 BLOB 里扫明文 URL。**

适用条件：

- App 用 SQLite/文件做网络缓存（非常普遍：`URLCache`、自研 `CacheManager`、RN 的 fetch 缓存…）
- 缓存目录在 `Documents/`（不少 App 为了"不被系统清理"会这么做）

不适用：

- 缓存全部在 `Library/Caches`（那就只剩抓包/注入）
- 缓存内容被二次加密（很少见，成本高）

---

## 一句话复盘

> **不要和加密较劲，去它解密之后落盘的地方找。**
> 传输层加密 ≠ 落盘加密。绝大多数 App 只做了前者。
