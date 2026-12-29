"""Deployment-owned, local-only tool policy. Plans refer only to aliases."""
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import attempt_sandbox as sandbox
from planner import Refusal, digest, dump, need
from worker import unique

REGISTRY = 'node-plugins.json'
ALIAS = re.compile('[a-z][a-z0-9_]{0,39}')
TOOL = re.compile('[A-Za-z0-9_.-]{1,100}')
MAX_CALLS = 8
MAX_INPUT = 16384
MAX_RESULT = 32768


def alias(name):
    need(isinstance(name, str) and ALIAS.fullmatch(name) and
         not name.startswith('taskflow'), 'plugin_alias')
    return name


def safe_data(value, maximum, label):
    data = dump(value).encode()
    need(len(data) <= maximum, label+'_size')
    need(not sandbox._contains_secret(Path('message.json'), data), label+'_sensitive')


def registry(store):
    file = Path(store)/REGISTRY
    try:
        if not file.exists() and not file.is_symlink():
            return {'skills': {}, 'plugins': {}}
        need(sandbox._safe(file) and file.is_file() and file.stat().st_nlink == 1
             and file.stat().st_size <= 262144, 'plugin_registry')
        data = json.loads(file.read_bytes(), object_pairs_hook=unique)
        need(isinstance(data, dict) and not set(data)-{'skills','plugins'}, 'plugin_registry')
        for key in ('skills', 'plugins'):
            table = data.setdefault(key, {})
            need(isinstance(table, dict) and len(table) <= 256, 'plugin_registry')
            for name in table:
                alias(name)
        return data
    except (OSError, ValueError, TypeError, RecursionError):
        raise Refusal('plugin_registry') from None


def _external(path, root):
    need(isinstance(path, str) and 0 < len(path) <= 4096 and '\0' not in path
         and not path.startswith(('\\\\','//')), 'plugin_path')
    file = Path(path)
    need(file.is_absolute() and '..' not in file.parts, 'plugin_path')
    resolved = file.resolve(strict=True)
    need(not resolved.is_relative_to(root) and resolved.is_file(), 'plugin_path')
    return resolved


def _identity(path):
    st = path.stat()
    return [str(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def _command(spec, root):
    need(isinstance(spec,dict) and not set(spec)-{'command','args','tool','description','inputSchema'},
         'plugin_spec')
    safe_data(spec, 32768, 'plugin_spec')
    command = _external(spec.get('command'), root)
    need(os.access(command, os.X_OK) and (os.name != 'nt' or command.suffix.lower() == '.exe'),
         'plugin_executable')
    need(command.stem.casefold() not in ('cmd','powershell','pwsh','bash','sh','zsh','npm','npx',
         'pip','pip3','uv','uvx','yarn','pnpm','bunx','taskflow'), 'plugin_launcher')
    args, tool = spec.get('args', []), spec.get('tool')
    need(isinstance(args,list) and len(args) <= 48 and
         all(isinstance(v,str) and len(v)<=4096 and not any(c in v for c in ('\0','\n','\r','$'+'{'))
             for v in args), 'plugin_args')
    need(isinstance(tool,str) and TOOL.fullmatch(tool) and 'taskflow' not in tool.casefold(), 'plugin_tool')
    need(isinstance(spec.get('description',''),str) and len(spec.get('description','')) <= 1024,
         'plugin_description')
    schema = spec.get('inputSchema', {'type':'object','properties':{},'additionalProperties':True})
    need(isinstance(schema,dict) and schema.get('type')=='object', 'plugin_schema')
    stamps = [_identity(command)]
    for arg in args:
        path = Path(arg)
        if path.is_absolute():
            file = _external(arg,root)
            need(file != Path(__file__).with_name('server.py').resolve(), 'plugin_recursion')
            stamps.append(_identity(file))
    return dict(command=spec['command'],args=args,tool=tool,inputSchema=schema,discover='inputSchema' not in spec,
                description=spec.get('description') or tool), digest([spec,stamps])


def resolve(data, root, kind, name):
    alias(name)
    entry = data[kind].get(name)
    need(entry is not None, 'plugin_unavailable')
    try:
        if kind == 'skills':
            from skill_source import read_skill
            need(isinstance(entry,str) and Path(entry).is_absolute(), 'skill_path')
            path = Path(entry)
            need(not path.resolve(strict=True).is_relative_to(root), 'skill_scope')
            skill = read_skill(path)
            return skill, digest([entry,skill])
        return _command(entry,root)
    except Refusal:
        raise
    except (ValueError, OSError, TypeError, RuntimeError):
        raise Refusal('plugin_unavailable') from None


def describe(store, root):
    result = dict(skills={},plugins={},unavailable=[])
    try:
        data = registry(store)
    except Refusal:
        return dict(result,error='plugin_registry')
    for kind in ('skills','plugins'):
        for name in data[kind]:
            try:
                item, version = resolve(data,root,kind,name)
                result[kind][name] = dict(description=item['description'][:512], version=version)
            except Refusal:
                result['unavailable'].append(kind+':'+name)
    return result


def host_tools(plan):
    table = plan.get('hostTools',{})
    need(isinstance(table,dict) and len(table)<=32,'host_tools')
    for name, spec in table.items():
        alias(name)
        need(isinstance(spec,dict) and set(spec)=={'tool','description','inputSchema'},'host_tool')
        tool = spec['tool']
        need(isinstance(tool,str) and TOOL.fullmatch(tool) and 'taskflow' not in tool.lower(),'host_tool')
        need(isinstance(spec['description'],str) and 0<len(spec['description'])<=1024,'host_description')
        need(isinstance(spec['inputSchema'],dict) and spec['inputSchema'].get('type')=='object','host_schema')
        safe_data(spec,16384,'host_tool')
    return table


def lookup(data,root,kind,name,host):
    if kind=='plugins' and name in host:
        need(name not in data['plugins'],'plugin_duplicate')
        return dict(host[name],host=True,discover=False),digest(['host',host[name]])
    return resolve(data,root,kind,name)


def requested(n):
    selections = {}
    for kind in ('skills','plugins'):
        names = n.get(kind,[])
        need(isinstance(names,list) and len(names)<=8, 'plugin_scope')
        selections[kind] = {alias(name) for name in names}
        need(len(names)==len(selections[kind]), 'plugin_duplicate')
    if selections['plugins']:
        need(n.get('provider') in ('codex','agent') or
             (n.get('who')=='manager' and not n.get('provider') and 'action' not in n),
             'plugin_requires_calls')
    calls = n.get('pluginCalls',[])
    need(isinstance(calls,list) and len(calls)<=MAX_CALLS, 'plugin_calls')
    need(not selections['plugins'] or len(calls)<MAX_CALLS,'plugin_limit')
    seen = set()
    for call in calls:
        need(isinstance(call,dict) and set(call)=={'id','plugin','arguments'}, 'plugin_call')
        name = alias(call['id'])
        need(name not in seen, 'plugin_duplicate')
        seen.add(name)
        selections['plugins'].add(alias(call['plugin']))
        need(isinstance(call['arguments'],dict),'plugin_arguments')
        safe_data(call['arguments'],MAX_INPUT,'plugin_arguments')
    return {k:sorted(v) for k,v in selections.items() if v}


def bind(store, root, plan):
    grants = {}
    config = None
    host = host_tools(plan)
    for node in plan['nodes']:
        selected = requested(node)
        if not selected:
            continue
        need(plan.get('authorizePlugins') is True, 'plugin_authorization')
        if config is None:
            config = registry(store)
        grants[node['id']] = {kind:{name:lookup(config,root,kind,name,host)[1] for name in names}
                              for kind,names in selected.items()}
    need(set(host)<={name for row in grants.values() for name in row.get('plugins',{})},'host_unused')
    return grants


def check(store, root, state):
    need(bind(store,root,state['plan']) == state.get('nodeGrants',{}), 'plugin_changed')


def selected(store, root, grants, host=None):
    data = registry(store)
    result = {'skills':{},'plugins':{}}
    for kind, names in grants.items():
        for name, expected in names.items():
            entry, version = lookup(data,root,kind,name,host or {})
            need(version==expected,'plugin_changed')
            result[kind][name]=entry
    return result
