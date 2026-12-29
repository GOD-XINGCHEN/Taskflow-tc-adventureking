# 在其他宿主里使用 TaskFlow

运行环境沿用本机已有的 Python 3.13+。生成器提供 11 种插件和 17 种配置入口（含通用 stdio）。生成时只写新目录或新 ZIP，不安装宿主、不修改已有配置、不下载运行时。Codex 与 DSH 继续使用[各自的原有入口](../README.md)。

让节点调用已安装的第三方插件时，另见[按节点使用 Skills 和插件](node-plugins.md)。接入宿主后，节点仍按各自的权限执行。

## 用一个已有项目开始

解压 [TaskFlow 1.2.0 Harness Kit](https://github.com/tc-adventureking/Taskflow/releases/download/v1.2.0/Taskflow-v1.2.0-Harness-Kit.zip) 或打开对应的源码根目录，运行 `python -I -B tools/build_harness.py --list`。每项的 `id` 字段是宿主 ID，`entry` 是输出目录中的入口路径。以下命令相互独立，选所需的一条。把示例路径换成实际绝对路径，项目须已存在，输出位置、项目和 TaskFlow 账本须分开。

~~~powershell
python -I -B tools/build_harness.py qcoder D:\Plugins\TaskFlow-QCoder --workspace 'D:\Projects\Demo'
python -I -B tools/build_harness.py qoder D:\Plugins\TaskFlow-Qoder.zip --workspace 'D:\Projects\Demo' --zip
python -I -B tools/build_harness.py kimi D:\Plugins\TaskFlow-Kimi --workspace 'D:\Projects\Demo'
python -I -B tools/build_harness.py workbuddy D:\Plugins\TaskFlow-WorkBuddy --workspace 'D:\Projects\Demo'
~~~

~~~sh
python3 -I -B tools/build_harness.py all "$HOME/taskflow-local" --workspace "$HOME/projects/demo"
~~~

- `all` 为每个入口生成一个独立目录。选择单一宿主时，输出目录本身就是该插件或配置包的根。
- 只有单一插件支持 `--zip`。清单与资源直接位于 ZIP 根层级，包内省略指向固定目录的备用 MCP 配置。是否能直接导入 ZIP 取决于客户端，支持目录加载的客户端可先解压。
- 包含项目和解释器路径，仅供本机私下使用。不要发布生成包。配置入口请保留完整输出目录，只把 TaskFlow 的服务条目并入已有配置。移动运行时、项目或配置包后重新生成。插件目录中的隐藏文件也要保留。
- 每个输出目录均带有 `README.md` 和 `skills/taskflow/SKILL.md`。客户端没有自动加载技能时，在当前对话中指明使用该技能。不要合并多个目标的同名服务。

## QCoder、Qoder、Kimi 和 WorkBuddy

| 参数 | 官方入口 | 接入要点 |
| --- | --- | --- |
| `qcoder` | [QCoder MCP](https://qcoderai.com/docs/mcp-servers) | 将 `.kiro/settings/mcp.json` 的 `mcpServers.taskflow` 加到对应项目文件，保留 `transport: "stdio"`。也可在 Settings → MCP Servers 填入命令与参数。这个文件名与 Kiro 共用，避免覆盖其他服务。 |
| `qoder` | [Qoder 插件](https://docs.qoder.com/developers/plugins/specification) | 插件根包含 `.qoder-plugin/plugin.json` 与 `.mcp.json`。使用本地插件导入功能时可选生成的 ZIP。 |
| `qoder-cn` | [Qoder CN](https://docs.qoder.cn/user-guide/guide-for-using-mcp) | 在 MCP 服务设置打开用户配置 `~/.qoder-cn/mcp.json`，并入相应条目。 |
| `kimi` | [Kimi Code 插件](https://www.kimi.com/code/docs/en/kimi-code-cli/customization/plugins.html) | 提供 `kimi.plugin.json`、Skills 和内联 MCP。插件在自身目录启动，需要 PATH 中已有 `python3` 或 Windows 的 `python.exe`。也可使用目录版附带的[项目配置](https://www.kimi.com/code/docs/en/kimi-code-cli/customization/mcp) `.kimi-code/mcp.json`。旧版 [Kimi CLI](https://moonshotai.github.io/kimi-cli/en/customization/mcp.html) 使用 `~/.kimi/mcp.json`。三者只选一种。 |
| `workbuddy` | [腾讯 WorkBuddy MCP](https://www.codebuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/MCP-Guide) | 优先使用目录版中的 `.workbuddy/mcp.json`，合入项目同名文件。支持相应插件格式的版本可用 `.workbuddy-plugin/plugin.json`、`mcp.json` 和 Skills。 |
| `codebuddy` | [CodeBuddy Code 插件](https://www.codebuddy.cn/docs/cli/plugins-reference) | 提供 `.codebuddy-plugin/plugin.json`、`mcp.json` 和 Skills。只用 MCP 时可从 `.codebuddy/mcp.json` 取绝对路径配置。 |

Kimi Code 和腾讯 WorkBuddy 有独立的配置与历史。网页版、云端隔离实例和只接收远程 HTTP 服务的客户端无法直接启动本机 stdio 服务。

## 其他插件及配置

| 参数 | 宿主和生成入口 | 如何使用 |
| --- | --- | --- |
| claude | [Claude Code](https://code.claude.com/docs/en/plugins/manifest-reference) 的 .claude-plugin/plugin.json | 在项目目录以 claude --plugin-dir 后接插件目录启动。可先用 claude plugin validate --strict 加目录检查。 |
| gemini | [Gemini CLI](https://geminicli.com/docs/extensions/reference/) 的 gemini-extension.json 与 GEMINI.md | 作为本地扩展目录使用，指令由扩展上下文加载。 |
| copilot | [GitHub Copilot CLI](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference) 的 plugin.json 与 mcp.json | 使用 [Agent Plugins 1.0](https://agent-plugins.org/specification) 清单。宿主 PATH 必须能找到 python.exe 或 python3。 |
| cursor | [Cursor 插件格式](https://cursor.com/docs/plugins/building) 的 .cursor-plugin/plugin.json 与 mcp.json | 使用支持 CURSOR_PLUGIN_ROOT 的原生插件加载器。 |
| opencode | [OpenCode](https://opencode.ai/docs/mcp-servers/) 的 opencode.json | V2 读取 mcp.servers.taskflow。使用旧版结构的客户端选 opencode-v1.json。只合并相应服务器条目。 |
| vscode | [VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) 的 .mcp.json 或 .vscode/mcp.json | Copilot 使用 mcpServers，旧式编辑器配置使用 servers。仅选一份，将 taskflow 条目加入对应的配置。 |
| qwen | [Qwen Code](https://qwenlm.github.io/qwen-code-docs/en/developers/extensions/extension/) | 本地扩展使用 `qwen-extension.json`，`QWEN.md` 提供经理指令。 |
| antigravity | [Google Antigravity](https://antigravity.google/docs/build-plugins/) | 使用根 `plugin.json`、`mcp_config.json` 和 Skills。 |
| openclaw | [OpenClaw](https://docs.openclaw.ai/plugins/bundles) | 使用 Agent Plugins 1.0 的 `plugin.json` 和 `mcp.json`。需要支持 stdio 的本机 Gateway 和 PATH 中的 Python。 |
| kiro | [Kiro](https://kiro.dev/docs/mcp/configuration/) | 项目 `.kiro/settings/mcp.json`。 |
| cline | [Cline](https://docs.cline.bot/mcp/mcp-overview) | 通过 MCP 设置编辑 `cline_mcp_settings.json`。 |
| windsurf | [Windsurf Cascade](https://docs.devin.ai/windsurf/plugins/cascade/mcp) | 在 MCP 菜单打开 `mcp_config.json`。 |
| devin | [Devin Local](https://docs.devin.ai/desktop/devin-local/customizations) | 项目 `.devin/mcp_config.json`。 |
| trae | [TRAE](https://docs.trae.cn/ide_add-mcp-servers) | 在 MCP 设置的原始 JSON 编辑器中合入 `mcp.json` 服务条目。 |
| comate | [百度 Comate](https://comate.baidu.com/docs/IDE%E5%8A%9F%E8%83%BD/MCP/) | 使用项目 `.comate/mcp.json`。 |
| roo | [Roo Code](https://github.com/RooCodeInc/Roo-Code/blob/main/apps/docs/docs/features/mcp/recommended-mcp-servers.md) | 项目 `.roo/mcp.json`。 |
| kilocode | [Kilo Code](https://kilo.ai/docs/automate/mcp/using-in-kilo-code) | 优先用 `.kilo/kilo.jsonc` 的 `mcp.taskflow`。旧版配置另存于 `.kilocode/mcp.json`。 |
| claude-desktop | [Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) | 使用 `claude_desktop_config.json` 的 `mcpServers`。 |
| droid | [Factory Droid](https://docs.factory.ai/cli/configuration/mcp) | 使用项目 `.factory/mcp.json`，显式选择 stdio。 |
| zed | [Zed](https://zed.dev/docs/ai/mcp) | 将 `settings.json` 中的 `context_servers.taskflow` 并入设置。 |
| continue | [Continue](https://docs.continue.dev/customize/deep-dives/mcp) | 使用 `.continue/mcpServers/mcp.json`，也可单独把 `alternatives/taskflow.yaml` 放入该目录，二选一。 |
| stdio | 其他本机 MCP 客户端 | 从 `mcp.json` 取 `command` 和 `args`，保留每个参数的边界。 |

## 会话和授权

- 先用 taskflow_pm_context 检查 host、root、workspaceScope 和 historyScope。固定工作区的宿主不能从对话切换项目。默认每个 stdio 进程有独立历史，重启后使用新身份。若客户端复用同一进程，连接它的多个对话也会共享这一范围。
- 确实需要重启后接续工作时，可在生成时指定 --profile demo。相同宿主、项目和 profile 的连接共享历史。不要让互不信任的用户共享进程、数据目录或 profile。profile 不会授予模型权限。
- 新任务开始时经理先询问模型节点授权。用户已经答复本任务或明确授权整个当前会话时按答复执行。新会话重新询问。提示词由技能、MCP 初始化信息和工具说明提供。宿主模型仍须遵循指令，服务端不会因未答复自动设置 authorizeModels。
- 没有 MCP Apps 的客户端可用 taskflow_open 获取文字摘要，用 taskflow_status 查看进度。需要手动确认时检查 id 和 v，只有收到用户针对当前版本的同意后才能调用 taskflow_approve。先看 checks、report 和 revision，最后才调用 taskflow_merge。变更文件或修订计划后重新验收。

## 验证范围

在仓库根目录运行 `python -B -X utf8 -m unittest discover -s tests -v`。测试按每种清单解析启动参数，模拟宿主变量展开和配置读取，检查归档解压及移动后的插件，真实启动 Python 服务，验证初始化、工具、资源、授权、历史隔离、交付与回滚。测试数据包含空格和中文。原生客户端的插件发现、变量替换、账户和界面还需要在相应客户端复核。

仅在已获模型额度授权且本机已有可用 Codex CLI 时，可额外运行 `python -I -B -X utf8 tests/probe_harness_nodes.py --live`。它按 QCoder、Qoder、Kimi Code 和 WorkBuddy 四个入口并发启动真实 Codex 节点，以临时目录、随机文本和本地 MCP 测试工具检验模型调用、交付及回滚。不会登录这些宿主的账号。常规单元测试不会运行此项。

授权用例在 tests/fixtures/model-permission.json。把这些模拟用户回复和实际技能交给独立模型即可测试决策。不要向受测模型提供评分脚本。用 python -B tests/check_model_prompt.py 加上回复 JSON 文件检查结果。
