# gflow-miki-cli

MIKI 生态定制维护的 Google Flow 命令行工具，用于为 **MIKI** 桌面端、AI Agent 与本地自动化脚本提供模块化、可插拔的 Google Flow 图像与视频能力。

> **开源声明 / Upstream Attribution**：本项目基于 MIT 协议开源项目 [**ffroliva/gflow-cli**](https://github.com/ffroliva/gflow-cli)（`v0.117.0`，原作者 Flavio Oliva）二次开发与独立维护，与原项目及作者无隶属关系。完整许可与原版权声明保留于 [LICENSE](./LICENSE)。

---

## 核心特性

- **独立命令名**：安装后仅提供 `gflow-miki-cli` 可执行文件，与上游 `gflow` / `gflow-cli` 零冲突。
- **14 种完整画幅比例**：`9:16`、`16:9`、`1:1`、`4:3`、`3:4`、`2:3`、`3:2`、`4:5`、`5:4`、`21:9`、`1:4`、`4:1`、`1:8`、`8:1`。
- **Nano Banana 2.1 / 3 生成控制**：支持 `--thinking-level low|medium|high` 与 Nano Banana 3 的 `--resolution 1k|2k`。
- **2K / 4K / 8K 放大**：支持 `image upscale --scale 2k|4k|8k`（8K 基于 Nano Banana 3 的 2K 源图）。
- **区域识别与局部改图**：新增 `image regions` 与 `image region-edit`（优先直连 `i2i`，自动兜底 Flow 双阶段编辑）。

---

## 安装与升级

推荐使用 [`uv`](https://docs.astral.sh/uv/) 一键安装与升级：

```bash
# 首次安装
uv tool install git+https://github.com/ottomachineee/gflow-miki-cli.git

# 后续升级到最新版
uv tool install --upgrade git+https://github.com/ottomachineee/gflow-miki-cli.git
```

本地开发模式（修改源码立即生效）：

```bash
git clone https://github.com/ottomachineee/gflow-miki-cli.git
uv tool install --editable ./gflow-miki-cli
```

---

## 快速上手

```bash
# 1. 登录 Google Flow 会话
gflow-miki-cli auth login
gflow-miki-cli auth status --json

# 2. 文生图（Nano Banana 3 · 16:9 · 2K · 高思考等级）
gflow-miki-cli image t2i "a cinematic studio portrait" \
  --model nano3 --aspect 16:9 --resolution 2k --thinking-level high --json

# 3. 参考图生图 / 局部改图（支持多张本地参考图自动上传）
gflow-miki-cli image i2i "replace the jacket with a black leather trench coat" \
  --model nano3 --ref ./source.png --aspect 16:9 --resolution 2k --json

# 4. 8K 高清放大
gflow-miki-cli image upscale <media_id> --scale 8k --json
```

---

## 与 MIKI 桌面端集成

MIKI 桌面端严格绑定并探测本机 `gflow-miki-cli`（探测顺序：`MIKI_GFLOW_BIN` → `~/.local/bin/gflow-miki-cli` → `/opt/homebrew/bin/gflow-miki-cli` → `/usr/local/bin/gflow-miki-cli` → `PATH`），绝不误认或回退到其他同名/上游工具。

---

## 致谢与许可（Acknowledgments & License）

- 本项目派生自 [**ffroliva/gflow-cli**](https://github.com/ffroliva/gflow-cli) `v0.117.0`（Copyright (c) 2026 Flavio Oliva），特此致谢。
- 如有与 `gflow-miki-cli` 相关的问题或建议，请提交至 [本仓库 Issues](https://github.com/ottomachineee/gflow-miki-cli/issues)，请勿提交至上游仓库。
- 遵循 [MIT License](./LICENSE)。
