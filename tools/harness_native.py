"""Build the host-specific files for offline TaskFlow plugins."""

import json
import os


_PLUGIN_ROOTS = {
    'qoder': '${QODER_PLUGIN_ROOT}',
    'workbuddy': '${CODEBUDDY_PLUGIN_ROOT}',
    'codebuddy': '${CODEBUDDY_PLUGIN_ROOT}',
    'kimi': '.',
    'qwen': '${extensionPath}',
    'antigravity': '${PLUGIN_ROOT}',
}


def _json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def _mcp(command: str, args: list[str], **options: str) -> dict:
    return {'mcpServers': {'taskflow': {'command': command, 'args': args, **options}}}


def _skill_body(skill: bytes) -> bytes:
    """Remove only a complete opening front matter block, preserving Markdown."""
    lines = skill.splitlines(keepends=True)
    if lines and lines[0].removeprefix(b'\xef\xbb\xbf').rstrip() == b'---':
        for index, line in enumerate(lines[1:], 1):
            if line.rstrip() == b'---':
                return b''.join(lines[index + 1:]).lstrip(b'\r\n')
    return skill


def native_files(host: str, command: str, args: list[str], version: str,
                 skill: bytes) -> dict[str, bytes]:
    """Return plugin-relative files. The caller packages the skill and runtime."""
    if host not in _PLUGIN_ROOTS:
        raise ValueError(f'unknown harness: {host}')

    plugin_args = args.copy()
    plugin_args[4] = f'{_PLUGIN_ROOTS[host]}/src/server.py'
    metadata = {'name': 'taskflow', 'version': version}
    if host == 'qwen':
        return {
            'qwen-extension.json': _json_bytes({
                **metadata, **_mcp(command, plugin_args), 'contextFileName': 'QWEN.md',
            }),
            'QWEN.md': _skill_body(skill),
        }

    metadata['description'] = 'TaskFlow plans dependencies, runs approved tasks and verifies outputs.'
    if host == 'antigravity':
        return {
            'plugin.json': _json_bytes({
                '$schema': 'https://antigravity.google/schemas/v1/plugin.json',
                **metadata, 'displayName':'TaskFlow',
            }),
            'mcp_config.json': _json_bytes(_mcp(command, plugin_args)),
        }
    if host == 'qoder':
        return {
            '.qoder-plugin/plugin.json': _json_bytes(metadata),
            '.mcp.json': _json_bytes(_mcp(command, plugin_args)),
        }

    # Standalone configurations use the original absolute executable and script.
    fallback = _json_bytes(_mcp(command, args))
    if host == 'kimi':
        python = 'python.exe' if os.name == 'nt' else 'python3'
        return {
            'kimi.plugin.json': _json_bytes({
                **metadata, 'skills': './skills/', **_mcp(python, plugin_args, cwd='./'),
            }),
            '.kimi-code/mcp.json': fallback,
            '.kimi/mcp.json': fallback,
        }

    return {
        f'.{host}-plugin/plugin.json': _json_bytes(metadata),
        'mcp.json': _json_bytes(_mcp(command, plugin_args)),
        f'.{host}/mcp.json': fallback,
    }
