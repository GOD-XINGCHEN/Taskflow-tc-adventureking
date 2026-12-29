"""Human-facing entry points shared by --list and the generated quick start."""
from deployment import HARNESSES, PLUGIN_HOSTS

# The first path is the primary entry point, not necessarily the file to copy.
TARGETS = {
    'claude': ('Claude Code', '.claude-plugin/plugin.json'),
    'gemini': ('Gemini CLI', 'gemini-extension.json'),
    'copilot': ('GitHub Copilot CLI', 'plugin.json'),
    'cursor': ('Cursor', '.cursor-plugin/plugin.json'),
    'qoder': ('Qoder', '.qoder-plugin/plugin.json'),
    'kimi': ('Kimi Code', 'kimi.plugin.json'),
    'workbuddy': ('WorkBuddy', '.workbuddy-plugin/plugin.json'),
    'codebuddy': ('CodeBuddy Code', '.codebuddy-plugin/plugin.json'),
    'qwen': ('Qwen Code', 'qwen-extension.json'),
    'antigravity': ('Google Antigravity', 'plugin.json'),
    'openclaw': ('OpenClaw', 'plugin.json'),
    'opencode': ('OpenCode', 'opencode.json'),
    'vscode': ('VS Code', '.mcp.json'),
    'qcoder': ('QCoder', '.kiro/settings/mcp.json'),
    'qoder-cn': ('Qoder CN', '.qoder-cn/mcp.json'),
    'kiro': ('Kiro', '.kiro/settings/mcp.json'),
    'cline': ('Cline', 'cline_mcp_settings.json'),
    'windsurf': ('Windsurf', 'mcp_config.json'),
    'trae': ('TRAE', 'mcp.json'),
    'roo': ('Roo Code', '.roo/mcp.json'),
    'kilocode': ('Kilo Code', '.kilo/kilo.jsonc'),
    'claude-desktop': ('Claude Desktop', 'claude_desktop_config.json'),
    'droid': ('Factory Droid', '.factory/mcp.json'),
    'zed': ('Zed', 'settings.json'),
    'continue': ('Continue', '.continue/mcpServers/mcp.json'),
    'comate': ('Baidu Comate', '.comate/mcp.json'),
    'devin': ('Devin Local', '.devin/mcp_config.json'),
    'stdio': ('Generic MCP client', 'mcp.json'),
}

NOTES = {
    'qcoder': 'In QCoder use Settings → MCP Servers or the project file. Keep transport set to stdio. '
              'Kiro reads the same filename. Do not install both entries under the same key.',
    'kiro': 'Use the workspace-level settings file. Check for a QCoder entry before merging.',
    'qoder': 'Keep .qoder-plugin and .mcp.json at the root. The optional ZIP is for local import.',
    'qoder-cn': 'Use the MCP settings editor to add the entry to ~/.qoder-cn/mcp.json.',
    'kimi': 'Use the plugin in Kimi Code. The plugin requires python3 (Windows: python.exe) on PATH. '
            'For a project-only setup, use .kimi-code/mcp.json instead. Older Kimi CLI uses ~/.kimi/mcp.json.',
    'workbuddy': 'For project configuration, merge .workbuddy/mcp.json into the matching workspace file. '
                 'Use the plugin directory only where local plugins are supported. Choose one method.',
    'codebuddy': 'For MCP-only setup, merge the taskflow entry from .codebuddy/mcp.json into the user MCP settings.',
    'copilot': 'Provide python3 on PATH (python.exe on Windows).',
    'openclaw': 'Use the Agent Plugins bundle with a local Gateway that can launch stdio servers. '
                'Provide python3 on PATH (python.exe on Windows).',
    'vscode': 'Use .vscode/mcp.json for the servers map or .mcp.json for mcpServers. Choose one.',
    'opencode': 'Use opencode-v1.json for clients expecting mcp.taskflow instead of mcp.servers.taskflow.',
    'continue': 'Use .continue/mcpServers/mcp.json or put alternatives/taskflow.yaml there. Choose one.',
    'zed': 'Add only the taskflow entry under context_servers in your Zed settings.',
    'trae': 'Use the MCP raw JSON editor in TRAE.',
    'kilocode': 'Use the mcp map in your project or user kilo.jsonc. Older clients may use .kilocode/mcp.json.',
}


def catalog():
    return [dict(id=host,name=TARGETS[host][0],entry=TARGETS[host][1],
                 kind='plugin' if host in PLUGIN_HOSTS else 'config') for host in HARNESSES]


def guide(host, *, archive=False):
    name, entry = TARGETS[host]
    action = ('Load the complete plugin directory, including hidden files. '
              'Keep its directory structure intact.' if host in PLUGIN_HOSTS else
              'Keep this directory in place. Add only the TaskFlow server to your existing configuration. '
              'Do not replace unrelated settings. Rebuild if the directory moves.')
    note = NOTES.get(host,'') if not archive or host not in ('workbuddy','codebuddy','kimi') else ''
    if archive and host=='kimi':
        note = 'Provide python3 on PATH (python.exe on Windows).'
    instructions = ' '.join(filter(None,(action,note)))
    return (f'# TaskFlow for {name}\n\n'
            f'Load `{entry}` using the host\'s plugin or MCP settings.\n\n{instructions}\n\n'
            'Use Python 3.13 or newer. Keep this package private. It contains local paths and is bound '
            'to the project selected at build time. Do not publish this package.\n\n'
            '1. Call `taskflow_pm_context` with no arguments. Check that '
            f'`host` is `{host}` and `root` is the intended project.\n'
            '2. Follow the [manager skill](skills/taskflow/SKILL.md). Ask about model access before planning. '
            'Get separate permission for plugin tools and workspace access.\n'
            '3. Use `taskflow_status` in clients without a visual panel. Inspect checks, the report '
            'and the current revision before merging. Verify `output.md` on disk.\n').encode()
