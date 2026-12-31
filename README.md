# opencode-delegate

**Delegate to OpenCode. Watch it work. Take over anytime.**

Ask Codex to “have OpenCode run the tests and explain what failed.” opencode-delegate sends the task to OpenCode on your machine and brings the result back to the same chat.

[![PyPI](https://img.shields.io/pypi/v/opencode-delegate?label=PyPI)](https://pypi.org/project/opencode-delegate/)
[![npm](https://img.shields.io/npm/v/opencode-delegate)](https://www.npmjs.com/package/opencode-delegate)
[![License](https://img.shields.io/badge/license-MIT-497db5)](LICENSE)
· [简体中文](README.zh-CN.md) · [Manual setup](#manual-setup) · [Verify setup](#verify-setup) · [Tools](#mcp-tools)

## Quick start

**Want an AI assistant to set it up?** Copy this request into an assistant that can read web pages and run commands on your computer. If yours only supports chat, follow [manual setup](#manual-setup).

```text
Install and verify https://github.com/Upstream17/opencode-delegate using the AI installation guide in the README.
```

Sign in and choose your model in OpenCode. Keep API keys out of chat. Both setup paths work without a source checkout or a separate skill. Verification uses model credits.

<details>
<summary>AI installation guide (for the assistant)</summary>

1. Identify the operating system and target client. Check existing MCP settings, including any manager such as Magpie. Reuse an existing entry to avoid duplicates.
2. Check `opencode --version` and `uvx --version` on the machine running the MCP server. Install missing tools using the steps below. Preserve existing model and client settings. Ask the user to handle sign-in, model selection or authorization when needed.
3. Confirm OpenCode can answer a prompt. Register a local `stdio` server in the client with command `uvx` and one argument, `opencode-delegate`. Skip cloning, source installs and manually starting a background server.
4. Reconnect MCP and check for `oc_run`. Run the read-only task in “Verify setup” and report the actual status and reply. If model access or a client restart blocks verification, explain what worked and what remains.

</details>

![A new test task opens beside the README tab. A flowing border and AI CONTROL timer appear above the OpenCode input box.](https://raw.githubusercontent.com/Upstream17/opencode-delegate/main/assets/opencode-delegate.gif)

*Press **Alt+T** to take over the active session. This edited OpenCode recording uses sample tab names and prompts.*

## Manual setup

**Already chatting with OpenCode and getting a version from `uvx --version`?** Skip to [step 3](#3-add-the-server-to-your-client).

### 1. Install OpenCode and try a prompt

OpenCode runs the tasks. Install the [OpenCode CLI](https://opencode.ai/docs) on the machine that will run the MCP server.

If you have npm, open a terminal (PowerShell on Windows) and run these commands in order. If you need npm, install [Node.js LTS](https://nodejs.org/en/download) first and open a new terminal.

```sh
npm install -g @opencode/cli
opencode
```

In OpenCode, type `Reply only with OK`. If you need to set up a model, use `/connect` to [connect a provider](https://opencode.ai/docs/providers/) and `/models` to pick a model.

Once you get a reply, you can close OpenCode. Your client will start the server for you.

### 2. Install uv

`uv` includes `uvx`, which downloads and runs the published opencode-delegate package on first connection.

**Windows** users can run this in PowerShell.

```powershell
winget install --id=astral-sh.uv -e
```

**macOS or Linux** users with Homebrew can run `brew install uv`. Otherwise follow the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

Open a new terminal and run `uvx --version`. Continue once you see a version number.

### 3. Add the server to your client

Your client is the app where you ask for work. **Choose one method below.** If Magpie manages your MCP servers, add the entry only in Magpie.

**Codex CLI** users can register the server with one terminal command.

```sh
codex mcp add opencode_delegate -- uvx opencode-delegate
```

**Graphical clients** let you add a local server in MCP settings. Fill in these fields and save.

| Field | Value |
|---|---|
| Name | `opencode_delegate` |
| Type | `stdio` (standard input and output) |
| Command | `uvx` |
| Arguments | `opencode-delegate` (one argument) |

<details>
<summary>Edit a configuration file directly (JSON or Codex TOML)</summary>

For clients using `mcpServers`, add the `opencode_delegate` entry to the existing object. Keep your other servers.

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

For Codex, add this section to `~/.codex/config.toml` or update the existing entry.

```toml
[mcp_servers.opencode_delegate]
command = "uvx"
args = ["opencode-delegate"]
```

</details>

## Verify setup

Reconnect MCP or restart your client. Look for `oc_run` in its tools. Open a project and paste this into **your usual AI chat**. The test uses model quota.

```text
Use opencode-delegate to ask OpenCode to reply only with “Delegation OK” without reading or writing files or using tools. Wait for completion and show me the task status and the worker's exact reply.
```

If you see `completed` and “Delegation OK”, your client can send tasks to OpenCode and receive the result.

| What happened? | What to do |
|---|---|
| `uvx opencode-delegate` appears to hang | The server is waiting for a client. Running it by itself doesn't register it. Press Ctrl+C and follow [step 3](#3-add-the-server-to-your-client). |
| My terminal finds `uvx` but my client can't | Quit and reopen the client. If needed, run `where.exe uvx` on Windows or `command -v uvx` on macOS or Linux. Put the full path in the command field. |
| I see `oc_run` but get no answer | Check that OpenCode can answer directly in step 1. If you have a task ID, check its status before retrying. |
| No terminal window opened | Windows shows the viewer by default. macOS and Linux run in the background by default. See [platform support](#platform-support). |

## Why delegate?

- **Use the models you already have.** Keep design and review with your main agent. Run repetitive work on the provider configured in OpenCode, using its own quota.
- **Follow work in one terminal.** Each watched task gets a tab in the same workspace window. Switch tabs to check progress without leaving OpenCode.
- **Keep setup small.** The Python server uses only the standard library. Your MCP client starts it over stdio, with no extra MCP port or dashboard to manage.

## How it works

```mermaid
flowchart LR
    A["Agent"] <-->|stdio| M["opencode-delegate"]
    M <-->|CLI| S["OpenCode service"]
    S <--> T["OpenCode TUI"]
    M -.->|oc_watch| T
    U["You"] -->|Alt+T| T
```

Your agent sends a brief through `oc_run`. The server starts a worker in a new OpenCode session and returns a startup receipt. The worker runs independently of the viewer. Your agent can wait for the result or keep working and check back later.

### Inside the terminal

| What you see | What you can do |
|---|---|
| A new tab in the workspace window | Switch between tasks. Each tab has its own conversation, and tasks in the same directory share files. |
| Animated border and **AI CONTROL** timer | See when the selected session is under agent control and how long the turn has been running. |
| **STOP & TAKE OVER** | Click it or press **Alt+T** to request an interrupt. Wait for confirmation before typing. If unconfirmed, check whether the session is still running. Reopen old viewers after upgrading. |

Taking over signals `human_takeover` to the parent agent. It should wait for your instructions before resuming. Closing the viewer leaves the worker running. Use `oc_watch` to return to its tab.

### More tasks to try

- **Investigate a failure.** “Delegate one run of the failing test to OpenCode. Return the command, exit code and first failing assertion. Leave the files unchanged.”
- **Implement a small fix.** “Use OpenCode to apply the agreed parser fix. Limit edits to the parser and its tests. Run the focused tests and send me the diff for review.”

## Platform support

| Platform | Default | To view a task |
|---|---|---|
| Windows 10/11 | TUI enabled | Opens or reuses the workspace window. Tested with OpenCode 2.0.26. |
| macOS | Headless | Experimental. Set `watch: true` with Terminal.app, iTerm2, Kitty or WezTerm available. |
| Linux | Headless | Experimental. Set `watch: true` in a graphical session with a supported terminal such as Kitty or GNOME Terminal. |

Set `watch: false` for a single headless task. If the worker was accepted but the tab failed to open, retry `oc_watch` with the same task name. Repeating `oc_run` with a new name would duplicate the work.

## MCP tools

A typical run uses `oc_run` → `oc_wait` → `oc_result`. **`accepted: true` confirms startup.** Check the final state and review the evidence before accepting the work.

| Tool | When to use it |
|---|---|
| `oc_run` | Start a new session with a unique task name, absolute workspace path and prompt. |
| `oc_inspect` | Check `status`, list `tasks` or `sessions`, inspect evidence or export a local report. |
| `oc_wait` | Wait for completion, or pass `after_revision` to wait for progress. |
| `oc_result` | Retrieve the outcome and bounded final answer. |
| `oc_continue` | Ask a follow-up question or request revisions in the same completed task. |
| `oc_recover` | Resume an interrupted turn after checking the worker and session are idle. |
| `oc_watch` | Open the workspace window or focus the task tab. |
| `oc_unwatch` | Close the workspace viewer, including other tabs in that window. |

<details>
<summary>Example tool calls, timeouts and recovery</summary>

```text
oc_run    {"task":"readme-check","workspace":"C:/work/demo","prompt":"Read README.md and quote its test command. Do not edit files.","watch":true}
oc_wait   {"task":"readme-check"}
oc_result {"task":"readme-check"}
```

Replace the example path with an absolute path on the worker machine. For a status snapshot, call `oc_inspect` with `action: "status"` and the task name. Pass its `revision` as `after_revision` for a progress wait (30 seconds by default). A completion wait defaults to 3,600 seconds. Set the client timeout higher than the wait. A wait timeout leaves the task running.

If you see `needs_review`, inspect events before retrying. Verify the original session is idle before recovery. For `human_takeover`, wait for the user's explicit handoff. See [operations](references/operations.md) for recovery checks and [the delegation guide](SKILL.md) for task boundaries.

</details>

## Delivery, investigation and local reports

Pass `include_result` to receive the final result with a terminal wait. Read `result.status` for the embedded outcome, `status.state` on the wait response, and `state` on an inspection snapshot. `oc_result` bounds the last answer at 20,000 characters and sets `text_truncated` when needed. Use `oc_inspect` for evidence.

```text
oc_wait    {"task":"fix","include_result":true}
oc_inspect {"action":"tasks","tasks":["fix","tests"]}
oc_inspect {"action":"changes","task":"fix"}
oc_inspect {"action":"messages","task":"fix","role":"assistant","limit":5}
oc_inspect {"action":"tools","task":"fix","call_id":"call_1","include_output":true}
oc_inspect {"action":"report","task":"fix"}
```

Assign an existing Git worktree via `workspace`. Workers sharing a directory share files. The caller owns branch creation, integration and removal. Git observations compare repository state before and after a turn, list up to 500 paths and cannot attribute concurrent edits. They may be unavailable if Git or sampling fails.

Use a `session_id` instead of `task` for `messages`, `tools`, raw `export` or `report`. Filter messages or tools with `query` and `turn`, page via `offset` and `limit`, and read long fields or raw JSON with `char_offset`. Tool output is opt-in. Use `oc_watch` to reopen an available session.

Only `report` creates permanent Markdown under `reports/` in the state directory. Link the returned `report_path` or show the path if the client cannot open it. Default `conversation` includes all visible prompts and replies in order. Set `mode` to `answer` for just the last assistant reply. Reports omit reasoning and tool records. Credential masking is best effort. Review before sharing. Deleted native sessions may no longer be exportable.

## Storage and uninstall

```bash
uvx --from opencode-delegate opencode-delegate-admin storage
uvx --from opencode-delegate opencode-delegate-admin reports
uvx --from opencode-delegate opencode-delegate-admin cleanup --dry-run
uvx --from opencode-delegate opencode-delegate-admin purge --dry-run
```

Installed Python users can run `opencode-delegate-admin` directly. npm users can run `npx -y opencode-delegate admin storage` and its siblings. Match the state environment of the MCP host.

Acknowledgement releases the temporary prompt and receipt. Verified successful MCP turns retain summaries, usage and bounded replies while releasing event streams and empty logs. Abnormal runs retain diagnostics. Native history cannot reconstruct every process event. No scheduled expiry.

Use `storage` for usage and `reports` to open the folder. Run `cleanup` without `--dry-run` to remove recognized verified scratch files and legacy logs. `purge --yes` also removes inactive task records and diagnostics, losing lookup by task name. Only add `--include-reports` to delete generated reports. Active or possibly running tasks, unknown files and coordination locks may remain. Uninstalling or unregistering the MCP server leaves local state in place. Manage it before uninstalling. Neither command removes OpenCode databases or worktrees.

## Upgrading to 0.5.0

Reconnect MCP and reopen managed viewers after updating.

- For scripts using 0.4.x, read `oc_result.status`. The duplicate `state` and unused `acceptance` fields were removed. Use `oc_inspect` with `action: "status"` for diagnostic paths when available.
- A completed task accepts follow-up questions via `oc_continue`. After Alt+T, wait for the user to hand back an idle session, then inspect it before calling `oc_recover`.
- Use `oc_inspect` with `action: "report"` and the task name for a Markdown transcript with caller labels. Existing reports keep their original links.

## Other installation options

<details>
<summary>Alternative: install via npm / npx (requires Node.js 16+ and Python 3.9+)</summary>

The launcher discovers an existing Python installation.

```bash
npm install -g opencode-delegate
```

Register it in `mcpServers` as `{ "command": "opencode-delegate", "args": [] }`, or use the following configuration to skip the global install.

```json
{ "command": "npx", "args": ["-y", "opencode-delegate"] }
```

</details>

<details>
<summary>Other clients and Windows startup troubleshooting</summary>

To skip environment setup at launch, run `uv tool install opencode-delegate` once and configure `opencode-delegate` with no arguments. A Windows host or launcher may still open a console.

Zed uses `context_servers` in its settings, with the same command and arguments. Configuration
locations differ by client. Follow that client's MCP schema.

If a Windows client cannot find the global command, restart it to refresh PATH. If it cannot execute
npm's `.cmd` shim, run `npm root -g` to find the package location, then configure `node.exe` with
`<npm-global-directory>/opencode-delegate/bin/opencode-delegate.js` as its argument. This is a
compatibility fallback for certain clients, not a prerequisite for every installation.
</details>

## Advanced configuration

<details>
<summary>Models, environment variables and service management</summary>

New tasks use the first available model in this order, starting with `oc_run.model` → `OC_DELEGATE_MODEL` → the workspace's OpenCode default → OpenCode's own selection. Check `model_source` to see which applied. A pinned task keeps its model on continuation and recovery. If the exported session lacks consistent model evidence, review the run.

| Variable | Default | Meaning |
|---|---|---|
| `OC_DELEGATE_STATE` | `$CODEX_HOME/opencode-delegate/state` → existing `~/.codex/opencode-delegate/state` → `~/.opencode-delegate/state` | Task records and logs. |
| `OC_DELEGATE_MODEL` | Unset | Default model for new tasks. |
| `OC_DELEGATE_LABEL` | Auto | Override the automatic title prefix and report name for the caller. |
| `OC_DELEGATE_WATCH` | Windows `1`, others `0` | Open the viewer by default when enabled. |
| `OC_DELEGATE_TERMINAL` | Auto | Select a terminal on macOS or Linux. |
| `OC_DELEGATE_SESSION_WAIT` | `20` | Seconds to wait for the viewer to become ready (capped at 60). |
| `OC_DELEGATE_OPENCODE` | auto-discovered | Override the OpenCode executable path. |
| `OC_DELEGATE_PYTHON` | auto-discovered | Python 3.9+ executable for the npm launcher. also used by the probe. |
| `OC_DELEGATE_SERVER` | this folder | Server script override for `mcp_probe.py` only. |
| `OC_DELEGATE_TIMEOUT` | `0` | Default hard wall-clock cap in seconds for a turn. `0` means no cap. |
| `OC_DELEGATE_STALL_TIMEOUT` | `180` | Seconds of no worker output **and** no CPU activity before the turn is cut as `stalled`. |

The stall watchdog requires both silence and an idle process tree. Raise `OC_DELEGATE_STALL_TIMEOUT` for long sleeps or rate-limited downloads. A stopped turn records `stalled` or `timeout` under `termination`.

With `service.disabled=true`, the helper reuses any existing service. Automatic shutdown requires a matching address and process identity for a service started by the helper, with no active shared tasks or managed viewers.

New tabs use a client prefix such as `codex:` or `cc:`. The MCP handshake supplies the client name. Full brand names can include separators and surrounding text. Short aliases match whole tokens. ZCode, Kimi Code and Hermes Agent use `zcode:`, `kimi:` and `hermes:`. Unknown or ambiguous names use `agent:`. Environment hints apply only when the name is absent. Task reports match streamed reply IDs to label the corresponding prompts. Other prompts, older records and exports by session ID alone use `User`. Labels describe message origin and cannot authenticate a caller.

Check the shared service from a shell. The operator CLI also supports `start` and `stop`. Close managed viewers and finish running tasks before stopping it.

```bash
uvx --from opencode-delegate opencode-delegate-admin service status
```

</details>

## Permissions and costs

- OpenCode runs locally with the permissions available to it. Use a dedicated workspace for sensitive changes and avoid concurrent edits to the same files.
- The configured model provider may receive task content and charge for usage. The worker receives its brief separately from the parent chat.
- Keep secrets out of prompts. Local task records and logs are plain JSON and JSONL. Review diffs and test output even when the status is `completed`.
- The viewer loads its plugin through the child environment, leaving global OpenCode settings unchanged.

## Development

<details>
<summary>Source install and optional skill (developers)</summary>

```bash
git clone https://github.com/Upstream17/opencode-delegate.git
```

Set your client's command to a Python interpreter and its argument to the absolute path of
`mcp_server.py` in the checkout. For Windows TOML paths, use single-quoted literal strings.

Agents that support skill directories can also place the checkout in their skill root. The MCP
server and skill can be used independently. State/logs live in the user directory. The installation
directory does not need to be writable. See environment variables below.
</details>

Use Git and Node.js 24 for the offline suite.

See [the MCP server](mcp_server.py), [task runner](scripts/delegate.py), [dispatch](scripts/runtime.py), [viewer management](scripts/viewer.py) and [TUI plugin](bridge/tui.ts). The offline tests use a fake OpenCode executable.

```bash
python -B -m unittest discover -s tests -v
npm test
```

For the npm release check, run `npm pack --ignore-scripts` and pass the resulting archive to `python -B tests/verify_package.py`.

## License

[MIT](LICENSE)

<!-- mcp-name: io.github.Upstream17/opencode-delegate -->
