"""Read a single explicitly selected local skill or Markdown command."""

import os
from pathlib import Path
import stat

from attempt_sandbox import CONFIG_SECRET, _contains_secret, _sensitive
from planner import Refusal, need


_MAX_BYTES = 96 * 1024
_MAX_NAME = 128
_MAX_DESCRIPTION = 1024


def _inspect(path: Path) -> os.stat_result:
    # .codex is a normal location for installed skills and plugins.
    need(path.name.casefold() == '.codex' or not _sensitive(path.name), 'skill_sensitive')
    info = path.lstat()
    reparse = getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    need(not reparse and not stat.S_ISLNK(info.st_mode) and not path.is_junction(), 'skill_link')
    return info


def _check_file(info: os.stat_result) -> None:
    need(stat.S_ISREG(info.st_mode), 'skill_file')
    need(info.st_nlink == 1, 'skill_link')
    need(info.st_size <= _MAX_BYTES, 'skill_size')


def _read_source(path: Path) -> tuple[Path, bytes]:
    need(isinstance(path, Path), 'skill_path')
    # Resolving first would conceal redirects in the supplied path.
    path = path.absolute()
    if os.name == 'nt':
        need(not path.drive.startswith('\\\\') and not os.path.isreserved(path), 'skill_path')
    for parent in reversed(path.parents):
        need(stat.S_ISDIR(_inspect(parent).st_mode), 'skill_path')
    info = _inspect(path)
    if stat.S_ISDIR(info.st_mode):
        path = path / 'SKILL.md'
        info = _inspect(path)
    need(path.suffix.casefold() == '.md', 'skill_file')
    _check_file(info)

    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0)
    flags |= getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as source:
        opened = os.fstat(source.fileno())
        _check_file(opened)
        need(os.path.samestat(info, opened), 'skill_link')
        data = source.read(_MAX_BYTES + 1)
    need(len(data) <= _MAX_BYTES, 'skill_size')
    return path, data


def _quoted_value(lines, i, value, multiline):
    quote = value[0]
    escape = "'" if quote == "'" else '\\'
    part = value[1:]
    body = []
    while True:
        j = 0
        while j < len(part):
            char = part[j]
            j += 1
            # Consume doubled apostrophes or escaped double quotes and backslashes first.
            if char == escape and j < len(part) and part[j] in (quote, escape):
                char = part[j]
                j += 1
            elif char == quote and j == len(part):
                return ''.join(body).strip(), i
            elif quote == '"' and char == '\\' and j == len(part):
                break
            body.append(char)
        else:
            body.append(' ')
        need(multiline and i < len(lines) and (not lines[i] or lines[i].startswith((' ', '\t'))),
             'skill_frontmatter')
        part = lines[i].strip()
        i += 1


def _metadata(path: Path, text: str) -> tuple[str, str]:
    fields = {}
    lines = text.splitlines()
    if lines and lines[0].strip() == '---':
        i = 1
        while i < len(lines) and lines[i].rstrip()!='---':
            line = lines[i]
            i += 1
            key, sep, value = line.partition(':')
            key = key.rstrip()
            if not sep or key not in ('name', 'description'):
                continue
            need(key not in fields, 'skill_frontmatter')
            value = value.strip()
            if key=='description' and value in ('|', '>', '|-', '>-', '|+', '>+'):
                body = []
                while i < len(lines) and (not lines[i] or lines[i].startswith((' ','\t'))):
                    body.append(lines[i].strip())
                    i += 1
                value = (' ' if value.startswith('>') else '\n').join(body).strip()
                need(value, 'skill_frontmatter')
            elif value.startswith(("'", '"')):
                value, i = _quoted_value(lines, i, value, key=='description')
            else:
                need(value not in ('|', '>', '|-', '>-', '|+', '>+'), 'skill_frontmatter')
            fields[key] = value
        need(i<len(lines), 'skill_frontmatter')

    fallback = path.parent.name if path.name.casefold() == 'skill.md' else path.stem
    name = fields.get('name') or fallback.strip()
    description = fields.get('description', '')
    need(name and len(name) <= _MAX_NAME and len(name.splitlines()) == 1, 'skill_name')
    need(len(description) <= _MAX_DESCRIPTION, 'skill_description')
    need(not _contains_secret(path, name.encode('utf-8')), 'skill_sensitive')
    return name, description


def read_skill(path: Path) -> dict[str, str]:
    """Return the metadata and complete UTF-8 text, preserving line endings."""
    try:
        path, data = _read_source(path)
        text = data.decode('utf-8-sig')
        need(text.strip() and '\0' not in text, 'skill_text')
        need(not _contains_secret(path, data) and not CONFIG_SECRET.search(text), 'skill_sensitive')
        name, description = _metadata(path, text)
        return dict(name=name, description=description, text=text)
    except Refusal:
        raise
    except UnicodeDecodeError:
        raise Refusal('skill_encoding') from None
    except (OSError, ValueError, TypeError, OverflowError):
        raise Refusal('skill_path') from None
