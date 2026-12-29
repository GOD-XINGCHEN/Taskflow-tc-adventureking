# 按拓扑节点使用已有 Skills 和插件

此功能位于开发分支。Codex、DSH 和[其他宿主入口](harnesses.md)共用同一套引擎。节点默认不继承宿主的全部插件。先确定节点需要什么，再选用对应方式。

| 已有能力 | 节点如何使用 | 适用范围 |
| --- | --- | --- |
| [Agent Skills](https://agentskills.io/specification) 或 Markdown 命令 | 用 `skills` 选取已登记的文本，自动节点读取 `skill:别名` | 每个业务节点可分别选择。只读取一个 UTF-8 文件，附带的脚本、参考库和安装指令不会自动执行 |
| 可信的本机 [MCP stdio](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) 工具 | 在登记表中将一个别名绑定到一个服务的一个工具 | Codex 与多轮 agent 用 `plugins` 动态调用。单轮 chat、计算及工作区节点用 `pluginCalls` 预先取得结果。手动经理节点用 `taskflow_pm_use` |
| 已登录的宿主工具、远程连接器 | 通过 `plan.hostTools` 声明，主会话核对并代调 | 需要主会话实际拥有该工具。不会把用户凭据或整个宿主会话交给节点 |

模型额度、插件使用、工作区及宿主操作分别授权。同意使用模型不会启用任何插件。先说明节点、技能、允许调用的工具、拟发送的数据和目标，再取得对应许可。涉及节点能力的计划必须明确批准当前版本。计划修订或登记内容改变后重新核对。

## 一次性登记本机能力

使用现有 Python 3.13+。从仓库根目录运行以下命令。将 `python` 换成机器已有的解释器路径也可以。

```sh
python -I -B -X utf8 p1/codex/plugins/taskflow/src/plugin_catalog_cli.py scan --installed
python -I -B -X utf8 p1/codex/plugins/taskflow/src/plugin_catalog_cli.py scan "/path/to/trusted-plugin"
```

扫描只读本机目录及清单，列出包路径、技能名、服务名和不支持的条目。它不会安装软件、启动工具或授权访问。可直接指定插件根目录或一个技能目录。支持 Codex、Claude Code、Cursor、Gemini CLI、Qoder、Kimi、WorkBuddy、CodeBuddy、Qwen Code 和 Agent Plugins 的清单，以及常用 JSON MCP 配置、`.codex/config.toml`、`skills/<名称>/SKILL.md` 和 `commands/*.md`。自定义安装目录请显式传入。扫描结果仍需通过登记和读取检查。

例如，使用 `scan "/path/to/an-installed-workbuddy-plugin"` 查看已解压的本地插件。使用 `scan --installed` 会查看常见的用户级目录，包括 `~/.qoder`、`~/.kimi-code`、`~/.kimi`、`~/.workbuddy` 和 `~/.codebuddy`。也可以显式传入项目根目录查看 QCoder 的 `.kiro/settings/mcp.json`。不会自动扫描全部项目。若包要求指定工作目录、鉴权或远程服务，直接登记可能被拒绝。需要时在已授权的主会话使用代调。

假设可信包具有 `style-guide` 技能和名为 `docs` 的本地 MCP 服务，该服务已知有 `lookup` 工具。核对程序、固定启动参数和工具用途后，从该包选择所需项。只需要技能或工具时删去另一个选项。

```sh
python -I -B -X utf8 p1/codex/plugins/taskflow/src/plugin_catalog_cli.py export "/path/to/trusted-plugin" --workspace "/path/to/project" --output "/path/to/store/node-plugins.json" --skill style=style-guide --tool search=docs/lookup
```

- 将路径换成本机实际绝对路径。输出父目录应已存在。项目、插件和登记表分开存放。导出只新建文件，拒绝覆盖。多个包可分别导出到独立文件，核对后按别名合并到同一张表。
- 登记表与对应宿主的 `ledger.db` 同目录。默认目录为 Windows 的 `%LOCALAPPDATA%/TaskFlow/v1/<宿主>`、Linux 的 `${XDG_DATA_HOME:-$HOME/.local/share}/TaskFlow/v1/<宿主>`、macOS 的 `~/Library/Application Support/TaskFlow/v1/<宿主>`。显式指定了 `TASKFLOW_CODEX_STORE`、`TASKFLOW_DSH_STORE` 或 `--store` 时用实际账本目录。每个宿主独立选择可信能力。
- 别名以小写英文字母开头，后接小写字母、数字或下划线，最多 40 位，保留 `taskflow` 前缀。自动导出可解析已有的 Python、Node 和已核实的包内脚本。带有远程地址、认证、额外环境变量或需临时安装的服务不直接导入。
- 下例展示登记文件的结构。启动命令只存在于机器本地。可提供工具的 `description` 和 `inputSchema`。未提供参数定义时，动态调用在批准后通过 `tools/list` 获取定义。

```json
{
  "skills": {"style": "/opt/docs/skills/style-guide/SKILL.md"},
  "plugins": {
    "search": {
      "command": "/usr/bin/python3",
      "args": ["-I", "-B", "/opt/docs/server.py"],
      "tool": "lookup"
    }
  }
}
```

## 在计划里按需分配

先用空参 `taskflow_pm_context` 查看 `nodeCatalog` 中的别名、描述、版本摘要和 `unavailable`。只有获得对应授权后才设置 `plan.authorizePlugins=true`。以下是计划字段示例，使用时与实际的模型、文件、依赖和必测项合并。

```json
{
  "authorizePlugins": true,
  "nodes": [
    {
      "id": "read_docs", "who": "worker", "seconds": 5,
      "skills": ["style"],
      "pluginCalls": [{"id": "spec", "plugin": "search", "arguments": {"query": "layout"}}],
      "action": {"op": "read", "key": "plugin:spec"}
    },
    {
      "id": "editor", "who": "manager", "seconds": 30,
      "needs": ["read_docs"], "skills": ["style"]
    }
  ]
}
```

`read_docs` 在运行前取得固定结果，节点执行和节点内检查均可读 `plugin:spec`、`skill:style`。下游只接收正常交付物，不会自动获得上游的工具权限。插件结果可能被写入输出或交给模型，请事先核对范围。

- 对于多轮 `provider=agent` 和 `provider=codex`，可以改用 `"plugins": ["search"]`，让模型按需要调用 `tf_search`。Codex 通过本次执行专用的本地转接器调用。多轮 agent 按工具调用编号回传结果。DSH 的模型须支持工具调用。
- 对于正在 `awaiting` 的手动节点，用 `taskflow_pm_use` 传入 `id`、`v`、`node`、`attempt`，另选 `skill`、`plugin` 加 `arguments`，或固定调用编号 `call`。手动节点的技能和工具结果由经理按需取得，断言应验证提交值或文件。收到 `managerTool` 时，经理按原有宿主授权执行并核对结果。

## 主会话代调

只有主会话实际拥有、用户已许可的工具才可声明。以下字段展示一个无参数只读工具。将 `tool` 和参数定义替换成宿主的实际签名。别名不得覆盖本地登记表。

```json
{
  "hostTools": {
    "clock": {
      "tool": "existing_clock",
      "description": "读取当前日期",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": false}
    }
  }
}
```

1. 节点通过 `plugins` 选择 `clock`，或用 `pluginCalls` 预设调用。保持同一个 TaskFlow 服务进程，及时查看 `taskflow_status` 或 `taskflow_delivery` 返回的 `hostRequests`。
2. 逐项核对原始意图、工具名、参数、数据和宿主审批。将模型生成的输入视为不可信数据。仅在允许的范围内调用同名工具。涉及发信、发布或修改外部数据时仍须取得相应授权。
3. 用 `taskflow_pm_reply` 原样回传 `id`、`v`、`node`、`attempt`、`request`、`plugin`、`tool`，另传最小必要的非敏感文本 `text`。不可用、参数不符或不获准时改传 `decline=true`。请求单次有效，停止、修订、超时及进程重启后不可重放。

## 限制与排查

- 单个技能文件最多 96 KiB，单节点最多 8 个技能、8 个动态别名。一次自动执行最多 8 次调用，固定和动态共享次数。每次 JSON 入参最多 16 KiB，结果最多 32 KiB。预注入的额外输入序列化后合计最多 128000 字节。本地单次调用最多 15 秒，主会话代调最多 90 秒，节点自身超时可能更短。
- 本地程序以当前系统用户运行。临时工作目录和精简环境不会阻止该程序访问系统文件或网络。仅登记可信程序，尽量选择只读工具。不要在登记表、参数、技能、计划或返回结果中放密钥。任务停止或回滚不会撤销外部操作。敏感内容检测可能误报，也不能保证识别所有秘密。
- `plugin_unavailable` 时核对路径、别名、技能格式和本地依赖。`plugin_changed` 时重新检查对应文件和版本，修订并批准计划。`host_declined` 或 `host_timeout` 时确认主会话可用性和授权。缺少所需运行时或登录态时，明确告知影响，保持该能力关闭。
- 验证可运行 `python -B -m unittest discover -s tests -p test_node_plugins.py`。另有 `tests/probe_plugin_node.py --live` 用本机已登录的 Codex 执行两个真实节点，会消耗模型额度，需先获许可。普通回归不会启动该实测。
