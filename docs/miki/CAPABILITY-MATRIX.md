# MIKI × Google Flow 能力矩阵与 CLI 契约

> 观测时间：2026-12-11。账号：已登录 Google Flow 账号（脱敏示例）。
> 非官方通道：gflow-cli（fork 位于 `~/Desktop/gflow-miki`），Google 条款与账号风控由使用者承担。

## 1. 浏览器实测能力

### 模型与参数

| 模型 | 参考图上限 | 1K/2K | Thinking | 8K 输出 |
|---|---|---|---|---|
| Nano Banana 2.1（`nano2`） | 10 | 无 | Low/Medium/High | 不支持 |
| Nano Banana 3（`nano3`） | 14 | 1K/2K | Low/Medium/High | 支持（下载/放大） |
| Nano Banana 2 Lite | 3 | — | — | 不接 |

- 张数：1–4。
- 比例：14 种，Flow 下拉顺序与 wire 编码：

| 比例 | 名称 | wire 枚举 | entry[4] 编码 |
|---|---|---|---|
| 8:1 | Wide banner | `IMAGE_ASPECT_RATIO_LANDSCAPE_EIGHT_ONE` | 14 |
| 4:1 | Panoramic | `IMAGE_ASPECT_RATIO_LANDSCAPE_FOUR_ONE` | 12 |
| 21:9 | Cinematic | `IMAGE_ASPECT_RATIO_ULTRAWIDE` | 10 |
| 16:9 | Widescreen | `IMAGE_ASPECT_RATIO_LANDSCAPE` | 3 |
| 3:2 | Photo | `IMAGE_ASPECT_RATIO_LANDSCAPE_THREE_TWO` | 7 |
| 4:3 | TV | `IMAGE_ASPECT_RATIO_LANDSCAPE_FOUR_THREE` | 5 |
| 5:4 | Print | `IMAGE_ASPECT_RATIO_LANDSCAPE_FIVE_FOUR` | 9 |
| 1:8 | Skyscraper | `IMAGE_ASPECT_RATIO_PORTRAIT_ONE_EIGHT` | 13 |
| 1:4 | Tall banner | `IMAGE_ASPECT_RATIO_PORTRAIT_ONE_FOUR` | 11 |
| 9:16 | Stories | `IMAGE_ASPECT_RATIO_PORTRAIT` | 2 |
| 2:3 | Poster | `IMAGE_ASPECT_RATIO_PORTRAIT_TWO_THREE` | 6 |
| 3:4 | Portrait | `IMAGE_ASPECT_RATIO_PORTRAIT_THREE_FOUR` | 4 |
| 4:5 | Social | `IMAGE_ASPECT_RATIO_PORTRAIT_FOUR_FIVE` | 8 |
| 1:1 | Profile | `IMAGE_ASPECT_RATIO_SQUARE` | 1 |

- 下载/放大菜单（普通 1K 图）：1K 原图 / 2K Upscaled / 4K Upscaled；Nano Banana 3 的 2K 图会出现 8K（实测用户下载 `10880×6120`、25.2 MB）。
- 2K 生成实测：`2720×1530`（16:9，nano3，`--resolution 2k`，走 UI 设置）。
- 1K 生成实测：`1344×756`；默认直连 16:9：`1376×768`。

### 区域修改（图片详情页）

1. `https://flow.google.com/project/<projectId>/edit/<mediaId>`
2. 点 `button[aria-label="Select"]`，Flow 自动分割物体（"Finding segments"，5–15 秒）。
3. 区域是 `button.segment-box[aria-label="<物体名>"]`，有包围盒；选中态 class 含 `is-selected`。
4. 点区域出现浮层：
   - 输入：`div.ProseMirror[contenteditable=true][aria-label^="Describe changes"]`
   - 操作：Edit / Extract / Color / Remove
5. 先点 `button[aria-label="Start generation"]` **暂存**，再点 `Apply 1 change` 才真正提交。
6. 提交是 `ogiZ0b`，body 引用源图 media id，prompt 形如 `"Red cube: make this cube glossy blue glass"`（区域标签作前缀）。

## 2. gflow fork 当前命令面

```bash
# 状态 / 目录
gflow --version
gflow auth status --json
gflow models --json

# 生图（14 比例已补齐）
gflow image t2i "prompt" \
  --model nano2|nano3 \
  --aspect 9:16|16:9|1:1|4:3|3:4|2:3|3:2|4:5|5:4|21:9|1:4|4:1|1:8|8:1 \
  -n 1..4 \
  [--resolution 1k|2k] \
  [--thinking-level low|medium|high] \
  --project <id> --json --out <dir>

# 图生图
gflow image i2i "prompt" --ref <path|uuid> ... [同上参数]

# 放大（8K 仅 nano3；Flow 不提供时明确报错）
gflow image upscale <mediaId> --scale 2k|4k|8k --project <id> --json --out <dir>

# 区域（区域标签来自 Flow 自动分割）
gflow image regions <mediaId> --project <id> --json
gflow image region-edit <mediaId> --region "<label>" --prompt "<prompt>" \
  [--route auto|direct|ui] --project <id> --json --out <dir>
```

`--resolution` 只允许 `nano3`（请求模型在 `GenerateImageRequest.__post_init__` 里拒绝其它模型）；传了会强制走 UI 设置，不传走直连。

8K 实测：Nano Banana 3 的 2K 源图（`60476a12-...`）经 `image upscale --scale 8k` 得到 **10880×6120 / 16.7 MB**；1K 源图的下载菜单没有 8K。
区域实测：`image regions` 返回 8 个区域；`region-edit --route direct` 真实生成 1376×768；MIKI IPC 端到端也已验证区域修改 → 2K 放大 → 入库。

## 3. MIKI 节点契约（渲染层只做可视化）

```ts
type FlowRunRequest = {
  mode: 't2i' | 'i2i' | 'upscale' | 'regions' | 'regionEdit';
  projectId?: string;   // 默认 Flow 项目 UUID
  prompt?: string;
  model?: 'nano2' | 'nano3';
  aspect?: string;
  count?: number;
  resolution?: '1k' | '2k';
  thinkingLevel?: 'low' | 'medium' | 'high';
  outputScale?: '1k' | '2k' | '4k' | '8k';
  refs?: string[];
  mediaId?: string;
  region?: string;
};
type FlowRunResult = {
  runId: string;
  mode: string;
  images: Array<{ mediaName: string; localPath: string; width?: number; height?: number }>;
  regions?: Array<{ label: string; bbox: number[] }>;
  raw?: unknown;
};
```

## 4. 风险与运维

- **非官方接口**：Flow 改版会导致 gflow 选择器/枚举漂移；错误要原样展示，不自动重试提交流程。
- **Profile 锁**：同一时间只能有一个 gflow-miki-cli/Chrome 使用当前账号的浏览器 Profile；MIKI 服务层必须串行化。
- **会话轮换**：同时用副本 profile 跑 Playwright 会导致 Google 轮换 cookie，可能把主 profile 踢到公共页（实测 8K 放大时出现 `/about`）。出现时用 `gflow auth login --browser chrome` 重新登录一次，不要反复重试。
- **额度**：图片不扣 Flow credits，走每日图片配额；视频才扣 credits。8K/4K 放大是否扣费未完全测清，批量前先在浏览器确认。
- **区域标签**：Flow 的自动分割标签是模型生成、随图和语言变化；CLI 支持按标签，找不到时应输出 `regions` 列表让用户选，不要猜。
