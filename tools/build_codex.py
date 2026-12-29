"""Build an offline TaskFlow marketplace for the Python running this script."""

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import sys
import tempfile


ROOT = Path(__file__).absolute().parents[1]
MARKET = Path(".agents/plugins/marketplace.json")
PLUGIN = Path("plugins/taskflow")
MANIFEST = Path(".codex-plugin/plugin.json")
METADATA = ("NOTICE.txt", "README.md", "SECURITY.md", "LICENSE", ".codexignore")
SKIP_DIRS = {
    "__pycache__", "__macosx", "node_modules", "venv", "build", "dist",
    "cache", "logs", "tmp", "temp",
}
TREES = {
    "src": ("*.py", "board.html"),
    "skills/taskflow": ("*.md", "*.yaml", "*.yml"),
    "assets": ("*.svg", "*.png", "*.jpg", "*.jpeg", "*.webp", "*.gif", "*.ico"),
}


def checked_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    # Windows junctions and other reparse points can redirect directory walks.
    if stat.S_ISLNK(info.st_mode) or (
        os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"Refusing linked path: {path}")
    if not stat.S_ISDIR(info.st_mode) and (
        not stat.S_ISREG(info.st_mode) or info.st_nlink > 1
    ):
        raise ValueError(f"Expected a regular, unlinked file: {path}")
    return info


def directory(base: Path, relative: Path) -> Path:
    for part in relative.parts:
        base /= part
        if not stat.S_ISDIR(checked_stat(base).st_mode):
            raise NotADirectoryError(str(base))
    return base


def read_file(path: Path) -> bytes:
    checked_stat(path)
    return path.read_bytes()


def collect_tree(folder: Path, patterns: tuple[str, ...]) -> Iterator[Path]:
    for path in sorted(folder.iterdir()):
        if path.name.startswith((".", "~", "#")) or path.name.lower() in SKIP_DIRS:
            continue
        if stat.S_ISDIR(checked_stat(path).st_mode):
            yield from collect_tree(path, patterns)
        elif any(path.match(pattern, case_sensitive=False) for pattern in patterns):
            yield path


def local_mcp(data: bytes) -> bytes:
    config = json.loads(data)
    server = config["mcpServers"]["taskflow"]
    if not isinstance(server, dict):
        raise ValueError("Expected a taskflow server in .mcp.json")
    if not isinstance(server.get("cwd"), str) or not isinstance(server.get("args"), list):
        raise ValueError("Expected taskflow cwd and args in .mcp.json")
    # Resolving a venv's executable symlink would select its base interpreter.
    server["command"] = os.path.abspath(sys.executable)
    env_vars = server.setdefault("env_vars", [])
    if not isinstance(env_vars, list):
        raise ValueError("Expected an env_vars array in .mcp.json")
    for name in ("HOME", "XDG_DATA_HOME"):
        if name not in env_vars:
            env_vars.append(name)
    return (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def collect_files(source: Path) -> dict[Path, bytes]:
    market = directory(source, MARKET.parent) / MARKET.name
    plugin = directory(source, PLUGIN)
    manifest = directory(plugin, MANIFEST.parent) / MANIFEST.name
    files = {MARKET: read_file(market), PLUGIN / MANIFEST: read_file(manifest)}
    files[PLUGIN / ".mcp.json"] = local_mcp(read_file(plugin / ".mcp.json"))
    for name in METADATA:
        files[PLUGIN / name] = read_file(plugin / name)
    for tree, patterns in TREES.items():
        folder = directory(plugin, Path(tree))
        for path in collect_tree(folder, patterns):
            files[PLUGIN / path.relative_to(plugin)] = path.read_bytes()

    for name in ("src/server.py", "src/board.html", "skills/taskflow/SKILL.md", "assets/icon.svg"):
        if PLUGIN / name not in files:
            raise FileNotFoundError(str(plugin / name))
    return files


def check_output(target: Path, source: Path) -> None:
    if target.is_relative_to(source):
        raise ValueError(f"Output is inside the source marketplace: {target}")
    base = Path.cwd()
    if not target.is_relative_to(base):
        base = Path(target.anchor)
    source_info = source.stat()
    for part in target.relative_to(base).parts:
        base /= part
        try:
            info = checked_stat(base)
        except FileNotFoundError:
            return
        # A different spelling (e.g. a short Windows name) can denote the same tree.
        if os.path.samestat(info, source_info):
            raise ValueError(f"Output is inside the source marketplace: {target}")
    raise FileExistsError(f"Output already exists: {target}")


@contextmanager
def staged_output(target: Path, *, archive: bool = False) -> Iterator[Path]:
    """Build out of sight. Only a finished bundle may occupy the output name."""
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".tf-") as staging:
        candidate = Path(staging) / "bundle"
        if not archive:
            candidate.mkdir(mode=0o700)
        yield candidate
        if os.path.lexists(target):
            raise FileExistsError(f"Output already exists: {target}")
        if archive and os.name != "nt":
            os.link(candidate, target)
        else:
            os.rename(candidate, target)


def build(output: Path) -> None:
    source = directory(ROOT, Path("p1/codex"))
    target = Path(os.path.abspath(output))
    check_output(target, source)
    # Finish reading and validating the small bundle before creating anything.
    files = collect_files(source)
    with staged_output(target) as candidate:
        for relative, data in files.items():
            path = candidate / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new marketplace directory")
    args = parser.parse_args()
    try:
        build(args.output)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
