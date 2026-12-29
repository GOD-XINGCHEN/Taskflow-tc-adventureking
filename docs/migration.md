# Codex 与 DSH 的 TaskFlow 1.x 数据迁移

迁移前先退出使用这两份账本的宿主。仅使用自己可信的 TaskFlow 数据。任务正文、引用快照和交付记录可能含有项目内容。引擎不会从旧目录导入凭据、临时沙箱或工具授权。0.x 不适用。

## 原路径升级

同一宿主、会话和项目路径下，继续使用原有账本即可。使用市场版 Codex 或 npm 版 DSH 时，可把对应宿主的环境变量指向**含有 ledger.db 的已有绝对目录**。路径无效会终止启动，避免打开空历史。

| 变量 | 含义 |
| --- | --- |
| TASKFLOW_CODEX_STORE | Codex 1.x 数据目录 |
| TASKFLOW_DSH_STORE | DSH 1.x 数据目录 |
| TASKFLOW_LEGACY_ROOT | 旧 Codex 没有 thread_roots 表时，原来固定的项目绝对路径 |

离线安装仍使用安装时的 --store。设置变量后重启相应插件进程。用 taskflow_pm_context 核实项目位置，再用 taskflow_history 核对会话任务。DSH 项目目录由主会话提供。

## 迁移数据目录

从仓库根目录运行。下例是 PowerShell 预检，目录名仅作示例。默认只读。核对 runs、bindings、positions、new 后，给同一命令追加 --apply 才会提交。该命令也可直接从插件包的 src 中运行。

~~~powershell
$tool = 'p1/codex/plugins/taskflow/src/migrate.py'
python -I -B $tool D:\OldStore D:\NewStore
~~~

整库方式保持宿主、会话和项目路径不变。目标使用独立的空目录或已有的 TaskFlow 1.x 账本。来源与目标应在所有项目和插件目录之外。源账本只读，目标的任务、绑定和布局在同一个 SQLite 事务中提交。已有记录内容不同、绑定不同或布局相冲突时，整批拒绝。相同记录重跑会跳过。

大账本在同一个只读快照中先校验，再逐条复制任务和相应布局。开始复制后对源库的修改不进入本批数据。预检与正式导入是两次独立运行，各自读取当时的快照。

## 占用与中断恢复

两种迁移都检查所选源记录及**目标账本的全部会话**。遇到运行中、正在应用、被中断的任务，或尚有挂起操作、活动节点、待退出进程时，预检和写入均返回 `workspace_busy`。正式写入取得目标写锁后会重新检查。先在原宿主处理任务，等进程退出后再关闭宿主、重新预检。

首次建库先初始化空表，再导入数据。若进程中途退出，可对原目录重新执行预检和导入。仅有零字节 `ledger.db` 和可选的 SQLite 回滚日志时按空目录处理。保留所有 SQLite 日志文件。若旧账本需要回放日志，只读预检会报告 `ledger_needs_recovery`。用原宿主打开相应账本，待 SQLite 恢复后关闭宿主再重试。迁移不会自行改动源账本来恢复日志。

## 更换宿主、会话或项目路径

先将项目文件放在新目录。仅导入一个会话在指定旧路径下的已结束任务，六个参数需一起提供。--from-root 使用旧系统当时解析出的完整路径，大小写和分隔符要与原值一致。会话 ID 来自宿主，无需加 codex/ 或 dsh/ 前缀。可交换两端，也可在同一宿主内迁移。

~~~powershell
python -I -B $tool D:\OldStore D:\NewStore --from-host codex --from-session old-id --from-root 'D:\Work\旧项目' --to-host dsh --to-session new-id --to-root 'D:\Work\新项目'
~~~

支持 delivered、rolled_back、stopped、rejected。先在原宿主处理未完成的任务。工具保留任务 ID、用量、文件快照和面板位置，并为新的 Codex 会话写入绑定。迁移不会移动项目、修改宿主配置或自动执行任务。目标文件内容变化仍会显示 drift。确认后再让目标宿主使用新账本。
