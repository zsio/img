# img · 多模型图片 CLI 与 Agent Skill

Skill 默认用 GPT Image 生图、参考图创作和整图改风格。用户点名 Banana 时使用 Banana。只改图中一处（例如只换招牌文字）也优先用 Banana，用户明确指定的模型始终优先。Skill 会显式传入选好的模型。直接使用 CLI 时，省略 `-m` 不会根据提示词判断局部修改。

使用 OpenAI GPT Image 或 Google Cloud Nano Banana 3生成和编辑 PNG，也可以接入兼容的团队图片网关。个人直连无需部署服务端。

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

如果提交超时，先运行 `img usage`，请管理员核账，避免重复扣费。

## 个人直连

使用 `img login --mode openai` 或 `img login --mode google --project PROJECT_ID`，后续每个命令都要附上对应的 --mode。直连模型列表仅为本地目录，账号可用性需另行验证。可在无密钥情况下预演。

```sh
img generate --mode openai -p "晚霞" -o sunset.png --dry-run
img generate --mode google -m gemini-nano-banana-3 -p "日出" -o dawn.png --dry-run
```

## 卸载

使用 `npx skills remove img -a codex -g` 卸载全局 Skill。若另装了独立 CLI，核对路径后移除 ~/.local/share/img-cli/0.1.0 及 macOS/Linux 下的 ~/.local/bin/img 符号链接。单独管理 ~/.config/img 内的凭证。

## 限制和验证

- 输入为 PNG，底图和参考图合计最多三张，可重复使用 `--ref`。输出必须是新路径。
- Google 按 1K 和长宽比请求，单次一张。当前 Google 适配器不接受 mask 或 quality。OpenAI 支持同尺寸 alpha 蒙版和最多两张输出。
- 真实请求会向所选服务上传提示词和输入图片，可能计费。登录信息以明文保存在当前用户的配置目录，请勿分享。
- 0.1.0 已在 macOS 使用模拟上游验证。团队模式省略模型时已实测通过 GPT Image Flare 生成 PNG。Google 团队生图本次返回 502，计费待核对。真实直连、改图及 Windows 安装尚未实测。
- 开发时修改 `cli/img.py` 后运行 `python3 scripts/sync_skill.py` 同步 Skill，运行 `python3 scripts/sync_skill.py --check` 核对两份代码。
