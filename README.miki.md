# gflow-miki-cli

MIKI 定制维护的 Google Flow CLI（基于 MIT 协议的 [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli) `v0.117.0` 扩展）。

## 安装与升级

```bash
# 首次安装
uv tool install git+https://github.com/ottomachineee/gflow-miki-cli.git

# 后续一键升级
uv tool install --upgrade git+https://github.com/ottomachineee/gflow-miki-cli.git
```

本地开发模式安装（修改源码立即生效）：

```bash
uv tool install --editable /path/to/gflow-miki-cli
```

安装完成后提供独立命令 **`gflow-miki-cli`**（不与上游 `gflow` 冲突），MIKI 桌面端严格绑定并调用该命令。

## 相对上游的主要增强

1. **14 种完整画幅比例**：`9:16`、`16:9`、`1:1`、`4:3`、`3:4`、`2:3`、`3:2`、`4:5`、`5:4`、`21:9`、`1:4`、`4:1`、`1:8`、`8:1`
2. **Nano Banana 3 源分辨率开关**：支持 `--resolution 1k|2k`
3. **8K 高清放大**：支持 `gflow-miki-cli image upscale --scale 8k`（基于 Nano Banana 3 的 2K 源图）
4. **区域检测与局部改图**：新增 `image regions` 与 `image region-edit`（`direct i2i` 优先 + Flow 双阶段编辑兜底）

## 许可协议

遵循原项目 [MIT License](./LICENSE)，保留原版权声明 `Copyright (c) 2026 Flavio Oliva (ffroliva)`。
