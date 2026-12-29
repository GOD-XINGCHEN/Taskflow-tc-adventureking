"""Platform defaults for the source plugins. Explicit offline settings take priority."""
import os
from pathlib import Path
import sys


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
