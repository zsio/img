# img · 多模型图片 CLI 与 Agent Skill

Skill 默认用 GPT Image 生图、参考图创作和整图改风格。用户点名 Banana 时使用 Banana。只改图中一处（例如只换招牌文字）也优先用 Banana，用户明确指定的模型始终优先。Skill 会显式传入选好的模型。直接使用 CLI 时，省略 `-m` 不会根据提示词判断局部修改。

使用 OpenAI GPT Image 或 Google Cloud Nano Banana 3 生成和编辑图片，也可以接入兼容的团队图片网关。个人直连无需部署服务端。

生成和改图时可省略 `-m`。团队模式会从获准的渠道中优先选择 GPT Image Flare，其次是其他 GPT 图片模型。只有 Google 可用时使用 Google。指定 `-m` 或直连模式时尊重原选择，失败后不自动切换。离线预演不联网查询授权。

## 用 npx skills 安装

准备 Node.js（含 npx）和 [uv](https://docs.astral.sh/uv/)。在终端执行以下命令，按提示选择 Agent。

```sh
npx skills add zsio/img -g
```

只安装到 Codex 可用 `npx skills add zsio/img --skill img -a codex -g`。去掉 `-g` 仅安装到当前项目。新开会话后输入「用 $img 检查配置，先不生图」。安装后无需保留源码仓库。

Skill 自带客户端。首次运行时 uv 会下载所需的 Python 环境和依赖。无需额外安装全局 img 命令。以下命令可在 macOS / Linux 终端验证全局安装，并为当前终端定义临时的 img 命令。

```sh
img() { uv run --no-project --script "$HOME/.agents/skills/img/scripts/img.py" "$@"; }
img doctor --json
```

Windows PowerShell 可使用 `uv run --no-project --script "$HOME/.agents/skills/img/scripts/img.py" doctor --json`，后续将 img 替换为该命令中 doctor 前的部分。

## 可选安装独立 CLI

需要长期在终端直接输入 img 时，克隆此仓库后在项目根目录运行 `python3 install.py`（Python 3.11+）。该命令只安装独立 CLI，不改动 Skill。若终端找不到 img，macOS / Linux 可先执行 `export PATH="$HOME/.local/bin:$PATH"`。Windows 可用 `py -3.12 install.py`，然后按提示把 Scripts 目录加入用户 PATH。

## 团队使用

本仓库只包含客户端。团队网关和管理控制台需要管理员另行提供。

向管理员领取网关根地址和个人平台 Key。在自己的终端中运行下列命令，将示例地址换成管理员提供的地址。密钥仅在隐藏提示中输入，勿发送到聊天中。凭证保存在当前用户的 ~/.config/img/team.json 明文文件。Windows 请使用仅本人可访问的用户目录。

```sh
img login --gateway https://img.example.com
img doctor
img models
img quota
```

默认优先使用 GPT Image。要固定模型，可加 `-m 模型别名`。先预演，确认后去掉 `--dry-run` 生成第一张图，再用它预演改图。实际调用可能计费。

```sh
img generate -p "海边灯塔" -o lighthouse.png --dry-run
img edit lighthouse.png -p "把天空换成晚霞" -o dusk.png --dry-run
```

团队请求成功后查看输出中的 `billing` 或运行 `img usage --json`。费用单位为微美元（100 万微美元等于 1 美元）。`usage` 按返回的分项 Token 和标准价计算，`estimate` 为估算，`legacy` 为历史估算，`reserved` 为预占。实际扣费以上游账单为准。

如果提交超时，先运行 `img usage`，请管理员核账，避免重复扣费。

## 个人直连

使用 `img login --mode openai` 或 `img login --mode google --project PROJECT_ID`，后续每个命令都要附上对应的 --mode。直连模型列表仅为本地目录，账号可用性需另行验证。可在无密钥情况下预演。

```sh
img generate --mode openai -p "晚霞" -o sunset.png --dry-run
img generate --mode google -m gemini-nano-banana-3 -p "日出" -o dawn.png --dry-run
```

## 原生图片能力

输出文件扩展名决定请求格式。以下命令只做本地预演。个人直连省略模型时默认 GPT Image 2.6 Flare。团队模式去掉 `--mode`，用 `-m` 指定 `img models` 返回的授权别名。各账号的 GIF、SVG 和模型权限可能不同。

| 模型 | 输出与操作 |
|---|---|
| GPT Image 2.6 Flare 和 Sunburst | PNG、JPEG、WebP、动态 GIF、SVG、复杂度、标注与透明蒙版 |
| GPT Image 2.5 Flare 和 Sunburst | PNG、JPEG、WebP、标注与透明蒙版 |
| Nano Banana 3 | PNG、JPEG、分层 SVG、黑白蒙版、放大、分层、14 种比例、1K 至 8K 分辨率 |

```sh
img generate --mode openai -p "橙色纸船随波起伏，首尾衔接" --size 1024x1024 --frame-count 6 --frame-duration-ms 160 -o boat.gif --dry-run
img generate --mode openai -p "极简灯塔标志" --complexity high -o logo.svg --dry-run
img generate --mode openai -p "透明底松树" --background transparent --quality xhigh --output-compression 90 -o tree.webp --dry-run
img edit base.png --mode openai --markup notes.png -p "按标注移动招牌" -o marked.png --dry-run
img edit base.png --mode google --binary-mask region.png -p "只把招牌改成红色" -o sign.png --dry-run
img edit base.png --mode google --task upscale --resolution 2K -o large.png --dry-run
img edit base.png --mode google --task layers -n 3 --thinking high -p "背景、树和小船各一层" -o layer.png --dry-run
img generate --mode google --aspect-ratio 16:9 --resolution 2K -p "旅行海报" -o poster.svg --dry-run
```

- GIF 支持 2–16 帧，每帧 20–2000 毫秒，默认 9 帧、200 毫秒。用 `img edit` 加静态底图可以生成动图。帧数与尺寸受模型总像素限制。
- 提供蒙版或标注时请用同尺寸 PNG。GPT 的 `--mask` 透明处修改，`--markup` 是透明标注层。Banana 的 `--binary-mask` 白色修改、黑色保留，底图必须不透明，最高 2K。分层结果按编号保存，实际张数和对齐效果需验图。SVG 可能含嵌入位图，请作为不受信任的文件处理。
- `--size` 接受 `auto` 或像素尺寸，团队需先授权此尺寸。GPT 支持 `-n 1` 到 `-n 10`，质量可选 low、medium、high、xhigh、max、auto。重复 `--ref` 添加图片，含底图最多 GPT 16 张、Banana 14 张。PNG、JPEG、WebP 均可用作普通输入。团队请求体最多 3 MiB，上游 JSON 最多 48 MiB（含 Base64，旧版网关为 7 MiB），多图、高清图和动画易超限。超限可能已经产生费用。
- 个人高级用法可通过 `img native generate --mode openai --body request.json -o response.json --dry-run` 传入官方请求体。GPT 支持 generate 和 edit，需在 JSON 中写明模型。Google 使用 generateContent 或 streamGenerateContent。流式输出使用 .sse，普通输出使用 .json，保留完整响应，含多轮编辑 ID、图片数据或思考签名等上游返回字段。文件中不要写密钥。预演不验证供应商全部字段。网络中断后响应文件可能不完整。团队网关不接收原生 JSON 透传。

详见 [OpenAI 图片指南](https://developers.openai.com/api/docs/guides/image-generation) 与 [Google Nano Banana 3 指南](https://docs.cloud.google.com/gemini/platform/models/guides/gemini-nano-banana-3)。

## 卸载

使用 `npx skills remove img -a codex -g` 卸载全局 Skill。若另装了独立 CLI，核对路径后移除 ~/.local/share/img-cli/0.1.0 及 macOS/Linux 下的 ~/.local/bin/img 符号链接。单独管理 ~/.config/img 内的凭证。

## 限制和验证

- 真实请求会向所选服务上传提示词和输入图片，可能计费。登录信息以明文保存在当前用户的配置目录，请勿分享。
- 0.1.0 已在 macOS 使用模拟上游验证。团队模式下，GPT Image 2.5 Flare、GPT Image 2.6 Flare 和 Google Nano Banana 3 均已通过真实生图验证，各生成一张 1024×1024 PNG。超过旧版 7 MiB 响应上限的场景使用模拟上游验证。真实直连、改图及 Windows 安装尚未实测。
- 开发时修改 `cli/img.py` 后运行 `python3 scripts/sync_skill.py` 同步 Skill，运行 `python3 scripts/sync_skill.py --check` 核对两份代码。
