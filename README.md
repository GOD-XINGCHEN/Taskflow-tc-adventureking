# TaskFlow 任务拓扑

[English](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/README.en.md) · [1.2.0 下载与校验](https://github.com/tc-adventureking/Taskflow/releases/tag/v1.2.0) · [宿主工具包](https://github.com/tc-adventureking/Taskflow/releases/download/v1.2.0/Taskflow-v1.2.0-Harness-Kit.zip) · [DSH 插件](https://www.npmjs.com/package/dsh-taskflow-local/v/1.2.0) · [安全反馈](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/SECURITY.md)

TaskFlow 把一项工作拆成带依赖的拓扑节点。你可以在一张画布上并行开发和审查，查看每个节点会读取、修改哪些文件，等所有分支通过集成测试后再合并。没有可视面板的客户端也能用 MCP 工具查看进度、审查结果和交付。

## 选择你的 Agent

**1.2.0** 支持 Windows、macOS 和 Linux。Codex 和 DeepSeek Harness（DSH）有专用入口，另有 **28 个本地生成入口**，其中一个是通用 MCP 配置。

| 接入方式 | 宿主 |
| --- | --- |
| [插件市场](#在-codex-中安装) | Codex |
| [npm 或 TGZ](#在-dsh-中安装) | DeepSeek Harness（DSH） |
| [本地插件或扩展](#生成插件或-mcp-配置)（11） | Claude Code、Gemini CLI、GitHub Copilot CLI、Cursor、Qoder、Kimi Code、WorkBuddy、CodeBuddy Code、Qwen Code、Google Antigravity、OpenClaw |
| [本地 MCP 配置](#生成插件或-mcp-配置)（17） | OpenCode、VS Code、QCoder、Qoder CN、Kiro、Cline、Windsurf、TRAE、Roo Code、Kilo Code、Claude Desktop、Factory Droid、Zed、Continue、百度 Comate、Devin Local、通用 MCP 客户端 |

**验证范围**　自动化测试解析生成的入口、模拟宿主传参并启动真实的 TaskFlow 服务。QCoder、Qoder、Kimi Code、WorkBuddy 还通过生成入口运行过隔离的 Codex 模型节点。各客户端的登录、插件发现和界面仍需在对应版本核验。只接受远程 HTTP 的客户端无法直接运行本地 stdio 服务。

## 生成插件或 MCP 配置

保留隐藏文件，解压 [Harness Kit](https://github.com/tc-adventureking/Taskflow/releases/download/v1.2.0/Taskflow-v1.2.0-Harness-Kit.zip) 后进入含 `tools` 的目录，或打开 1.2.0 源码根目录。使用已有的 Python 3.13+，把示例项目改成现有目录，输出位置选项目外的新目录。以下命令先列出可选入口，再为 **QCoder** 生成配置。

~~~powershell
python -I -B tools/build_harness.py --list
python -I -B tools/build_harness.py qcoder D:\Plugins\TaskFlow-QCoder --workspace D:\Projects\Demo
~~~

- **QCoder** 使用输出目录内 `.kiro/settings/mcp.json` 中的 `mcpServers.taskflow`。将这一项合入项目配置，保留其他服务。
- **Qoder** 使用 `qoder`，**Kimi Code** 使用 `kimi`，**WorkBuddy** 使用 `workbuddy`。替换示例中的 `qcoder` 和输出目录，按生成的 `README.md` 加载插件或配置。QCoder 和 Qoder 的入口不同。
- **macOS / Linux** 可用 `python3 -I -B tools/build_harness.py kimi "$HOME/taskflow-kimi" --workspace "$HOME/projects/demo"`。将宿主 ID 换成 `all` 可一次生成 28 个独立目录。

生成器只写指定的新位置。生成结果含本机路径，请勿公开。加载后用 `taskflow_pm_context` 核对宿主和项目，运行 `taskflow_open` 打开画布或读取文字摘要。生成入口默认按 stdio 进程隔离历史。复用同一进程，或在相同宿主和项目使用同一 `--profile`，会共享任务历史。参见[逐个宿主的导入步骤与历史共享范围](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/harnesses.md)。

## 在同一张拓扑上协作

**按节点使用工具**　为不同节点选取已登记的 Skills、指定本机 MCP 工具，或将工具请求交回主会话。工具默认关闭，须单独授权并批准当前版本的计划。技能文本和工具结果可交给节点模型。主会话代调须逐项核权，只回传必要的非敏感内容。可信本机工具按系统权限运行，可能访问沙箱外的文件和网络。参见[按节点使用 Skills 和插件](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/node-plugins.md)。

**模型授权**　经理指令要求每个新任务在首次定案前主动询问一次，说明可用模型、建议并发数和额度影响。已经答复本任务或明确授权整个当前会话时按原答复执行。新会话重新询问。拒绝或未获授权时保持模型节点关闭，可以由当前会话执行。计划审批和系统权限分别处理。

**静默执行与交付**　DSH 在执行节点或审查计划时，如需调用模型，会使用独立的临时模型会话，不登记桌面聊天。点击节点阅读中间文件。最终审核汇合所有终点，运行计划的集成检查。合并时在项目根目录写入 `output.md`，优先使用节点明确交付的同名报告，否则自动汇总。建议先预览，已有报告将随合并替换，回滚会恢复原文件。

**会话工作区**　Codex 按会话保存项目目录。先用 `taskflow_pm_context` 查询。用户指定项目后，可用 `taskflow_bind_workspace` 传入 `root` 绝对路径，再核对侧栏目录。存在未结束任务时会返回 `workspace_busy`。切换项目不会移动文件，切回原目录可查看原有历史。DSH 桌面插件仍使用主会话的项目目录。

**任务画布**　Codex 和 DSH 共用离线 elkjs 分层布局和直角连线。如果已有 A → B → C，画布默认省略 A → C。点击“展开 … 条连线”可原位查看全部依赖。节点详情、编辑器和执行时的上游输入始终保留完整依赖。拖动节点调整位置，点击或按 Enter 查看详情。刷新进度或用量时保留手动位置，自动排布支持撤销。

**最终集成测试**　Codex 和 DSH 在所有节点完成后检查组合产物，交付前复跑。请提供计划级 `required` 和 `tests`，用 `read` 覆盖所有 `file:相对路径` 和无文件终点的节点 ID，或配置 `TF_TEST_ROOT` 中固定摘要的可信 unittest。示例将两个输出拼接后与预期比较。仅写“测试通过”或只提交节点检查不能交付。声明式断言不执行应用代码，需验证真实行为时请使用可信测试套件。

```json
{"required":["joint"],"tests":[{"id":"joint","checks":[{"expr":{"op":"concat","args":[{"op":"read","key":"file:a.txt"},{"op":"read","key":"file:b.txt"}]},"expected":"AB"}]}]}
```

**Codex 自动审批**　已授权沙箱模型计划在后端按规则审批，仍须显式设置 `authorizeModels=true`。手动确认传 `confirm=true`。工作区授权、操作系统权限和最终交付不由此代批。

**DSH 自动审查**　提交计划后，当前会话自动展示拓扑。简单的本地常量节点走规则审查，其他计划会交给独立的只读审查会话，可能产生模型费用。审查模型会收到计划内容，请勿在计划中填写密钥。可通过 TF_REVIEW_MODEL 指定 DSH 已发现的 provider/model。若需手动确认，请明确要求传入 confirm=true。首次计划审查被拒或连续两次无有效回复时，未启动的任务转入只读重新规划。修订受阻时，主会话收到原因和可继续的节点。该流程不代批系统权限。

![模拟任务的依赖、验收结果与交付文件](https://raw.githubusercontent.com/tc-adventureking/Taskflow/v1.2.0/docs/graph-v1.png)

上图使用模拟数据。升级前请结束旧任务，停用同一宿主里的旧插件，并选择一种接入方式。1.x 不读取 0.x 的运行账本，原版见 [0.21.0-beta.2](https://github.com/tc-adventureking/Taskflow/tree/v0.21.0-beta.2)。

独立 Worker 的沙箱除获准使用的技能和工具结果外，仅复制该节点已批准的 files 原始快照、read 指定的完整 refs 和上游交付文件。行范围引用仅作为摘录传入。请显式声明构建配置、依赖模块与测试文件，不复制整个聊天目录。仍保留 2,000 文件 / 64 MiB 上限。

## 1.x 数据迁移

同一宿主、会话和项目路径下升级可以沿用 1.x 账本。将已结束的会话迁到另一项目或在 Codex、DSH 间迁移时，先退出使用相关账本的宿主，预检通过后再写入。迁移不转移凭据和工具授权。参见[迁移命令和冲突处理](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/migration.md)。

## 在 DSH 中安装

需要 DSH ≥ 0.3.0-rc.3、Node.js 22+ 和 Python 3.13+。Windows 使用 `python.exe`，macOS 和 Linux 使用 `python3`。必要时用 `TASKFLOW_PYTHON` 指定解释器绝对路径。在已初始化的桌面配置中安装。打开插件管理，添加 `dsh-taskflow-local@1.2.0`，或执行

```powershell
dsh plugin --profile desktop add dsh-taskflow-local@1.2.0
```

也可从发行页下载 TGZ 并在下载目录中执行下列命令。无需等待 Discover 收录。

```powershell
dsh plugin --profile desktop add .\dsh-taskflow-local-1.2.0.tgz
```

GitHub 源码入口为 `github:tc-adventureking/Taskflow#v1.2.0`。重新打开 DSH，在项目目录的主会话中调用 `taskflow_open`，从右侧新增标签页选择「任务拓扑」。项目目录来自 DSH 会话。侧栏通过 DSH 的受保护本地路由访问该会话，模型桥接另用带临时令牌的回环端口。

## 在 Codex 中安装

使用支持插件市场的 Codex CLI 和 Python 3.13+。在**要操作的项目根目录**启动 Codex。Windows 可从 GitHub 添加插件市场。

```powershell
codex plugin marketplace add tc-adventureking/Taskflow --ref v1.2.0
codex plugin add taskflow@taskflow-local --json
codex mcp list --json
$env:TASKFLOW_WORKSPACE = (Get-Location).Path
codex
```

macOS 和 Linux 在解压后的 [Harness Kit](https://github.com/tc-adventureking/Taskflow/releases/download/v1.2.0/Taskflow-v1.2.0-Harness-Kit.zip) 或源码根目录生成本地市场。选择项目外尚不存在的目录。更换解释器路径后请重新生成。

~~~sh
python3 -I -B tools/build_codex.py "$HOME/taskflow-market" &&
codex plugin marketplace add "$HOME/taskflow-market" &&
codex plugin add taskflow@taskflow-local --json &&
codex mcp list --json
~~~

安装后在已安装插件清单中核对 TaskFlow 的版本为 1.2.0，再回到项目启动 Codex。新会话可以从宿主传入的项目目录或可选的 `TASKFLOW_WORKSPACE` 初始化。两者都没有时，请在会话里指定项目目录并绑定。请只授权可信的本地项目目录，启动前核对实际路径。工具调用需要宿主传递 `_meta.threadId`，可视面板需要 MCP Apps 支持。缺少工具时只能在对话里规划。

## Windows 离线包

下载发行附件 `Taskflow-v1.2.0-Windows-x64.zip`，对照 `SHA256SUMS.txt` 核验后解压，内含 Python。进入解压目录执行，按需替换示例路径。项目目录须已存在，安装目录与数据目录使用独立空目录，三者互不嵌套。

```powershell
.\setup.cmd install D:\Apps\Taskflow --workspace D:\Projects\Demo --data D:\TaskflowData
.\setup.cmd verify D:\Apps\Taskflow
codex plugin marketplace add D:\Apps\Taskflow
codex plugin add taskflow-rewrite@taskflow-rewrite-local --json
```

DSH 用户只需前两步，然后用 `dsh plugin --profile desktop add` 加上安装结果中 `dsh` 字段的完整目录路径。离线包中的 DSH 使用安装时指定的目录。Codex 支持按会话绑定，安装时指定的项目路径可作为默认值。安装程序不会自动写入个人宿主配置。升级使用新版 `.\setup.cmd upgrade D:\Apps\Taskflow`，回退用 `.\setup.cmd rollback D:\Apps\Taskflow`。变更后重新安装所选宿主的本地插件以刷新缓存，确认版本后再继续。卸载前从宿主移除对应插件，再运行 `.\setup.cmd uninstall D:\Apps\Taskflow`，数据目录保留。

## 让 Agent 帮你安装

> 请先检查操作系统、Python 和宿主版本，列出将使用的项目目录、插件来源和现有同名安装。等我确认后，仅安装这个宿主的 TaskFlow，验证插件列表和会话绑定。不要开启模型服务或改动旧数据。

## 第一次使用

> 请用 TaskFlow 只规划一次库存修复。重复订单只扣一次库存。列出各节点的文件、依赖和验收标准，等我确认。

检查文件和预算后再批准，交付前复读结果。Windows 上的 npm 和 GitHub 插件将本地账本分别保存在 `%LOCALAPPDATA%\TaskFlow\v1\dsh` 和 `%LOCALAPPDATA%\TaskFlow\v1\codex`。其他系统参见[各平台的数据目录及构建说明](https://github.com/tc-adventureking/Taskflow/blob/v1.2.0/docs/platforms.md)。账本可能包含任务文本、文件内容和用量。请只绑定可信项目，避免将数据目录纳入项目。插件可在绑定目录读写文件，审批不能替代系统权限隔离。使用独立模型节点需有可用的本地 CLI 或模型服务，并单独获得授权。

## 开发与复核

各宿主共用 `p1/codex/plugins/taskflow/src`，DSH 适配位于 `windows/pack/dsh`，其他插件模板位于 `harnesses`。在仓库根目录使用 Python 3.13 和 Node.js 24 执行

```powershell
python -B tests/manager24.py
python -B tests/batch25.py
node tests/topology26.mjs
python -B frontend/build.py
python -B -m unittest discover -s tests
node tests/test_dsh_session_root.mjs
node tests/test_layered_panel.mjs
npm pack --ignore-scripts
python -B windows/build.py python-3.13.2-embed-amd64.zip Taskflow-Windows-x64.zip
```

离线构建会验证 [Python 嵌入包](https://www.python.org/ftp/python/3.13.2/python-3.13.2-embed-amd64.zip) 的 SHA-256。需要重编面板时运行 `python -B frontend/build.py`。模拟测试不覆盖双端桌面交互、真实模型效果或性能。
