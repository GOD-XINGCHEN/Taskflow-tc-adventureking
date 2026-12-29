# TaskFlow

[中文](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/README.md) · [1.2.0 release and checksums](https://github.com/tc-adventureking/Taskflow/releases/tag/v1.2.0) · [Harness Kit](https://github.com/tc-adventureking/Taskflow/releases/download/v1.2.0/Taskflow-v1.2.0-Harness-Kit.zip) · [DSH package](https://www.npmjs.com/package/dsh-taskflow-local/v/1.2.0) · [Security](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/SECURITY.md)

Plan parallel work in one dependency graph. Inspect the files and tools each node can use, review the results and run integration checks before merging. Hosts without MCP Apps can use the same tools through text.

## Choose your agent

TaskFlow 1.2.0 runs on Windows, macOS and Linux. Alongside Codex and DeepSeek Harness, the offline builder provides **28 targets**, including one generic MCP configuration.

| Integration | Hosts |
| --- | --- |
| [Marketplace](#codex) | Codex |
| [npm or TGZ](#deepseek-harness) | DeepSeek Harness (DSH) |
| [Local plugins and extensions](#build-a-plugin-or-mcp-configuration) (11) | Claude Code, Gemini CLI, GitHub Copilot CLI, Cursor, Qoder, Kimi Code, WorkBuddy, CodeBuddy Code, Qwen Code, Google Antigravity, OpenClaw |
| [Local MCP configurations](#build-a-plugin-or-mcp-configuration) (17) | OpenCode, VS Code, QCoder, Qoder CN, Kiro, Cline, Windsurf, TRAE, Roo Code, Kilo Code, Claude Desktop, Factory Droid, Zed, Continue, Baidu Comate, Devin Local, Generic MCP client |

**What we tested.** Tests parse the generated manifests, simulate host argument expansion and start real TaskFlow servers. The QCoder, Qoder, Kimi Code and WorkBuddy launchers also ran isolated Codex workers. Sign-in, plugin discovery and UI behavior still depend on the native client and version. A remote HTTP-only client cannot launch a local stdio server.

## Build a plugin or MCP configuration

Preserve hidden files when extracting the [Harness Kit](https://github.com/tc-adventureking/Taskflow/releases/download/v1.2.0/Taskflow-v1.2.0-Harness-Kit.zip) and open the directory containing `tools`, or use the 1.2.0 source root. Use Python 3.13+, an existing project and a new output path outside that project.

~~~powershell
python -I -B tools/build_harness.py --list
python -I -B tools/build_harness.py qcoder D:\Plugins\TaskFlow-QCoder --workspace D:\Projects\Demo
~~~

- For **QCoder**, merge just `mcpServers.taskflow` from the generated `.kiro/settings/mcp.json` into the project configuration. Keep your other services.
- For **Qoder**, **Kimi Code** or **WorkBuddy**, use `qoder`, `kimi` or `workbuddy` respectively with a fresh output directory. Follow its `README.md` to load the integration.
- On **macOS or Linux**, try `python3 -I -B tools/build_harness.py kimi "$HOME/taskflow-kimi" --workspace "$HOME/projects/demo"`. Substitute `all` for the host ID to generate 28 separate directories.

The builder leaves installed clients alone. Keep the generated files private because they contain local paths. Check the host and project with `taskflow_pm_context` and call `taskflow_open` for the graph or a text summary. History is scoped to the stdio process by default. Reusing a process or the same `--profile` within a host and project shares history. See the [host-by-host instructions and history scopes](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/harnesses.md).

## Working with nodes

**Skills and plugins.** [Select existing Skills and tools per node](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/node-plugins.md). Allow specific local MCP tools or request a tool through the current host. Access is off by default and requires separate consent and approval of the current plan. Tool results and skill text may reach the model. Check each host request and return only essential, non-sensitive text. Local tools can access files and networks under their operating system permissions.

**Model permission.** The manager instructions ask for a choice about models, concurrency and usage before finalizing each new task unless the user has already answered. Explicit session-wide consent applies only to the current session. New sessions ask again. Model nodes stay off without consent.

**Upgrading.** Finish older runs and disable duplicate integrations. Keep your existing 1.x ledger with the same host, thread and project path or [migrate completed sessions](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/migration.md) between Codex and DSH. Close both hosts first. The migration CLI previews changes by default and excludes credentials and tool grants. Version 0.x uses a separate ledger.

**Silent workers and reports.** Each DSH attempt or plan review that calls a model uses an isolated ephemeral model session without registering a desktop chat. Open a node to read its files. Final review joins all leaves and runs integration checks. Merge writes `output.md` at the project root, using a declared report when provided or a generated summary otherwise. Preview before merging. Rollback restores the previous report.

**Workspaces and layout.** Codex persists one workspace per host thread. Inspect it with `taskflow_pm_context`. Set `root` to an existing absolute project directory with `taskflow_bind_workspace` and verify the path in the panel. Unfinished runs block changes with `workspace_busy`. Switching roots keeps files and history in place. The DSH desktop plugin uses the host session directory.

Both panels use bundled elkjs for layered layout and orthogonal routing. When A → B → C exists, the canvas hides A → C by default. Expand the hidden edges to inspect all dependencies without moving the nodes. The inspector, editor and task inputs always retain the full dependency list. Drag to move a node, click or press Enter to inspect it. Progress and usage updates preserve manual placement. Automatic layout supports undo.

**Delivery checks** run on the combined results and again before merge in Codex and DSH. Supply plan-level `required` and `tests` with assertions reading every `file:relative/path` and every fileless terminal node ID, or pin a trusted unittest under `TF_TEST_ROOT`. Declarative assertions compare data. Use a trusted suite for runtime behavior. Missing or failing checks block delivery.

**Codex approval** uses a local policy for authorized sandbox plans. Model use still requires `authorizeModels=true`. Set `confirm=true` for manual approval. This does not grant workspace or OS permissions.

**DSH automatic review** opens the graph for the current session. Simple local constants use rules. Other plans go to an isolated read-only reviewer and may incur model costs. Keep secrets out of the plan. Set TF_REVIEW_MODEL to a discovered provider/model or pass confirm=true for manual approval. A rejected or unanswered initial request can enter read-only replanning without executing the original work. This does not approve operating system permissions.

![Simulated review of a price comparison](https://raw.githubusercontent.com/tc-adventureking/Taskflow/v1.2.0/docs/graph-v1.png)

The worker sandbox copies only approved output-file snapshots (files), full references selected by read, and upstream artifacts. Range references stay excerpts. Declare the required build configuration, dependencies and tests explicitly. The whole chat directory is never copied. The 2,000-file / 64 MiB sandbox limits remain. Separately approved skills and tool results are supplied as node inputs.

## DeepSeek Harness

Use DSH >= 0.3.0-rc.3, Node.js 22+ and Python 3.13+ on PATH. Set `TASKFLOW_PYTHON` to an absolute interpreter path if needed. From an initialized desktop profile, run `dsh plugin --profile desktop add dsh-taskflow-local@1.2.0`. Alternatively, download the release TGZ and run `dsh plugin --profile desktop add ./dsh-taskflow-local-1.2.0.tgz`. Reopen DSH, ask for `taskflow_open` in the main project session and add 任务拓扑 to the right sidebar. The package binds to the DSH session directory and uses a protected loopback route.

## Codex

Use Python 3.13+ on PATH. On Windows, open PowerShell in the project directory you intend to authorize.

```powershell
codex plugin marketplace add tc-adventureking/Taskflow --ref v1.2.0
codex plugin add taskflow@taskflow-local --json
codex mcp list --json
$env:TASKFLOW_WORKSPACE = (Get-Location).Path
codex
```

On macOS or Linux, run these commands from the extracted Harness Kit or source root, using a new path outside the project. Rebuild if the interpreter moves.

~~~sh
python3 -I -B tools/build_codex.py "$HOME/taskflow-market" &&
codex plugin marketplace add "$HOME/taskflow-market" &&
codex plugin add taskflow@taskflow-local --json &&
codex mcp list --json
~~~

Verify the installed plugin version is 1.2.0, then launch Codex in your project. A new Codex thread may use the host project path or optional TASKFLOW_WORKSPACE. If neither is available, bind the authorized directory explicitly before starting a run. Requires host-provided thread IDs for tools and MCP Apps for the embedded board. Try “Use TaskFlow to plan duplicate-order protection. Show file owners and acceptance checks, then wait for my approval.”

## Scope

Review proposed paths and costs before approving. The plugin can read and write the bound workspace. On Windows, task data including file contents may remain under `%LOCALAPPDATA%\TaskFlow\v1` in separate host ledgers. Keep data outside your project. See [platform paths and runtime requirements](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/platforms.md). Model nodes require a configured CLI or service and explicit authorization. The offline Windows ZIP includes Python. Its DSH runtime uses the configured directory, while Codex supports per-thread binding. See the [setup and verification commands](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/README.md#windows-离线包). Desktop interaction, paid model quality and performance are outside the simulated checks.
