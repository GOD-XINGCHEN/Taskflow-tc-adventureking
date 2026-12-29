"""Private attempt copy and declared UTF-8 output boundary."""
import hashlib
import os
import re
import shutil
from pathlib import Path

from planner import need, Refusal

LIMIT = 4_000_000
MAX_FILES = 2000
MAX_TOTAL_BYTES = 64 * 1024 * 1024
SENSITIVE_SKIP = {'.git', '.codex', '.ssh', '.env', '.npmrc', '.netrc', '.pypirc', 'auth.json',
                  'credentials', 'credentials.json', 'id_rsa', 'id_ed25519'}
SENSITIVE_PART = re.compile(r'(?i)^(?:secrets?|credentials?|id_rsa|id_ed25519|private[_-]?key)(?:\..*)?$')
SENSITIVE_FILE = re.compile(r'(?i)^(?:auth\.json|.*\.env(?:\..+)?|\.npmrc|\.netrc|\.pypirc|.*\.(?:pem|key|pfx|p12))$')
RAW_SECRET = re.compile(rb'(?i)\bbearer\s+[a-z0-9._~+/-]{12,}|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\b(?:ghp_|sk-)[\w-]{20,}')
CRED_PREFIX = r"""(?i)\b(?:password|passwd|api[_-]?key|access[_-]?token|secret|client[_-]?secret)\b["']?\s*[:=]\s*"""
TEXT_SECRET = re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\b(?:ghp_|sk-)[\w-]{20,}')
QUOTED_SECRET = re.compile(CRED_PREFIX + r"""["'][^"'\r\n]+["']""")
CONFIG_SECRET = re.compile(CRED_PREFIX + r'\S+')
CONFIG_EXTS = {'.txt', '.json', '.ini', '.toml', '.yaml', '.yml', '.conf', '.cfg', '.properties'}


def _contains_secret(path: Path, data: bytes) -> bool:
    if RAW_SECRET.search(data):
        return True
    if b'\0' in data:
        return False
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return False
    if TEXT_SECRET.search(text) or QUOTED_SECRET.search(text):
        return True
    if path.suffix.lower() in CONFIG_EXTS and CONFIG_SECRET.search(text):
        return True
    return False


def _sensitive(name):
    return (name.casefold() in SENSITIVE_SKIP or bool(SENSITIVE_PART.fullmatch(name))
            or bool(SENSITIVE_FILE.fullmatch(name)))


def _link(p):
    return p.is_symlink() or p.is_junction()


def _scan(directory):
    for path in directory.iterdir():
        if _link(path):
            continue
        if path.is_dir():
            yield from _scan(path)
        elif path.is_file():
            yield path


def _safe(directory):
    return not any(_link(p) for p in (directory, *directory.parents))


def validate_scope_path(directory, key):
    from core import clean
    path = clean(directory, key)
    need(not any(_sensitive(part) for part in key.split('/')), 'sensitive')
    return path


def prepare_sandbox(root: Path, sandbox_dir: Path, upstream_files: dict[str, str],
                    ref_files: dict[str, str] | None = None, *, declared_files: list[str],
                    output_bases: dict[str, str | None] | None = None):
    """Copy only approved outputs, full references and upstream artifacts.

    Line-range inputs stay in the job text; they must not become full file copies.
    Never enumerate the project root, which may be a broad chat directory.
    """
    need(_safe(sandbox_dir) and not sandbox_dir.resolve().is_relative_to(root.resolve()), 'path')
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    need(not any(sandbox_dir.iterdir()), 'sandbox_not_empty')
    baseline = {}
    total_bytes = 0

    def put(key, data):
        nonlocal total_bytes
        dest = validate_scope_path(sandbox_dir, key)
        need(not _contains_secret(dest, data), 'sensitive')
        need(len(data) <= LIMIT, 'size')
        need(len(baseline) < MAX_FILES, 'sandbox_limit')
        total_bytes += len(data)
        need(total_bytes <= MAX_TOTAL_BYTES, 'sandbox_limit')
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        baseline[key] = hashlib.sha256(data).hexdigest()

    # Overlay precedence is unchanged: produced upstream files win over bound
    # references, which win over an approved output's original contents.
    overlay = {**(ref_files or {}), **upstream_files}
    keys = list(dict.fromkeys([*declared_files, *overlay]))
    need(len({key.casefold() for key in keys}) == len(keys), 'path_conflict')
    need(len(keys) <= MAX_FILES, 'sandbox_limit')
    for key in keys:
        if key in declared_files:
            path = validate_scope_path(root, key)
        if key in overlay:
            value = overlay[key]
            need(isinstance(value, str), 'encoding')
            put(key, value.encode('utf8'))
        elif output_bases is not None:
            need(key in output_bases, 'scope')
            value = output_bases[key]
            if value is not None:
                need(isinstance(value, str), 'encoding')
                put(key, value.encode('utf8'))
        elif path.exists():
            need(path.is_file(), 'path_conflict')
            need(path.stat().st_nlink == 1, 'link')
            need(path.stat().st_size <= LIMIT, 'size')
            put(key, path.read_bytes())
    return baseline


def collect_outputs(sandbox_dir: Path, declared_files: list[str], baseline: dict[str, str]):
    from core import clean
    need(_safe(sandbox_dir), 'link')
    files, ignored = {}, []
    declared = {}
    for key in declared_files:
        path = clean(sandbox_dir, key)
        need(path.is_file(), 'missing_outputs')
        info = path.stat()
        need(info.st_nlink == 1, 'link')
        need(info.st_size <= LIMIT, 'size')
        declared[key.casefold()] = info
        try:
            files[key] = path.read_bytes().decode('utf8')
        except UnicodeDecodeError:
            raise Refusal('encoding') from None
    missing = {k: None for k in baseline if k not in files}
    aliases = {k.casefold(): k for k in missing}
    for path in _scan(sandbox_dir):
        key = path.relative_to(sandbox_dir).as_posix()
        missing.pop(key, None)
        if key in files:
            continue
        stat = path.stat()
        # A different spelling can refer to the same file on case-insensitive volumes.
        candidate = declared.get(key.casefold())
        if candidate is not None and os.path.samestat(stat, candidate):
            continue
        original = key
        if key not in baseline and stat.st_nlink == 1:
            alias = aliases.get(key.casefold())
            if alias in missing:
                other = sandbox_dir / alias
                try:
                    if _safe(other) and os.path.samestat(stat, other.stat()):
                        original = alias
                        del missing[alias]
                except OSError:
                    pass
        if (original not in baseline or stat.st_nlink != 1 or stat.st_size > LIMIT
                or hashlib.sha256(path.read_bytes()).hexdigest() != baseline[original]):
            ignored.append(key)
            if len(ignored) == 64:
                return files, ignored
    ignored.extend(list(missing)[:64 - len(ignored)])
    return files, ignored


def cleanup_sandbox(sandbox_dir: Path):
    if not _safe(sandbox_dir):
        return
    # Windows CLI caches can exceed MAX_PATH even when the attempt directory is short.
    if os.name=='nt':
        absolute = os.path.abspath(sandbox_dir)
        if not absolute.startswith('\\\\'):
            sandbox_dir = Path('\\\\?\\'+absolute)
    shutil.rmtree(sandbox_dir, ignore_errors=True)
