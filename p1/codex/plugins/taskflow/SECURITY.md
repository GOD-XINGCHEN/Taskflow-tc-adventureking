# Reporting security concerns / 安全反馈

Only register trusted local programs in `node-plugins.json`. They run as your OS user and can access files or the network. Review each tool and its data scope before approving a plan. Keep credentials in the original host. Rollback cannot undo external tool actions.

只在 `node-plugins.json` 登记可信本地程序。程序使用当前用户权限，能访问文件或网络。批准计划前请核对具体工具和数据范围，凭据保留在原宿主。回滚无法撤销外部工具的操作。

For a suspected vulnerability, use [GitHub private vulnerability reporting](https://github.com/tc-adventureking/Taskflow/security/advisories/new) if available. If the form is unavailable, open a [minimal issue](https://github.com/tc-adventureking/Taskflow/issues/new) requesting a private contact channel. Do not disclose the vulnerability in that issue.

Include the TaskFlow version, host and version, installation method, and affected component in your private report. Use synthetic examples. Never include credentials, raw chats, configuration backups, or private workspaces.

请优先使用上方 GitHub 私密漏洞报告入口。若不可用，请在公开 Issue 中只请求私密联系方式。请勿公开漏洞细节、密钥、原始会话、配置备份或私有项目文件。私下反馈时请附插件版本、宿主版本、安装方式和受影响的组件。
