# opencode-delegate

**让你常用的 AI 把任务交给 OpenCode，随时查看进度或接手。**

比如，你可以在 Codex 里说「让 OpenCode 帮我跑测试，把失败原因告诉我」。opencode-delegate 会把任务发给本机的 OpenCode，再把结果带回原来的对话。

[![PyPI](https://img.shields.io/pypi/v/opencode-delegate?label=PyPI)](https://pypi.org/project/opencode-delegate/)
[![npm](https://img.shields.io/npm/v/opencode-delegate)](https://www.npmjs.com/package/opencode-delegate)
[![MIT 许可证](https://img.shields.io/badge/license-MIT-497db5)](LICENSE)
· [English](README.md) · [手动安装](#手动安装) · [验证安装](#验证安装) · [工具列表](#mcp-工具)

## 快速开始

**想让 AI 帮你装？** 复制下面这句话，发给能访问网页、操作你电脑的 AI 助手。只会聊天的助手可以指导你[手动安装](#手动安装)。

```text
请按 README 的 AI 安装指南帮我安装并验证 https://github.com/Upstream17/opencode-delegate
```

登录或选择模型时，请在 OpenCode 里操作。不要把密钥发到聊天框。无需下载源码或单独安装 Skill。验证会使用少量模型额度。

<details>
<summary>AI 安装指南（供助手执行）</summary>

1. 确认操作系统和用户要接入的客户端。检查现有 MCP 配置，包括 Magpie 等管理工具。已有同一服务时复用，避免重复注册。
2. 在运行 MCP 的机器上检查 `opencode --version` 和 `uvx --version`。按下方步骤安装缺少的工具，保留已有模型和其他客户端配置。需要登录、选择模型或授权时请用户操作。
3. 确认 OpenCode 能回答问题。用客户端支持的方式注册本地 `stdio` 服务，命令为 `uvx`，唯一参数为 `opencode-delegate`。不要克隆仓库、从源码安装或重复启动后台服务。
4. 重连 MCP，检查 `oc_run`。按「验证安装」完成一次只读委派，报告实际状态和回复。如果无法调用模型或需要用户重启客户端，说明已完成哪一步和剩余操作。

</details>

![OpenCode 在 README 标签页旁打开测试任务，流光边框和 AI CONTROL 计时器亮起，下方保留模型输入框。](https://raw.githubusercontent.com/Upstream17/opencode-delegate/main/assets/opencode-delegate.gif)

*按 **Alt+T** 即可接手当前会话。画面剪自 OpenCode 实录，标签名和提示词已替换为示例。*

## 手动安装

**已经能用 OpenCode 聊天，且 `uvx --version` 能显示版本号？** 直接跳到[第 3 步](#3-添加到客户端)。

### 1. 安装 OpenCode 并试用

OpenCode 是实际执行任务的程序。请在运行 MCP 服务的电脑上安装它的[命令行版](https://opencode.ai/docs)。

如果已有 npm，打开终端（Windows 可用 PowerShell），依次运行下面两条命令。没有 npm 时，可以先安装 [Node.js LTS](https://nodejs.org/zh-cn/download)，再重新打开终端。

```sh
npm install -g @opencode/cli
opencode
```

在打开的 OpenCode 里输入 `只回复 OK`。如果还没配置模型，先输入 `/connect` [连接模型服务](https://opencode.ai/docs/providers/)，再输入 `/models` 选择模型。

收到回复后就可以关闭 OpenCode。后续由客户端自动启动服务。

### 2. 安装 uv

`uv` 自带 `uvx`。第一次连接时，`uvx` 会自动下载并运行已发布的 opencode-delegate。

**Windows** 用户请在 PowerShell 中运行以下命令。

```powershell
winget install --id=astral-sh.uv -e
```

**macOS 或 Linux** 用户如果已安装 Homebrew，可运行 `brew install uv`。其他情况请按 [uv 官方安装指南](https://docs.astral.sh/uv/getting-started/installation/) 操作。

重新打开终端，运行 `uvx --version`。看到版本号就可以继续。

### 3. 添加到客户端

客户端就是你平时发出任务的应用。**下面三种方式选一种即可。** 如果已用 Magpie 统一管理 MCP，只在 Magpie 里添加一次。

**Codex CLI** 用户在终端运行以下命令即可添加服务。

```sh
codex mcp add opencode_delegate -- uvx opencode-delegate
```

**使用图形界面时**，在 MCP 设置里新增本地服务，按下表填写并保存。

| 设置项 | 填写内容 |
|---|---|
| 名称 | `opencode_delegate` |
| 类型 | `stdio`（标准输入输出） |
| 命令 | `uvx` |
| 参数 | `opencode-delegate`（只填这一个） |

<details>
<summary>直接编辑配置文件（JSON 或 Codex TOML）</summary>

使用 `mcpServers` 的客户端可参考下面的 JSON。已有配置时，只把 `opencode_delegate` 这一项加到现有的 `mcpServers` 中。

```json
{
  "mcpServers": {
    "opencode_delegate": {
      "command": "uvx",
      "args": ["opencode-delegate"]
    }
  }
}
```

Codex 用户可将以下内容添加到 `~/.codex/config.toml`。如果已有同名配置，请更新原条目。

```toml
[mcp_servers.opencode_delegate]
command = "uvx"
args = ["opencode-delegate"]
```

</details>

## 验证安装

重新连接 MCP 或重启客户端，确认工具列表中有 `oc_run`。然后打开一个项目，把下面这段话发到**平时使用的 AI 聊天框**。测试会使用模型额度。

```text
请用 opencode-delegate 委派 OpenCode，让它只回复「委派成功」，不读写文件、不调用工具。等任务结束后，告诉我任务状态和它的原文。
```

看到 `completed` 和「委派成功」，就说明客户端能通过 MCP 调用 OpenCode 并取回结果。

| 遇到的情况 | 怎么办 |
|---|---|
| 运行 `uvx opencode-delegate` 后终端一直空白 | 服务正在等待客户端发送请求。这条命令本身不会注册服务。按 Ctrl+C 退出，再按[第 3 步](#3-添加到客户端)添加。 |
| 终端能运行 `uvx`，客户端却找不到它 | 完全退出并重开客户端。仍找不到时，用 Windows 的 `where.exe uvx` 或 macOS、Linux 的 `command -v uvx` 查出完整路径，填入「命令」栏。 |
| 能看到 `oc_run`，但没收到回复 | 回到第 1 步，确认 OpenCode 自己能回答问题。若客户端已收到任务编号，先查任务状态，避免重复派单。 |
| 没弹出终端窗口 | Windows 默认显示窗口，macOS 和 Linux 默认在后台运行。查看[平台支持](#平台支持)。 |

## 为什么要委派？

- **分开使用模型额度。** 主智能体负责设计和审阅，重复执行的工作使用你已在 OpenCode 配好的模型，消耗对应服务商的额度。
- **一个终端看多个任务。** 同一工作区复用一个窗口，每个打开的任务都有独立标签页。切换标签就能查看进度。
- **安装轻便。** Python 服务只用标准库。MCP 客户端通过标准输入输出（stdio）启动和连接服务，无需另开 MCP 端口或安装管理面板。

## 工作原理

```mermaid
flowchart LR
    A["Agent"] <-->|stdio| M["opencode-delegate"]
    M <-->|CLI| S["OpenCode service"]
    S <--> T["OpenCode TUI"]
    M -.->|oc_watch| T
    U["你"] -->|Alt+T| T
```

主智能体通过 `oc_run` 发送任务说明。服务在新的 OpenCode 会话中启动任务，返回启动回执。任务独立于终端窗口运行，主智能体可以等待结果，也可以先做其他工作，稍后再查询。

### 在终端里接手任务

| 界面提示 | 你可以做什么 |
|---|---|
| 工作区窗口中出现新标签页 | 切换标签查看不同任务。每个标签有独立对话，同一目录下的任务共享文件。 |
| 流光边框和 **AI CONTROL** 计时器 | 确认当前标签页正由 AI 控制，查看本轮已运行多久。 |
| **STOP & TAKE OVER** 按钮 | 点击按钮或按 **Alt+T** 请求中断当前轮次。收到中断确认后再输入指令。若提示未确认，请先检查会话是否仍在运行。升级后请重新打开旧窗口。 |

接手后，主智能体会收到 `human_takeover` 状态，应等你明确要求后再恢复委派。仅关闭窗口时，后台任务会继续运行。用 `oc_watch` 可以回到对应标签页。

### 还可以试试

- **定位测试失败原因。** “委派 OpenCode 把失败的测试再跑一次，返回执行命令、退出码和第一条失败的断言。保持文件不变。”
- **落实小范围修复。** “把刚才确定的解析器修复方案交给 OpenCode。只改解析器和对应测试，运行相关测试后把 diff 给我审阅。”

## 平台支持

| 平台 | 默认行为 | 如何查看任务 |
|---|---|---|
| Windows 10/11 | 打开 TUI | 自动打开或复用工作区窗口。已在 OpenCode 2.0.26 上验证。 |
| macOS | 后台运行 | 实验性支持。设置 `watch: true`，需要 Terminal.app、iTerm2、Kitty 或 WezTerm 等终端。 |
| Linux | 后台运行 | 实验性支持。在图形桌面下设置 `watch: true`，需要 Kitty、GNOME Terminal 等受支持的终端。 |

单个任务可用 `watch: false` 关闭自动显示。如果任务已受理但标签页没打开，用原任务名重试 `oc_watch`。换名重新调用 `oc_run` 会重复执行任务。

## MCP 工具

常用流程是 `oc_run` → `oc_wait` → `oc_result`。**`accepted: true` 只表示启动成功。** 验收时还要检查最终状态、代码改动和测试输出。

| 工具 | 使用场景 |
|---|---|
| `oc_run` | 提供唯一任务名、工作区绝对路径和任务说明，启动新会话。 |
| `oc_inspect` | 查状态（`status`）、列任务（`tasks`）或会话（`sessions`）、查消息、工具和文件变化，导出会话或报告。 |
| `oc_wait` | 等待任务结束，或传入 `after_revision` 等待进度变化。 |
| `oc_result` | 读取最终状态和有长度限制的回复。 |
| `oc_continue` | 任务完成后，在原会话中追问或要求修改。 |
| `oc_recover` | 确认执行进程已退出、会话已空闲后，恢复异常中断的任务。 |
| `oc_watch` | 打开工作区窗口，或切换到指定任务的标签页。 |
| `oc_unwatch` | 关闭整个工作区窗口，包括其中的其他标签页。 |

<details>
<summary>调用示例、等待超时与任务恢复</summary>

```text
oc_run    {"task":"readme-check","workspace":"C:/work/demo","prompt":"Read README.md and quote its test command. Do not edit files.","watch":true}
oc_wait   {"task":"readme-check"}
oc_result {"task":"readme-check"}
```

将示例路径换成本机工作区的绝对路径。查看即时状态时，用任务名和 `action: "status"` 调用 `oc_inspect`。把返回的 `revision` 作为 `after_revision` 传给 `oc_wait`，默认最多等 30 秒查看进度变化。等待任务结束默认最多等 3,600 秒。客户端的超时应长于等待时间。等待超时后，任务仍会继续运行。

遇到 `needs_review` 时先查看事件，恢复前确认原会话已空闲。遇到 `human_takeover` 时，等用户明确交回控制权。详见[运维参考](references/operations.md)和[委派指南](SKILL.md)。

</details>

## 结果、排查与本地报告

`oc_wait` 可在任务结束时直接返回 `result`，无需重复调用 `oc_result`。`oc_result` 读取 `status`，`oc_wait` 读取 `status.state` 和可选的 `result.status`，`oc_inspect` 的状态快照读取 `state`。最终回复最多 20,000 个字符，截断时标记 `text_truncated`。进一步排查用 `oc_inspect`。

```text
oc_wait    {"task":"fix","include_result":true}
oc_inspect {"action":"tasks","tasks":["fix","tests"]}
oc_inspect {"action":"changes","task":"fix"}
oc_inspect {"action":"messages","task":"fix","role":"assistant","limit":5}
oc_inspect {"action":"tools","task":"fix","call_id":"call_1","include_output":true}
oc_inspect {"action":"report","task":"fix"}
```

`workspace` 可以是已有 Git 工作树。同一目录中的子代理共享文件。工具不会创建、合并或删除分支。Git 反馈比较每轮执行前后的仓库状态，最多列出 500 个路径，无法确定并发修改的作者。无 Git 或采样失败时可能没有变化数据。

`messages`、`tools`、`export` 和 `report` 可用 `session_id` 替代 `task`。消息和工具支持 `query`、`turn`、`offset`、`limit`。用 `char_offset` 分段读取长字段和原始 JSON。工具输出默认隐藏。关闭 TUI 后可用 `oc_watch` 重开仍然存在的会话。

只有 `report` 写入本地 Markdown，默认按顺序导出全部可见的派单指令、追问和回复（`conversation`）。只需要最后一条助手回复时，指定 `"mode":"answer"`。主代理可将 `report_path` 作为本地链接发给用户，也可展示路径。文件保存在状态目录的 `reports/`，不会自动过期或覆盖。报告不含内部推理和工具记录，常见凭据会尝试脱敏，分享前仍应人工检查。原始会话被删除后无法保证重新导出。

## 存储和卸载

```bash
uvx --from opencode-delegate opencode-delegate-admin storage
uvx --from opencode-delegate opencode-delegate-admin reports
uvx --from opencode-delegate opencode-delegate-admin cleanup --dry-run
uvx --from opencode-delegate opencode-delegate-admin purge --dry-run
```

安装 Python 包后可直接用 `opencode-delegate-admin`，npm 用户可用 `npx -y opencode-delegate admin storage` 等。请使用与 MCP 相同的状态目录及环境变量。

派单确认后释放临时提示词和回执。MCP 成功验证后保留任务摘要、用量和有长度限制的回复，释放原始事件和空日志。异常保留诊断。原生会话只能还原 OpenCode 保存的内容，无法重建全部进程事件。没有定时删除。

`storage` 统计用量，`reports` 打开报告目录。`cleanup` 清除可识别的已验证任务临时文件及旧日志，去掉 `--dry-run` 才执行。`purge --yes` 还会删除非活跃任务记录及诊断，无法再用任务名查询。只有加上 `--include-reports` 才清除生成的报告。活跃任务、可能仍在运行的服务会话、未识别文件和部分协调锁会保留。卸载程序或移除 MCP 配置不会删除本地数据，请在卸载前按需管理。以上命令不会清除 OpenCode 数据库或工作树。

## 升级到 0.5.0

更新后请重新连接 MCP 并重新打开托管窗口。

- 从 0.4.x 升级的脚本请读取 `oc_result.status`。已移除重复的 `state` 和未使用的 `acceptance`。若需查看保留的日志路径，用 `oc_inspect` 查询 `status`。
- 任务完成后，通过 `oc_continue` 在原会话追问。按 Alt+T 接管后，等用户明确交回控制权并确认会话空闲，检查状态后再用 `oc_recover` 恢复。
- 用任务名调用 `oc_inspect` 的 `report` 操作，可导出标注调用方的 Markdown 对话。已有报告的链接保持不变。

## 其他安装方式

<details>
<summary>备选：通过 npm / npx 安装（需要 Node.js 16+ 和 Python 3.9+）</summary>

启动器会自动查找本机已安装的 Python。

```bash
npm install -g opencode-delegate
```

全局安装后在 `mcpServers` 中配置 `{ "command": "opencode-delegate", "args": [] }`。也可跳过全局安装，使用下面的配置。

```json
{ "command": "npx", "args": ["-y", "opencode-delegate"] }
```

</details>

<details>
<summary>其他客户端与 Windows 启动问题</summary>

如需跳过启动时的环境准备，可先运行一次 `uv tool install opencode-delegate`，再将客户端命令设为 `opencode-delegate`，参数留空。Windows 客户端或启动器仍可能弹出控制台。

Zed 在设置中使用 `context_servers`，里面的 `command` 和 `args` 同上。
各客户端的设置位置不同，请使用其官方 MCP 配置格式。

若 Windows 客户端找不到全局命令，先重启客户端，让它读取更新后的 PATH。
若客户端不能直接执行 npm 的 `.cmd` 启动脚本，可执行 `npm root -g` 找到安装目录，
改用 `node.exe` 启动 `<npm全局目录>/opencode-delegate/bin/opencode-delegate.js`。
这只是部分 Windows 客户端需要的兼容方式，并非默认安装步骤。
</details>

## 高级配置

<details>
<summary>模型选择、环境变量和后台服务管理</summary>

新任务按优先级选择模型，依次为 `oc_run.model` → `OC_DELEGATE_MODEL` → 工作区的 OpenCode 默认模型 → OpenCode 自行选择。查看返回值 `model_source` 可确认来源。已指定模型的任务在返工或恢复时沿用原模型。导出记录里的模型信息缺失或不一致时，需要人工复核。

| 变量 | 默认值 | 含义 |
|---|---|---|
| `OC_DELEGATE_STATE` | `$CODEX_HOME/opencode-delegate/state` → 已有的 `~/.codex/opencode-delegate/state` → `~/.opencode-delegate/state` | 任务记录和日志。 |
| `OC_DELEGATE_MODEL` | 未设置 | 为新任务指定默认模型。 |
| `OC_DELEGATE_LABEL` | 自动识别 | 覆盖自动识别的会话标题前缀和报告中的调用方名称。 |
| `OC_DELEGATE_WATCH` | Windows 为 `1`，其他平台为 `0` | 是否默认打开终端窗口。 |
| `OC_DELEGATE_TERMINAL` | 自动识别 | 在 macOS 或 Linux 上指定终端程序。 |
| `OC_DELEGATE_SESSION_WAIT` | `20` | 等待 viewer 就绪的秒数（上限 60）。 |
| `OC_DELEGATE_OPENCODE` | 自动探测 | 覆盖 OpenCode 可执行文件路径。 |
| `OC_DELEGATE_PYTHON` | 自动探测 | npm 启动器使用的 Python 3.9+ 解释器。探针也会使用。 |
| `OC_DELEGATE_SERVER` | 本目录 | 仅供 `mcp_probe.py` 覆盖服务脚本路径。 |
| `OC_DELEGATE_TIMEOUT` | `0` | 轮次的总时限（秒）。`0` 表示不设上限。 |
| `OC_DELEGATE_STALL_TIMEOUT` | `180` | 无任何输出**且**无 CPU 活动多少秒后判定为 `stalled` 并终止。 |

只有长时间没有输出、进程树也停止消耗 CPU 时，才会触发卡死检测。长时间休眠或限速下载时可调高 `OC_DELEGATE_STALL_TIMEOUT`。触发卡死检测或达到总时限时，`termination` 分别记录为 `stalled` 或 `timeout`。

配置 `service.disabled=true` 时，工具优先复用现有服务。只有工具自行启动的服务，在进程身份和地址仍匹配、相关任务和托管窗口都已结束时，才会被自动停止。

新会话根据 MCP 握手中的客户端名称自动生成 `codex:`、`agy:`、`dsh:`、`mmc:`、`cc:` 等标题前缀。完整品牌名允许包含分隔符和前后缀，简称按独立词匹配。ZCode、Kimi Code 和 Hermes Agent 分别使用 `zcode:`、`kimi:` 和 `hermes:`。未知名称或同时匹配多个客户端时使用 `agent:`，只有缺少名称时才参考宿主环境变量。按任务导出时，通过回复 ID 匹配每轮派单并标注调用方。其余提问、缺少记录的旧会话和仅凭会话 ID 的导出使用 `User`。署名仅用于阅读，不能用于身份认证。

在终端中运行下方命令可查询共享服务。管理命令也支持 `start` 和 `stop`。停止服务前，请先等任务结束并关闭相关窗口。

```bash
uvx --from opencode-delegate opencode-delegate-admin service status
```

</details>

## 权限与费用

- OpenCode 使用本机授予它的权限执行任务。涉及敏感改动时，建议使用独立工作区，避免多个任务同时修改同一文件。
- 子智能体单独接收任务说明。配置的模型服务商可能收到任务内容，并按其规则计费。
- 任务记录和日志以明文 JSON、JSONL 保存在本机。请勿在提示词中填写密钥。状态为 `completed` 时仍需审阅改动和测试输出。
- 终端插件仅通过子进程环境加载，保留 OpenCode 全局配置。

## 开发与测试

<details>
<summary>源码安装与可选 skill（开发者）</summary>

```bash
git clone https://github.com/Upstream17/opencode-delegate.git
```

把客户端 `command` 设为 Python 解释器，`args` 设为检出目录中 `mcp_server.py` 的绝对路径。
Windows TOML 路径使用单引号字面量字符串，避免反斜杠转义错误。

支持 skill 目录的智能体还可以把仓库放入自己的 skill 根目录。MCP 与 skill 可分别使用。
状态、日志保存在用户目录中，安装目录无需写入。环境变量见后文。
</details>

主要入口包括 [MCP 服务](mcp_server.py)、[任务执行器](scripts/delegate.py)、[任务调度](scripts/runtime.py)、[窗口管理](scripts/viewer.py)和 [TUI 插件](bridge/tui.ts)。离线测试使用模拟的 OpenCode 程序、Git 和 Node.js 24。

```bash
python -B -m unittest discover -s tests -v
npm test
```

检查 npm 发布包时，运行 `npm pack --ignore-scripts`，再将生成的压缩包路径作为参数传给 `python -B tests/verify_package.py`。

## 许可证

[MIT](LICENSE)
