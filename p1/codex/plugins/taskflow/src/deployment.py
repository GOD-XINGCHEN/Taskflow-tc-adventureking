"""Platform defaults for the source plugins. Explicit offline settings take priority."""
import os
from pathlib import Path
import re
import sys
import uuid


# Stable IDs double as local store names and history namespaces. Even clients
# that read the same config format must not inherit each other's approvals.
PLUGIN_HOSTS = ('claude','gemini','copilot','cursor','qoder','kimi','workbuddy',
                'codebuddy','qwen','antigravity','openclaw')
CONFIG_HOSTS = ('opencode','vscode','qcoder','qoder-cn','kiro','cline','windsurf',
                'trae','roo','kilocode','claude-desktop','droid','zed','continue',
                'comate','devin','stdio')
HARNESSES = PLUGIN_HOSTS + CONFIG_HOSTS


def valid_profile(value):
    return isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}',value)


def fixed_session(opts):
    """A foreign MCP client may provide neither a thread ID nor a working directory."""
    if opts.plugin or opts.legacy_root:
        raise ValueError('ambiguous harness configuration')
    if not opts.root or not Path(opts.root).is_absolute() or opts.root.startswith(('\\\\','//')):
        raise ValueError('absolute local workspace required')
    root = Path(opts.root).resolve(strict=True)
    if not root.is_dir() or root.parent==root:
        raise ValueError('invalid workspace')
    base = data_root()
    store = Path(opts.store) if opts.store else base/opts.harness if base else None
    if not store or not store.is_absolute():
        raise ValueError('absolute data directory required')
    store = store.resolve()
    plugin = Path(__file__).resolve().parent.parent
    for a,b in ((root,store),(root,plugin),(store,plugin)):
        if a.is_relative_to(b) or b.is_relative_to(a):
            raise ValueError('workspace_overlap')
    if opts.profile is not None and not valid_profile(opts.profile):
        raise ValueError('invalid profile')
    opts.root,opts.store = str(root),store
    # Only the operator's launch settings may opt into history across processes.
    identity = 'profile/'+opts.profile if opts.profile else 'process/'+uuid.uuid4().hex
    return opts.harness+'/'+identity


def data_root(platform=None, env=None):
    platform = platform or sys.platform
    env = os.environ if env is None else env
    def absolute(name):
        value = env.get(name)
        if value and Path(value).is_absolute():
            return Path(value)
    if platform == 'win32':
        base = absolute('LOCALAPPDATA')
    elif platform == 'darwin':
        home = absolute('HOME')
        base = home/'Library/Application Support' if home else None
    elif platform.startswith('linux'):
        home = absolute('HOME')
        base = absolute('XDG_DATA_HOME') or (home/'.local/share' if home else None)
    else:
        raise ValueError('unsupported_platform')
    return base/'TaskFlow/v1' if base else None


def private_directory(path):
    # Restrict newly created directories only. Never chmod a user-selected directory.
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def codex_home():
    configured = os.environ.get('CODEX_HOME')
    if configured:
        path = Path(configured)
        return path if path.is_absolute() else None
    home = os.environ.get('USERPROFILE' if os.name=='nt' else 'HOME')
    return Path(home)/'.codex' if home and Path(home).is_absolute() else None
