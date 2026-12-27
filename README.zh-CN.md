# opencode-delegate

**把任务交给 OpenCode，看得见执行，随时能接手。**

通过 MCP，让主智能体把跑测试、改代码等工作交给本机的 [OpenCode](https://opencode.ai)。主智能体负责制定方案和审阅结果，你可以在终端里查看进度，随时接手。

[![PyPI](https://img.shields.io/pypi/v/opencode-delegate?label=PyPI)](https://pypi.org/project/opencode-delegate/)
[![npm](https://img.shields.io/npm/v/opencode-delegate)](https://www.npmjs.com/package/opencode-delegate)
[![MIT 许可证](https://img.shields.io/badge/license-MIT-497db5)](LICENSE)
· [English](README.md) · [快速开始](#快速开始) · [工具列表](#mcp-工具)

![OpenCode 在 README 标签页旁打开测试任务，流光边框和 AI CONTROL 计时器亮起，下方保留模型输入框。](https://raw.githubusercontent.com/Upstream17/opencode-delegate/main/assets/opencode-delegate.gif)

*按 **Alt+T** 即可接手当前会话。画面剪自 OpenCode 实录，标签名和提示词已替换为示例。*

## 为什么要委派？

- **分开使用模型额度。** 主智能体负责设计和审阅，重复执行的工作使用你已在 OpenCode 配好的模型，消耗对应服务商的额度。
- **一个终端看多个任务。** 同一工作区复用一个窗口，每个打开的任务都有独立标签页。切换标签就能查看进度。
- **安装轻便。** Python 服务只用标准库。MCP 客户端通过标准输入输出（stdio）启动和连接服务，无需另开 MCP 端口或安装管理面板。

## 升级到 0.5.0

`uvx` 和 `npx` 默认使用已发布的包。若要在发包前运行仓库中的版本，请在 MCP 客户端中配置 Python 启动命令，参数填 `mcp_server.py` 的绝对路径。更新后重连 MCP 并重新打开托管窗口。

- 从 0.4.x 升级的脚本请读取 `oc_result.status`。已移除重复的 `state` 和未使用的 `acceptance`。若需查看保留的日志路径，用 `oc_inspect` 查询 `status`。
- 任务完成后，通过 `oc_continue` 在原会话追问。按 Alt+T 接管后，等用户明确交回控制权并确认会话空闲，检查状态后再用 `oc_recover` 恢复。
- 用任务名调用 `oc_inspect` 的 `report` 操作，可导出标注调用方的 Markdown 对话。已有报告的链接保持不变。

## 快速开始

先确认本机的 [OpenCode](https://opencode.ai) 能正常调用模型。安装 [uv](https://docs.astral.sh/uv/) 后，按客户端选择下面一种配置即可。

**Claude Desktop、Claude Code 等使用 `mcpServers` 的客户端**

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

**Codex** · `~/.codex/config.toml`

```toml
[mcp_servers.opencode_delegate]
command = "uvx"
args = ["opencode-delegate"]
```

重启客户端，确认工具列表中出现 `oc_run`。打开一个项目，先试一次只读任务。

> 用 opencode-delegate 检查当前工作区的 README，打开 TUI，找到文档里运行测试的命令并引用原文。不要执行命令，也不要修改文件。

如果项目里没有 README，可让它直接报告缺失。macOS 和 Linux 用户请先看[平台支持](#平台支持)。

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

主要入口包括 [MCP 服务](mcp_server.py)、[任务执行器](scripts/delegate.py)、[任务调度](scripts/runtime.py)、[窗口管理](scripts/viewer.py)和 [TUI 插件](bridge/tui.ts)。离线测试使用模拟的 OpenCode 程序、Git 和 Node.js 24。

```bash
python -B -m unittest discover -s tests -v
npm test
```

检查 npm 发布包时，运行 `npm pack --ignore-scripts`，再将生成的压缩包路径作为参数传给 `python -B tests/verify_package.py`。

## 许可证

[MIT](LICENSE)
