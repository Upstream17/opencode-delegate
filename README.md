# opencode-delegate

**Delegate to OpenCode. Watch it work. Take over anytime.**

Give your MCP agent a local [OpenCode](https://opencode.ai) worker. Your agent can keep planning and reviewing while OpenCode runs tests or edits code in a terminal you can take over.

[![PyPI](https://img.shields.io/pypi/v/opencode-delegate?label=PyPI)](https://pypi.org/project/opencode-delegate/)
[![npm](https://img.shields.io/npm/v/opencode-delegate)](https://www.npmjs.com/package/opencode-delegate)
[![License](https://img.shields.io/badge/license-MIT-497db5)](LICENSE)
· [简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [Tools](#mcp-tools)

![A new test task opens beside the README tab. A flowing border and AI CONTROL timer appear above the OpenCode input box.](https://raw.githubusercontent.com/Upstream17/opencode-delegate/main/assets/opencode-delegate.gif)

*Press **Alt+T** to take over the active session. This edited OpenCode recording uses sample tab names and prompts.*

## Why delegate?

- **Use the models you already have.** Keep design and review with your main agent. Run repetitive work on the provider configured in OpenCode, using its own quota.
- **Follow work in one terminal.** Each watched task gets a tab in the same workspace window. Switch tabs to check progress without leaving OpenCode.
- **Keep setup small.** The Python server uses only the standard library. Your MCP client starts it over stdio, with no extra MCP port or dashboard to manage.

## Upgrading to 0.5.0

`uvx` and `npx` use the published packages. To run this checkout before publication, configure your MCP client to run Python with the absolute path to `mcp_server.py`. Restart the MCP connection and reopen managed viewers.

- For scripts using 0.4.x, read `oc_result.status`. The duplicate `state` and unused `acceptance` fields were removed. Use `oc_inspect` with `action: "status"` for diagnostic paths when available.
- A completed task accepts follow-up questions via `oc_continue`. After Alt+T, wait for the user to hand back an idle session, then inspect it before calling `oc_recover`.
- Use `oc_inspect` with `action: "report"` and the task name for a Markdown transcript with caller labels. Existing reports keep their original links.

## Quick start

First, confirm that [OpenCode](https://opencode.ai) can run a prompt on this machine. Install [uv](https://docs.astral.sh/uv/) for `uvx`, then add **one** of the following entries to your client.

**Claude Desktop, Claude Code and other clients using `mcpServers`**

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

Restart your client and check that it lists `oc_run`. Try a read-only task in an open project.

> Use opencode-delegate to check the README in this workspace. Open the TUI, find the documented test command, and quote the relevant line. Don't run commands or change files.

If the project has no README, the worker should report that. On macOS and Linux, see [platform support](#platform-support) before requesting the TUI.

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

Use Git and Node.js 24 for the offline suite.

See [the MCP server](mcp_server.py), [task runner](scripts/delegate.py), [dispatch](scripts/runtime.py), [viewer management](scripts/viewer.py) and [TUI plugin](bridge/tui.ts). The offline tests use a fake OpenCode executable.

```bash
python -B -m unittest discover -s tests -v
npm test
```

For the npm release check, run `npm pack --ignore-scripts` and pass the resulting archive to `python -B tests/verify_package.py`.

## License

[MIT](LICENSE)
