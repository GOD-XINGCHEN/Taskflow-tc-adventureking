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
    (".trae/mcp.json", "trae", None),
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


def _inspect(folder, *, by_host):
    info = folder.lstat()
    if _link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError
    root = folder.resolve(strict=True)
    manifest_host, token = None, None
    manifest_names = {}
    skills, groups = {}, {}
    remaining = _MAX_ENTRIES

    def count():
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            raise ValueError

    def collect(owner, mapping, placeholder=None, *, opencode=False):
        if not isinstance(mapping, dict):
            raise ValueError
        # Preview conflicts are local to a host. Export still selects by server
        # name alone, so conflicting definitions across hosts must fail closed.
        if not by_host and groups:
            owner = next(iter(groups))
        servers, unsupported = groups.setdefault(owner, ({}, set()))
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
    settings = {root / relative: (kind, placeholder) for relative, kind, placeholder in _MCP_SETTINGS}
    # Installed scans start in the settings directory itself. Match the full
    # directory suffix so e.g. an unrelated "settings" folder isn't Kiro.
    for relative, kind, placeholder in _MCP_SETTINGS:
        config = Path(relative)
        if config.parent.parts and root.match(config.parent):
            settings[root / config.name] = (kind, placeholder)
    if root.parent.name == ".config" or root.parent == Path(os.getenv("XDG_CONFIG_HOME") or "."):
        if root.name == "devin":
            settings[root / "mcp_config.json"] = ("devin", None)
        elif root.name == "agents":
            settings[root / "mcp_config.json"] = ("antigravity", None)
    if root == Path(os.getenv("KIMI_CODE_HOME") or "."):
        settings[root / "mcp.json"] = ("kimi", None)

    def read_servers(path, placeholder, owner=None):
        doc = _read(path)
        kind, default_placeholder = settings.get(path, (None, None))
        if kind is None:
            collect(owner or "mcp", doc.get("mcpServers", doc.get("servers", {
                k: v for k, v in doc.items() if k != "$schema"
            })), placeholder)
            return

        mapping = doc.get("mcpServers", {})
        if not isinstance(mapping, dict):
            raise ValueError
        if kind == "kiro" and mapping:
            # Only QCoder's explicit stdio marker is equivalent to Kiro's default.
            # Leave any other transport in place for the field allowlist to reject.
            for key, spec in mapping.items():
                host = kind
                if isinstance(spec, dict) and spec.get("transport") == "stdio":
                    host = "qcoder"
                    del spec["transport"]
                collect(owner or host, {key: spec}, placeholder or default_placeholder)
            return
        collect(owner or kind, mapping, placeholder or default_placeholder)

    referenced = set()
    for kind, relative, placeholder in _MANIFESTS:
        path = _candidate(root, relative)
        if path is None:
            continue
        manifest = _read(path)
        if kind=='agent-plugins' and manifest.get('$schema')=='https://antigravity.google/schemas/v1/plugin.json':
            kind = 'antigravity'
        if not manifest_host:
            manifest_host, token = kind, placeholder
        name = manifest.get("name", root.name)
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValueError
        manifest_names.setdefault(kind, name)
        mcp = manifest.get("mcpServers", {})
        if isinstance(mcp, str):
            if not mcp.endswith(".json"):
                raise ValueError
            source = _local(root, mcp)
            if source is None:
                raise ValueError
            if source not in referenced:
                read_servers(source, placeholder, kind)
                referenced.add(source)
        else:
            collect(kind, mcp, placeholder)

    if root.name=='.codex' or root == Path(os.getenv('CODEX_HOME') or '.'):
        config = _candidate(root,'config.toml')
        if config is not None:
            collect('codex', _read(config).get('mcp_servers',{}))

    for relative in ('settings.json','settings.local.json','.zed/settings.json'):
        if relative=='settings.local.json' and root.name!='.qoder':
            continue
        config = _candidate(root,relative)
        if config is None or config in referenced:
            continue
        if config in settings:
            read_servers(config, None)
            continue
        doc = _read(config)
        if 'context_servers' in doc:
            collect('zed', doc['context_servers'])

    for relative, kind in (
        (".mcp.json", "mcp"), ("mcp.json", "vscode" if root.name == ".vscode" else "mcp"),
        (".vscode/mcp.json", "vscode"), ("opencode.json", "opencode"), ("opencode.jsonc", "opencode"),
        ("kilo.json", "kilocode"), ("kilo.jsonc", "kilocode"),
        (".kilo/kilo.json", "kilocode"), (".kilo/kilo.jsonc", "kilocode"),
    ):
        path = _candidate(root, relative)
        if path is None or path in referenced:
            continue
        if kind in ("opencode","kilocode"):
            mcp = _read(path).get("mcp", {})
            nested = mcp.get("servers") if isinstance(mcp, dict) else None
            # A direct server named "servers" can be remote and have no command.
            # Field names can also be server names in a mapping of objects.
            if isinstance(nested, dict) and (
                nested.keys().isdisjoint({"command", "type", "url", "enabled", "timeout"})
                or all(isinstance(spec, dict) for spec in nested.values())
            ):
                mcp = nested
            collect(kind, mcp, opencode=True)
        elif kind == "mcp":
            read_servers(path, token, manifest_host)
        else:
            read_servers(path, None, kind)

    for relative, _, placeholder in _MCP_SETTINGS:
        path = _candidate(root, relative)
        if path is None or path in referenced:
            continue
        if relative=="mcp_config.json" and manifest_host=="antigravity":
            read_servers(path, token, manifest_host)
        else:
            read_servers(path, placeholder)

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

    if not groups:
        groups["skills"] = ({}, set())
    primary_name = manifest_names.get(manifest_host, root.name)
    packages = [{
        "host": owner,
        "name": manifest_names.get(owner, primary_name),
        "skills": {},
        "servers": servers,
        "unsupported": sorted(unsupported),
    } for owner, (servers, unsupported) in groups.items()]
    # Root skills belong to the primary package and should appear only once.
    packages[0]["skills"] = dict(sorted(skills.items()))
    return packages


def _inspect_packages(folder: Path, *, by_host):
    try:
        return _inspect(Path(folder), by_host=by_host)
    except (OSError, ValueError, RecursionError, OverflowError):
        # Raise outside the handler so no parser or filesystem exception is retained.
        pass
    raise ValueError("Invalid or oversized plugin package")


def inspect_package(folder: Path) -> dict:
    """Preview an existing local plugin without reading Markdown or running code."""
    return _inspect_packages(folder, by_host=False)[0]
