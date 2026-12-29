"""Static metadata preview for trusted administrators. No execution or authorization."""

import json
import os
from pathlib import Path
import re
import stat
import tomllib


_MAX_BYTES = 512 * 1024
_MAX_ENTRIES = 512
_MAX_ARGS = 128

_BUDDY_ROOT = "${CODEBUDDY_PLUGIN_ROOT}"

# Priority also determines which root placeholder belongs to a shared MCP file.
_MANIFESTS = (
    ("codex", ".codex-plugin/plugin.json", "${CODEX_PLUGIN_ROOT}"),
    ("claude", ".claude-plugin/plugin.json", "${CLAUDE_PLUGIN_ROOT}"),
    ("cursor", ".cursor-plugin/plugin.json", "${CURSOR_PLUGIN_ROOT}"),
    ("gemini", "gemini-extension.json", "${extensionPath}"),
    ("qoder", ".qoder-plugin/plugin.json", "${QODER_PLUGIN_ROOT}"),
    ("codebuddy", ".codebuddy-plugin/plugin.json", _BUDDY_ROOT),
    ("workbuddy", ".workbuddy-plugin/plugin.json", _BUDDY_ROOT),
    ("kimi", "kimi.plugin.json", None),
    ("kimi", ".kimi-plugin/plugin.json", None),
    ("qwen", "qwen-extension.json", "${extensionPath}"),
    ("antigravity", ".antigravity-plugin/plugin.json", "${PLUGIN_ROOT}"),
    ("agent-plugins", "plugin.json", "${PLUGIN_ROOT}"),
)

# Settings files can contain unrelated configuration. Only read mcpServers.
_MCP_SETTINGS = (
    (".kiro/settings/mcp.json", "kiro", None),
    (".qoder/settings.json", "qoder", None),
    (".qoder/settings.local.json", "qoder", None),
    (".qoder-cn/mcp.json", "qoder-cn", None),
    (".workbuddy/mcp.json", "workbuddy", _BUDDY_ROOT),
    (".codebuddy/mcp.json", "codebuddy", _BUDDY_ROOT),
    (".kimi-code/mcp.json", "kimi", None),
    (".kimi/mcp.json", "kimi", None),
    (".qwen/settings.json", "qwen", "${extensionPath}"),
    (".factory/mcp.json", "droid", None),
    (".comate/mcp.json", "comate", None),
    (".continue/mcpServers/mcp.json", "continue", None),
    (".devin/mcp_config.json", "devin", None),
    (".agents/mcp_config.json", "antigravity", None),
    (".roo/mcp.json", "roo", None),
    (".kilocode/mcp.json", "kilocode", None),
    ("mcp_config.json", "windsurf", None),
    ("cline_mcp_settings.json", "cline", None),
    ("claude_desktop_config.json", "claude-desktop", None),
)

_UNSAFE = re.compile(
    r"[\x00-\x1f\x7f$%{}]|![^!]+!|://|(?:^|[= ])~(?:[/\\]|$)"
    r"|(?:^|[/\\=:\s])\.\.(?:$|[/\\\s])"
    r"|(?:^|[^a-z0-9])(?:env(?:ironment)?|auth(?:orization)?|oauth|bearer|cookie|"
    r"headers?|credentials?|pass(?:word|wd)?|secret|token|key|api[-_]?key|"
    r"(?:access|refresh|auth|bearer|id)[-_]?token|client[-_]?secret|private[-_]?key)(?![a-z0-9])"
    r"|(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)[a-z0-9_-]{8,}"
    r"|eyJ[\w-]+\.[\w-]+\.[\w-]+",
    re.IGNORECASE,
)


def _link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _local(root, relative, *, directory=False):
    """Check every component before descending, including Windows junctions."""
    parts = relative.replace("\\", "/").split("/")
    if len(parts) > 32:
        raise ValueError
    components = [part for part in parts if part != "."]
    if not components:
        return None
    for part in components:
        if (part in ("", "..") or ":" in part or "\0" in part
                or part.endswith((" ", "."))
                or (os.name == "nt" and os.path.isreserved(part))):
            raise ValueError
    path = root
    for part in components:
        path = path / part
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        if _link(info):
            raise ValueError
    if directory:
        return path if stat.S_ISDIR(info.st_mode) else None
    if not stat.S_ISREG(info.st_mode):
        return None
    if info.st_nlink > 1:
        raise ValueError
    return path


def _candidate(root, relative, *, directory=False):
    try:
        return _local(root, relative, directory=directory)
    except ValueError:
        return None


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs) or len(obj) > _MAX_ENTRIES:
        raise ValueError
    return obj


def _jsonc(text):
    # Remove JSONC comments and optional trailing commas outside strings.
    def strip(match):
        part = match.group()
        if part.startswith('/*') and not part.endswith('*/'):
            raise ValueError
        return part if part.startswith('"') else ' '
    string = r'"(?:[^"\\]|\\.)*"'
    text = re.sub(string+r'|//[^\r\n]*|/\*.*?(?:\*/|\Z)',strip,text,flags=re.S)
    return re.sub(string+r'|,(?=\s*[}\]])',strip,text)


def _read(path):
    with path.open("rb") as stream:
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError
    text = data.decode("utf-8-sig")
    # Some fresh Antigravity profiles contain an empty placeholder. This is
    # not a manifest and must not hide the other skills in the same folder.
    if path.name=='mcp_config.json' and not text.strip():
        return {}
    if path.suffix == '.toml':
        return tomllib.loads(text)
    if path.suffix=='.jsonc' or path.name in ('opencode.json','kilo.json','settings.json') or path.parent.name=='.vscode':
        text = _jsonc(text)
    doc = json.loads(text, object_pairs_hook=_object)
    if not isinstance(doc, dict):
        raise ValueError
    return doc


def _argument(value, root, token):
    if not isinstance(value, str) or len(value) > 8192:
        raise ValueError
    if token == _BUDDY_ROOT:
        # Normalize the alias before checking paths or expanding the trusted root.
        value = value.replace("${PLUGIN_ROOT}", token)
    check = value.replace(token, ".") if token else value
    if _UNSAFE.search(check):
        raise ValueError
    # Inspect only package-relative paths. Never look up executables on PATH.
    path = check.split("=", 1)[-1]
    if path.startswith(("\\", "//")):
        raise ValueError
    if ("/" in path or "\\" in path or "." in path) and not (
        path.startswith("/") or re.match(r"^[a-zA-Z]:[/\\]", path)
    ):
        _local(root, path.rstrip("/\\"))
    return value.replace(token, str(root)) if token else value


def _server(spec, root, token, opencode):
    if not isinstance(spec, dict) or spec.get("enabled", True) is not True:
        raise ValueError
    # Whitelist fields so env, headers, auth, URL transports and extensions fail closed.
    allowed = {"command", "type", "enabled", "timeout"}
    if "timeout" in spec and type(spec["timeout"]) not in (int, float):
        raise ValueError
    if opencode:
        argv = spec.get("command")
        if spec.get("type") != "local" or not isinstance(argv, list) or not argv:
            raise ValueError
        command, *args = argv
    else:
        allowed.add("args")
        if spec.get("type", "stdio") != "stdio":
            raise ValueError
        command, args = spec.get("command"), spec.get("args", [])
    if spec.keys() - allowed or not isinstance(command, str) or not command.strip():
        raise ValueError
    if not isinstance(args, list) or len(args) > _MAX_ARGS:
        raise ValueError
    return {
        "command": _argument(command, root, token),
        "args": [_argument(arg, root, token) for arg in args],
    }


def _inspect(folder):
    info = folder.lstat()
    if _link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError
    root = folder.resolve(strict=True)
    host, name, token = "", root.name, None
    skills, servers, unsupported = {}, {}, set()
    remaining = _MAX_ENTRIES

    def count():
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            raise ValueError

    def collect(mapping, placeholder=None, *, opencode=False):
        if not isinstance(mapping, dict):
            raise ValueError
        for key, spec in mapping.items():
            count()
            if not key.strip() or len(key) > 256 or key in unsupported:
                continue
            try:
                server = _server(spec, root, placeholder, opencode)
            except (ValueError, OSError):
                server = None
            if server is None or (key in servers and servers[key] != server):
                servers.pop(key, None)
                unsupported.add(key)
            else:
                servers[key] = server

    # Apply the same format restrictions when a manifest references a settings file.
    settings = {root / relative: kind for relative, kind, _ in _MCP_SETTINGS}
    if root.parent.name=='.kiro' and root.name=='settings':
        settings[root/'mcp.json'] = 'kiro'

    def read_servers(path, placeholder):
        doc = _read(path)
        kind = settings.get(path)
        if kind is None:
            collect(doc.get("mcpServers", doc.get("servers", {
                k: v for k, v in doc.items() if k != "$schema"
            })), placeholder)
            return

        mapping = doc.get("mcpServers", {})
        if not isinstance(mapping, dict):
            raise ValueError
        if kind == "kiro":
            # Only QCoder's explicit stdio marker is equivalent to Kiro's default.
            # Leave any other transport in place for the field allowlist to reject.
            for spec in mapping.values():
                if isinstance(spec, dict) and spec.get("transport") == "stdio":
                    kind = "qcoder"
                    del spec["transport"]
        collect(mapping, placeholder)
        return kind

    referenced = set()
    for kind, relative, placeholder in _MANIFESTS:
        path = _candidate(root, relative)
        if path is None:
            continue
        manifest = _read(path)
        if kind=='agent-plugins' and manifest.get('$schema')=='https://antigravity.google/schemas/v1/plugin.json':
            kind = 'antigravity'
        if not host:
            host, token = kind, placeholder
            name = manifest.get("name", name)
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValueError
        mcp = manifest.get("mcpServers", {})
        if isinstance(mcp, str):
            if not mcp.endswith(".json"):
                raise ValueError
            source = _local(root, mcp)
            if source is None:
                raise ValueError
            if source not in referenced:
                read_servers(source,placeholder)
                referenced.add(source)
        else:
            collect(mcp,placeholder)

    if root.name=='.codex':
        config = _candidate(root,'config.toml')
        if config is not None:
            host = host or 'codex'
            collect(_read(config).get('mcp_servers',{}))

    for relative in ('settings.json','settings.local.json','.zed/settings.json'):
        if relative=='settings.local.json' and root.name!='.qoder':
            continue
        config = _candidate(root,relative)
        if config is None or config in referenced:
            continue
        doc = _read(config)
        if root.name in ('.qwen','.qoder') and relative!='.zed/settings.json':
            host = host or root.name[1:]
            collect(doc.get('mcpServers',{}))
        elif 'context_servers' in doc:
            host = host or 'zed'
            collect(doc['context_servers'])

    for relative, kind in (
        (".mcp.json", "mcp"), ("mcp.json", "mcp"),
        (".vscode/mcp.json", "vscode"), ("opencode.json", "opencode"), ("opencode.jsonc", "opencode"),
        ("kilo.json", "kilocode"), ("kilo.jsonc", "kilocode"),
        (".kilo/kilo.json", "kilocode"), (".kilo/kilo.jsonc", "kilocode"),
    ):
        path = _candidate(root, relative)
        if path is None or path in referenced:
            continue
        if kind in ("opencode","kilocode"):
            host = host or kind
            mcp = _read(path).get("mcp", {})
            collect(mcp["servers"] if isinstance(mcp,dict) and isinstance(mcp.get("servers"),dict)
                    and "command" not in mcp["servers"] else mcp, opencode=True)
        else:
            detected = read_servers(path, token if kind == "mcp" else None)
            host = host or detected or kind

    for relative, _, placeholder in _MCP_SETTINGS:
        path = _candidate(root, relative)
        if path is None or path in referenced:
            continue
        if relative=="mcp_config.json" and host=="antigravity":
            placeholder = token
        kind = read_servers(path, placeholder)
        host = host or kind

    if _candidate(root,"SKILL.md") is not None:
        skills[root.name] = "SKILL.md"
    for group in ("skills", "commands"):
        base = _candidate(root, group, directory=True)
        if base is None:
            continue
        with os.scandir(base) as entries:
            for entry in entries:
                count()
                if "\\" in entry.name:
                    continue
                if group == "skills":
                    key, relative = entry.name, f"skills/{entry.name}/SKILL.md"
                elif entry.name.endswith(".md") and len(entry.name) > 3:
                    key, relative = entry.name[:-3], f"commands/{entry.name}"
                else:
                    continue
                if _candidate(root, relative) is not None:
                    skills.setdefault(key, relative)

    return {
        "host": host or "skills",
        "name": name,
        "skills": dict(sorted(skills.items())),
        "servers": servers,
        "unsupported": sorted(unsupported),
    }


def inspect_package(folder: Path) -> dict:
    """Preview an existing local plugin without reading Markdown or running code."""
    try:
        return _inspect(Path(folder))
    except (OSError, ValueError, RecursionError, OverflowError):
        # Raise outside the handler so no parser or filesystem exception is retained.
        pass
    raise ValueError("Invalid or oversized plugin package")
