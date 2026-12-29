"""Render standalone MCP client configurations for the offline TaskFlow builder."""

import json


# Host -> (relative filename, top-level section, extra fields on taskflow).
_JSON_CLIENTS = {
    'qcoder': ('.kiro/settings/mcp.json', 'mcpServers', {'transport': 'stdio'}),
    'kiro': ('.kiro/settings/mcp.json', 'mcpServers', {}),
    'cline': ('cline_mcp_settings.json', 'mcpServers', {}),
    'windsurf': ('mcp_config.json', 'mcpServers', {}),
    'qoder-cn': ('.qoder-cn/mcp.json', 'mcpServers', {}),
    'comate': ('.comate/mcp.json', 'mcpServers', {}),
    'devin': ('.devin/mcp_config.json', 'mcpServers', {}),
    'continue': ('.continue/mcpServers/mcp.json', 'mcpServers', {}),
    'trae': ('mcp.json', 'mcpServers', {}),
    'roo': ('.roo/mcp.json', 'mcpServers', {}),
    'kilocode': ('.kilocode/mcp.json', 'mcpServers', {}),
    'claude-desktop': ('claude_desktop_config.json', 'mcpServers', {}),
    'droid': ('.factory/mcp.json', 'mcpServers', {'type': 'stdio'}),
    'zed': ('settings.json', 'context_servers', {}),
}

# JSON permits literal characters that YAML can reject or treat as line breaks.
_YAML_ESCAPES = {
    code: f'\\u{code:04x}'
    for code in (*range(0x7f, 0xa0), 0x2028, 0x2029, 0xfffe, 0xffff)
}


def _yaml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).translate(_YAML_ESCAPES)


def _continue_yaml(command: str, args: list[str]) -> bytes:
    lines = [
        'name: "TaskFlow"',
        'version: "1.0.0"',
        'schema: "v1"',
        'mcpServers:',
        '  - name: "taskflow"',
        f'    command: {_yaml_string(command)}',
        '    args:' if args else '    args: []',
    ]
    lines.extend(f'      - {_yaml_string(arg)}' for arg in args)
    return ('\n'.join(lines) + '\n').encode('utf-8')


def client_files(host: str, command: str, args: list[str]) -> dict[str, bytes]:
    """Return relative filenames and UTF-8 contents for a complete launch command."""
    if host not in _JSON_CLIENTS:
        raise ValueError(f'unknown harness: {host!r}')
    filename, section, extra = _JSON_CLIENTS[host]
    server = {'command': command, 'args': args, **extra}
    config = {section: {'taskflow': server}}
    content = json.dumps(config, indent=2, ensure_ascii=False) + '\n'
    files = {filename: content.encode('utf-8')}
    if host == 'continue':
        # Keep the alternative outside the auto-discovery directory.
        files['alternatives/taskflow.yaml'] = _continue_yaml(command, args)
    elif host == 'kilocode':
        local = {'type': 'local', 'command': [command, *args]}
        files['.kilo/kilo.jsonc'] = (json.dumps({'mcp': {'taskflow': local}}, indent=2,
                                                 ensure_ascii=False) + '\n').encode()
    return files
