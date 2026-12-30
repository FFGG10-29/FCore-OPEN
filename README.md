# FCore-OPEN

**FCoreTuner** 公开产物分发仓与多板卡双语 YAML Schema 索引库。

本仓库仅托管：
- **FCoreTuner 上位机安装包**（见 [Releases](../../releases)）
- **各主流板卡中英文 YAML 标定定义包**（按 ECU 握手 `signature` 精确索引，见 [`schema_manifest.json`](./schema_manifest.json)）
- **上游 `.ini` → FCore 双语 YAML 自动同步脚本与校验门禁**

> 说明：本仓库不托管任何编译后的第三方固件二进制文件；第三方板卡（如 `proteus`、`uaefi`、`EFIPRO_H7`、`microrusefi` 等）的 YAML 定义均由上游官方构建产物中的 `.ini` 自动转换生成，并经协议一致性门禁校验，确保偏移量、数据类型、缩放因子与官方固件 `signature` 100% 严格一致。

## 上位机拉取机制

FCoreTuner 连接 ECU 读取 `signature` 后，按以下顺序定位定义文件：
1. 内置旗舰板（`FCoreH753`）原生双语 YAML（离线秒连）
2. 本地按 `signature` 缓存的 YAML 目录
3. 本仓库 [`schema_manifest.json`](./schema_manifest.json) 索引对应的 GitHub Releases 双语 YAML 压缩包（含国内镜像回退与 SHA-256 校验）
4. 本地导入或上游官方 `.ini` 兜底

## 本地运行同步脚本

首次在本地运行前，如需把本仓库作为独立公开库推送到 GitHub Actions，先同步纯 Python 转换工具链（仅含 `fcore_schema`、`i18n_translators`、`lang.zh.json`、`validate_yaml.py`，不含任何硬件或固件源码）：

```powershell
.\scripts\sync_vendor_tools.ps1
```

测试抓取上游 `content.epicefi.com/firmware/latest/` 并生成双语 YAML + 更新清单：

```powershell
python .\scripts\sync_epicefi_schemas.py --boards proteus_f7,proteus_h7,uaefi --repo FFGG10-29/FCore-OPEN
```

## 小程序定义索引与镜像前缀

同步脚本在生成 `*_en.zip` / `*_zh.zip` 的同时，按中文 YAML 目录构建轻量 `*_mp_index.json`（常量/曲线/菜单索引，供小程序离线快速渲染），与压缩包一并上传至 Release 并在 `schema_manifest.json` 中登记 `mp_index_url` / `mp_index_sha256` / `mp_index_size_bytes`。`bits` 类字段按 `optPoolId` 与位宽判定 `toggle` 或 `picker`，避免多值位域被误渲染成开关。

发布上位机安装包时，`scripts/publish_tuner_release.ps1` 支持 `-MirrorPrefixes` 写入 `downloads_manifest.json`，并以无 BOM UTF-8 保存，供官网与上位机做国内镜像回退。
