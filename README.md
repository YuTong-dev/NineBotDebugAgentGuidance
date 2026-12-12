# iOS App 缓存取证：取回车联网 OTA 固件

一次完整实验的记录，以及给其他 Agent 的复现指南。

**目标**：iPhone 上的九号 App 为某台车下载了 OTA 固件，把这个固件**原件**取出来并验证。

**结论**：抓日志、抓包、备份、读整容器——四条路都会卡住。唯一稳定的是：

> App 会把**已解密**的 API 响应写进自己的网络缓存 SQLite，而这个库常落在 App 沙盒的
> `Documents/` 下——恰好是 iOS 上唯一允许批量读取的目录。OTA 元数据（含下载直链）就在里面。

---

## 目录

```
docs/     文档（先读 00-guide.md）
code/     脚本（环境自检、日志抓取、沙盒探测、缓存扫描、pcap 提取）
```

| 文档 | 内容 |
|---|---|
| [docs/00-guide.md](docs/00-guide.md) | **主指南**：决策树 + 六阶段流程 + 自查清单 |
| [docs/01-environment.md](docs/01-environment.md) | Windows 环境：Python、usbmuxd、配对、pmd3 补丁 |
| [docs/02-log-capture.md](docs/02-log-capture.md) | 日志抓取：能抓到什么、抓不到什么 |
| [docs/03-sandbox-limits.md](docs/03-sandbox-limits.md) | 沙盒边界：house_arrest / CoreDevice / 备份 |
| [docs/04-winning-route.md](docs/04-winning-route.md) | **成功路线**：定位落盘文件 → 扫缓存库 → 取直链 |
| [docs/05-container-format.md](docs/05-container-format.md) | 固件容器格式与三层校验 |
| [docs/06-failure-modes.md](docs/06-failure-modes.md) | 失败模式速查表 |

| 脚本 | 用途 |
|---|---|
| [code/check_env.py](code/check_env.py) | 环境自检：服务、27015 端口、设备、配对 |
| [code/capture_ios.py](code/capture_ios.py) | 双通道日志抓取（无缓冲、掉线自动重启、URL 去重） |
| [code/find_app_fw.py](code/find_app_fw.py) | 用 house_arrest/AFC 遍历 App 沙盒找大文件 |
| [code/probe_ha.py](code/probe_ha.py) | 探测哪种 house_arrest vend 命令可用 |
| [code/find_ota_url_in_app_cache.py](code/find_ota_url_in_app_cache.py) | **核心**：扫 `Documents/` 里的缓存 SQLite，抽 URL / md5 |
| [code/extract_fw_from_pcap.py](code/extract_fw_from_pcap.py) | 兜底：pcapng → TCP 重组 → 找固件魔数导出 |
| [code/nbtea.py](code/nbtea.py) | 容器识别 / TEA 外壳解密（**MIT**，见下） |
| [code/unpack_d2x5.py](code/unpack_d2x5.py) | 解 `D2X5`+zipfs **或** `RAW ` 容器，逐层校验 |

---

## 最短路径

```bash
# 0. 环境（详见 docs/01）
python code/check_env.py

# 1. 把 App 的 Documents 拉下来（iOS 17+ 只有这一层能读）
MSYS_NO_PATHCONV=1 pymobiledevice3 apps pull --documents <bundle-id> /Documents ./app_docs

# 2. 扫缓存库，找 OTA 直链
python code/find_ota_url_in_app_cache.py ./app_docs --key ota -v

# 3. 下载并校验
curl -sS -o fw.bin -A "Mozilla/5.0" '<直链>'
md5sum fw.bin          # 与缓存记录里的 md5 字段比对

# 4. 识别 / 解包（可选）
python code/nbtea.py id fw.bin
python code/unpack_d2x5.py fw.bin
```

`docs/00-guide.md` 里有完整的六阶段流程、每步的验收标准，以及第 3 步失败时的备选路线。

> 示例里的 bundle id 用的是九号出行 App `cn.ninebot.segway`；换成别的 App 流程完全一样。

---

## 三条铁律

1. **OTA 一旦在车端开始，不要中断。** 中断可能让仪表/控制器变砖。
   本文所有取证动作都不需要中断升级。
2. **只对自己的设备和车辆操作。** 只用于分析、维修、归档。
3. **不要公开分发固件本体。** 本仓库不含任何固件、密钥或厂商私有算法实现。

---

## 许可

- 文档与脚本（除 `code/nbtea.py`）：[CC BY-NC-ND 4.0](LICENSE) —— 非商业、禁止改写、须署名。
- `code/nbtea.py`：**MIT**（[LICENSES/MIT.txt](LICENSES/MIT.txt)），源自上游 NinebotDebug，
  不得改用 CC 条款覆盖。

按现状提供，不负任何担保。本仓库可能随时修改或删除。

---

## 致谢

固件容器（TEA 外壳）的**格式认知**——8 字节块、轮数、前块异或链式、尾部校验和、
每 1024 字节的密钥轮换——以及「外壳解开后找 `PK\x03\x04` 判断内层是 zipfs」这个方法，
来自社区项目：

**NinebotDebug** — <https://github.com/EVWD1337/NinebotDebug>
作者 **ReaWork**，MIT License，`Copyright (c) 2026 ReaWork`。

本仓库**未复制**其任何源码、解密参数或固件；容器描述停留在结构层面
（足以识别格式，不足以直接解密）。需要实际参数请自行前往上游并遵守其许可。
