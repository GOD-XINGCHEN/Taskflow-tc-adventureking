# 本地跨平台构建与验证

源码使用 Python 3.13 或更新版本。DSH 适配器和宿主测试使用 Node.js 22 或更新版本。生成插件不包含解释器、账户、模型或个人配置。以下命令只会在目标目录生成文件，不会注册插件。

## Codex

Windows 可继续使用发行市场的 python.exe 入口。Linux 或 macOS 使用对应系统上的 Python 生成本地市场，命令写入当前解释器的绝对路径。更换系统或移动解释器后请在新的目标目录重新生成。市场目录和 TaskFlow 数据目录均应放在工作区之外。

~~~sh
python3 -I -B tools/build_codex.py "$HOME/taskflow-market"
~~~

将输出目录作为本地市场源。市场名称为 taskflow-local，插件名称为 taskflow。宿主需要传递 threadId。没有传递当前目录时，用 taskflow_bind_workspace 绑定绝对目录。

## DSH

仓库根目录是 DSH 插件的 npm 包根目录，名称为 dsh-taskflow-local。生成包可使用 npm pack --offline --ignore-scripts。Windows 使用 python.exe，Linux 和 macOS 使用 python3。桌面应用的 PATH 找不到 Python 时，在宿主进程环境里设置 TASKFLOW_PYTHON 为已有解释器的绝对路径。Windows 离线安装继续使用 runtime.json 指向的内置解释器。

## 数据与进程

| 系统 | 数据根目录 | 进程识别 |
| --- | --- | --- |
| Windows | %LOCALAPPDATA%\TaskFlow\v1 | Win32 进程创建时间 |
| Linux | $XDG_DATA_HOME/TaskFlow/v1，未设置或为相对路径时使用 ~/.local/share/TaskFlow/v1 | /proc 中的启动信息 |
| macOS | ~/Library/Application Support/TaskFlow/v1 | libproc 返回的启动时间 |

两个宿主使用各自的 codex 或 dsh 子目录。已有 1.x 数据可按[迁移说明](migration.md)指定原目录。多宿主可同时运行，工作区与数据目录不可互相包含。

模型节点需要本次任务的用户授权。Codex CLI 可使用 PATH 中的标准可执行文件或 TF_CODEX_BIN 指定的绝对路径。该入口须为独立的普通文件，Unix 下使用可执行的 codex，Windows 下使用 codex.exe。符号链接不通过检查。临时 CODEX_HOME 隔离插件和 MCP 配置。

Windows 使用 Job Object。Linux 和 macOS 使用独立进程组与监控管道，取消或宿主异常退出时清理同组子进程。主动脱离进程组的程序不受该机制约束。可信本地脚本工具应由管理员在项目外部署。需要 Windows Sandbox 的 app-server 工具授权仅支持 Windows，不会回退到无沙箱执行。

进程访问被拒绝、启动时间不可读或 PID 身份无法核实时，TaskFlow 会保留节点目录和待退出状态，待进程退出或确认 PID 已被复用后再清理。Windows 读取技能时会拒绝重解析点，包括目录联接。若技能路径被拒绝，请选择普通目录中的原始文件。

## 复核

在源码根目录执行以下离线测试。平台专属用例会在其他系统跳过。模型协议和失败重试测试使用模拟服务。桌面 UI 测试还需要本机已存在的 Playwright Core 和浏览器。

~~~sh
python3 -B -X utf8 -m unittest discover -s tests -v
node tests/test_dsh_portable.mjs
node tests/test_dsh_session_root.mjs
node tests/test_dsh_models.mjs
~~~

### 本机压力测试

以下脚本使用临时目录和合成账本，不访问日常任务或调用模型。Windows 可以将命令中的 `python3` 换成 `python`。

~~~sh
python3 -I -B tests/probe_migration_stress.py --rows 4096 --kib 16
python3 -I -B tests/probe_stdio_stress.py --clients 8 --warmup 100 --rounds 6000 --intervals 10
~~~

迁移脚本比较预检、首次导入、重复导入，逐表双向比对任务、绑定和位置，并检查 SQLite 完整性。`python_peak_mib` 仅计入 tracemalloc 跟踪的 Python 分配，未计入 SQLite 原生缓存和操作系统缓存。

stdio 脚本在 Windows 或 Linux 启动共享账本的 Codex 与 DSH 服务进程，检查跨会话访问拒绝。每轮每个进程读取历史、状态和面板记录各一次，计数不含预热。采样包含常驻内存及句柄数或文件描述符数。可用 `--deadline` 限制负载运行秒数。

相关接口参考 [Linux proc_pid_stat(5)](https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html)、[Apple proc_info.h](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/proc_info.h) 和 [XDG Base Directory](https://specifications.freedesktop.org/basedir-spec/latest/)。
