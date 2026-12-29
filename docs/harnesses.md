# 其他宿主的本地插件

需要拓扑节点反过来调用已有插件、技能或主会话工具时，参见[按节点使用 Skills 和插件](node-plugins.md)。下面的生成步骤只负责把 TaskFlow 接到宿主。

开发版从同一份 TaskFlow 引擎生成四种插件、两种编辑器或终端配置和通用 stdio 入口。使用目标机器已有的 Python 3.13+。生成器只写入一个新目录，不安装插件、不编辑宿主配置、不下载依赖。

## 生成

先选一个已有的可信本地项目。输出、项目和账本目录须相互独立。下面用 all 生成全部目录，也可以将 all 替换成表中一个宿主参数，输出目录就直接是该插件的根目录。

~~~powershell
python -I -B tools/build_harness.py all D:\Plugins\TaskFlow --workspace 'D:\Projects\Demo'
~~~

~~~sh
python3 -I -B tools/build_harness.py all "$HOME/taskflow-local" --workspace "$HOME/projects/demo"
~~~

| 参数 | 宿主和生成入口 | 如何使用 |
| --- | --- | --- |
| claude | [Claude Code](https://code.claude.com/docs/en/plugins/manifest-reference) 的 .claude-plugin/plugin.json | 在项目目录以 claude --plugin-dir 后接插件目录启动。可先用 claude plugin validate --strict 加目录检查。 |
| gemini | [Gemini CLI](https://geminicli.com/docs/extensions/reference/) 的 gemini-extension.json 与 GEMINI.md | 作为本地扩展目录使用，指令由扩展上下文加载。 |
| copilot | [GitHub Copilot CLI](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference) 的 plugin.json 与 mcp.json | 使用 [Agent Plugins 1.0](https://agent-plugins.org/specification) 清单。宿主 PATH 必须能找到 python.exe 或 python3。 |
| cursor | [Cursor 插件格式](https://cursor.com/docs/plugins/building) 的 .cursor-plugin/plugin.json 与 mcp.json | 使用支持 CURSOR_PLUGIN_ROOT 的原生插件加载器。 |
| opencode | [OpenCode](https://opencode.ai/docs/mcp-servers/) 的 opencode.json | V2 读取 mcp.servers.taskflow。使用旧版结构的客户端选 opencode-v1.json。只合并相应服务器条目。 |
| vscode | [VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) 的 .mcp.json 或 .vscode/mcp.json | Copilot 使用 mcpServers，旧式编辑器配置使用 servers。仅选一份，将 taskflow 条目加入对应的配置。 |
| stdio | 通用 mcp.json | 按客户端的 stdio 规范配置 command 和 args，保留参数边界。 |

生成目录包含本机路径和固定工作区，避免对外分发。不要把模板文件直接作为已生成插件使用。OpenCode、VS Code 和通用配置的 server.py 路径为绝对路径。移动目录后要重新生成。用其他目录或别的 Python 运行时也应重新生成。

## 会话和授权

- 先用 taskflow_pm_context 检查 host、root、workspaceScope 和 historyScope。固定工作区的宿主不能从对话切换项目。默认每个 stdio 进程有独立历史，重启后使用新身份。若客户端复用同一进程，连接它的多个对话也会共享这一范围。
- 确实需要重启后接续工作时，可在生成时指定 --profile demo。相同宿主、项目和 profile 的连接共享历史。不要让互不信任的用户共享进程、数据目录或 profile。profile 不会授予模型权限。
- 新任务开始时经理先询问模型节点授权。用户已经答复本任务或明确授权整个当前会话时按答复执行。新会话重新询问。提示词由技能、MCP 初始化信息和工具说明提供。宿主模型仍须遵循指令，服务端不会因未答复自动设置 authorizeModels。
- 没有 MCP Apps 的客户端可用 taskflow_open 获取文字摘要，用 taskflow_status 查看进度。需要手动确认时检查 id 和 v，只有收到用户针对当前版本的同意后才能调用 taskflow_approve。先看 checks、report 和 revision，最后才调用 taskflow_merge。变更文件或修订计划后重新验收。

## 验证范围

在仓库根目录运行 python -B -X utf8 tests/test_harnesses.py -v。测试按每种清单解析启动参数，模拟宿主变量展开，真实启动 Python 服务，验证初始化、工具、资源、授权、历史隔离、交付与回滚。测试数据包含空格和中文。各宿主的插件发现、变量替换、账户和界面还需要在相应客户端复核。

授权用例在 tests/fixtures/model-permission.json。把这些模拟用户回复和实际技能交给独立模型即可测试决策。不要向受测模型提供评分脚本。用 python -B tests/check_model_prompt.py 加上回复 JSON 文件检查结果。
