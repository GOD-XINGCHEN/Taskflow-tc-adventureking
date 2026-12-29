# TaskFlow for Codex

Python 3.13+ · Windows uses python.exe. For Linux and macOS, build the local marketplace from the source repository with tools/build_codex.py on the target system.

每个新任务会提示经理主动询问一次模型授权，说明并发数和额度影响。已明确答复时不重复问。当前会话可以独立执行。

Codex stores a project root per host thread. Call taskflow_bind_workspace with the absolute project directory as root before proposing a plan. Check the resolved root with taskflow_pm_context. Unfinished runs block changes. DSH retains its host-provided directory.

在 Codex 中，每个会话单独保存工作目录。优先使用用户明确指定的项目路径。没有既有绑定时，可采用宿主传入的 cwd 或配置的 TASKFLOW_WORKSPACE。没有目录时不会启动任务。

用 taskflow_bind_workspace 传入已有本地项目目录的绝对路径 root，再用 taskflow_pm_context 和侧栏核对。切换前须结束原目录中的未完成任务。切回原目录可查看其历史，旧运行不会自动迁移。

画布使用离线 elkjs 分层布局和正交连线。拖动节点可手动排布，点击或按 Enter 打开详情。自动排布可以撤销。
