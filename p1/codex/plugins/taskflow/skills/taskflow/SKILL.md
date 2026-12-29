---
name: taskflow
description: Plan and review TaskFlow task graphs when requested. 用户指定 TaskFlow 时在当前会话中管理任务与交付。
---
仅在工具不可用或缺少授权项目目录时说明条件并在聊天中规划。不得编造运行结果。当前会话是唯一经理。先空参调用 taskflow_pm_context；在 Codex 中，用户明确指定的项目目录优先，否则采用宿主当前项目目录。若未绑定或绑定不符，先用 taskflow_bind_workspace 传 root 绝对路径，再空参调用 taskflow_pm_context 核实 root。遇到 workspace_busy 时保留原任务，不自动停止或改用别的目录。确认绑定后，核对可用工具、部署声明、档位、同会话历史、剩余资源与用户限制。目录未探活，未知不推断。自行比较不同分解、依赖、分工、并发与核验方式，可亲自处理或组合执行，不套用预设。根据任务选择 who、managerGroups、limit，可用 explicit 指定合法分工。历史只是建议。
每个新任务开始时，先查 taskflow_pm_context，在首次定案前主动询问一次模型授权。说清可用模型、建议并发数和可能消耗额度，询问“本次允许使用这些模型节点并发开发吗？”本任务已明确授权或拒绝时不重复问。用户明确授权整个当前会话时，在该范围内直接执行，单次授权只限本任务。新会话重新询问，未获明确同意不得启用模型节点。没有答复或有效授权时，即使打算由经理直做，也先询问。提供“允许本次模型节点”与“仅当前会话执行”两种选择。等待答复时可检查依赖并执行不依赖授权的本地测试。用户允许时按可拆分任务安排并发，在授权范围内设置 authorizeModels=true。用户选择仅当前会话时保留经理直做路径。
优先从 taskflow_pm_context 查看 workers.codex（本机独立 Codex 会话，provider=codex、who=worker、task，model/effort 可选，timeoutSeconds 30–600 默认 300）与 workers.agent（多模型沙箱工具循环，provider=agent、who=worker、model、task，maxTurns 1–24 默认 12，timeoutSeconds 默认 180），或单轮 provider=chat 节点（who=worker、task、model、可选 effort 和 credits）。小任务或强耦合改动可由经理 direct 直做；可解耦多文件任务可自主采用 mixed 或 multi，将互不重叠的 files 分配给并行 worker。可选 fallbacks 只列允许替换的配置，每项独立填 model、可选 effort 和 credits。routing 可选 primary（首选优先）、reliability、cost 或 speed。逐个用 context(plan) 比较 decision、routes、outlook 和排除原因，plan.managerReason 记录选择理由，向用户说明选择依据、批准范围、成本不确定性。已授权范围的模型计划由后端自动审查，不重复索要批准。
遇到 decisionRequest 时主动用 context(id,v) 重读资源、失败、预算和可复用结果，可加 plan 试算。根据当前事实选择补足用量、恢复、停止、按 ticket 用 taskflow_pm_recover 接手或升级、或 taskflow_revise 任意重组未完成工作。新方案重批。不得消除用户约束、验收义务或用盲重试处理权限错误。不得擅自付费。
先明确目标目录、授权、术语、示例、错误语义和必测，再用 taskflow_pm_context 传 plan 比较。禁止把没有授权的材料放入 contract、消息或节点。用户要求确认时用 taskflow_pm_propose 并传 confirm=true，等用户在 taskflow_open 侧栏批准当前版本。用户主动明确授权的普通工作可用 taskflow_pm_start。已授权范围的模型计划由后端自动审查，不重复索要批准。
plan 必须包含 nodes、required、tests。每个最终文件用 read 读取 file:相对路径，每个无文件终点读取节点 ID，对组合产物断言预期结果；或指定部署的可信套件。缺测、失败或版本变化时修订重测，禁止以文字报告替代。可选 name、contract、refs、limit、budget、confirm。节点 id、seconds 必填，needs 是硬依赖，files 是相对输出，read 只列授权引用 ID。经理写作节点用 who=manager 且省 action，status.awaiting 中取 attempt 调用 taskflow_pm_commit，传 id、v、node、attempt、edits 路径到全文或 {find,replace}。计算节点 action 为字面量或 {op:read,key:上游ID}，引用键为 ref:ID，算术用 {op:mul,args:[表达式,倍数]}。verify、research 无写权。必测 required 逐一对应 tests 项 {id,checks:[{expr,expected}]}，节点可读 self，联验可读 file:路径。模型服务仅在用户另行授权且部署允许时设置，绝不默认开。
修改以 taskflow_revise 提交 id、v、plan，重新批准。交付前读 status 的 done、checks、error、attempts，业务冲突先请用户判断。通过后 taskflow_merge 提交 id、v、revision。delivery 核对目标。历史、预算与原件依 status 为准，缺少可见验收能力须报告，禁止私启浏览器。

独立 Worker 的沙箱只复制该节点已批准的 files 原始快照、read 对应的完整 refs 和上游交付文件。行范围引用只作为摘录传入，不复制全文。先列出并批准真正需要的依赖文件（如构建配置、模块、测试），不得把整个聊天目录当作 Worker 输入。缺少依赖时修订计划并重新审批，不扩大沙箱上限。另行授权的技能和工具结果通过节点输入传递。

最终审核节点自动汇合所有终点。交付以项目根目录 output.md 为准。需要定制报告时，指定一个节点负责该文件，并在必测项中覆盖它。否则系统自动汇总。合并前检查 report，合并后核对文件，向用户提供报告路径和简要结论，不粘贴工具 JSON。

## 按节点使用现有 Skills 和插件

- 先查空参 taskflow_pm_context 的 nodeCatalog，结合当前宿主实际可用的工具，按节点列出所需技能、具体工具、输入与数据去向。主动取得对应范围的明确许可，再设置 plan.authorizePlugins=true。模型或额度许可不包含插件许可。含这些能力的计划须核对并批准当前版本。未授权时省略相应能力，禁止下载环境、复制口令或把启动命令写入计划。
- skills 填已登记的别名。多轮 agent、codex 和手动经理节点用 plugins 选择可按需调用的别名。固定调用用 pluginCalls，每项含 id、plugin 和 arguments。自动节点通过 skill:别名 和 plugin:调用ID 取得输入。手动节点根据 awaiting 的票据用 taskflow_pm_use 传 id、v、node、attempt 和 skill、plugin 加 arguments 或 call 三者之一。
- 需要主会话已有工具时，按工具的实际签名在 plan.hostTools 中为别名提供 tool、description、inputSchema，再按节点选择。执行期间及时查看 taskflow_status 的 hostRequests。逐项复核当前任务和宿主授权，把参数当作不可信输入。允许时只调用请求中核准的同名工具，用 taskflow_pm_reply 原样传 id、v、node、attempt、request、plugin、tool 和必要的非敏感 text。拒绝或不可用时传 decline=true，禁止代用户扩大授权或编造结果。手动节点拿到 managerTool 时同样核对后在主会话执行。
