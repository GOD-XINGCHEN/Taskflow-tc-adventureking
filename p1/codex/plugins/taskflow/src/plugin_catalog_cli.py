"""Inspect local packages without starting servers. Export only named grants."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import attempt_sandbox as sandbox
from node_catalog import alias, resolve
from planner import need
from plugin_scan import inspect_package


def installed(home):
    # Only conventional user-level locations. No project or whole-home traversal.
    def configured(key,default):
        root = Path(os.getenv(key) or default)
        return root if root.is_absolute() and root != Path(root.anchor) and not str(root).startswith(
            ('\\\\','//')) and '..' not in root.parts else default

    codex = configured('CODEX_HOME',home/'.codex')
    kimi = configured('KIMI_CODE_HOME',home/'.kimi-code')
    config = configured('XDG_CONFIG_HOME',home/'.config')
    folders = (codex,kimi,*(home/p for p in (
        '.agents','.claude','.cursor','.gemini','.gemini/config','.copilot','.kimi',
        '.workbuddy','.codebuddy','.qoder','.qoder-cn','.qwen','.kiro','.kiro/settings',
        '.trae','.windsurf','.codeium/windsurf','.devin','.factory','.roo','.kilocode',
        '.kilo','.comate','.continue/mcpServers','.cline/data/settings')),
        *(config/p for p in ('opencode','agents','kilo','devin','zed')))
    for folder in dict.fromkeys(folders):
        if sandbox._safe(folder) and folder.is_dir():
            yield folder
    for root,levels in ((codex/'plugins/cache',3),(home/'.claude/plugins/cache',3),
                        (home/'.codebuddy/plugins/cache',3),(home/'.workbuddy/plugins/cache',3),
                        (home/'.qoder/plugins/cache',3),(home/'.qwen/extensions',1),
                        (home/'.gemini/config/plugins',1),(home/'.gemini/extensions',1),
                        (kimi/'plugins',1)):
        if not sandbox._safe(root) or not root.is_dir():
            continue
        pending = [(root,levels)]
        budget = 512
        while pending and budget>0:
            parent,depth = pending.pop()
            try:
                for item in parent.iterdir():
                    budget -= 1
                    if budget<0:
                        break
                    if item.name.startswith('.') or not sandbox._safe(item) or not item.is_dir():
                        continue
                    if depth==1:
                        yield item
                    else:
                        pending.append((item,depth-1))
            except OSError:
                continue


def preview(paths):
    results = []
    for path in paths:
        try:
            info = inspect_package(path)
        except ValueError:
            results.append(dict(path=str(path),error='unreadable'))
            continue
        if info['skills'] or info['servers'] or info['unsupported']:
            results.append(dict(path=str(path),host=info['host'],name=info['name'],
                                skills=sorted(info['skills']),servers=sorted(info['servers']),
                                unsupported=info['unsupported']))
    return results


def _resolve_command(package,command):
    path = Path(command)
    if path.is_absolute():
        return str(path)
    if '/' in command or '\\' in command:
        path = (package/path).resolve(strict=True)
        need(path.is_relative_to(package),'plugin_path')
        return str(path)
    # No implicit search of the working directory or network package managers.
    if command.lower() in ('python','python.exe','python3','python3.exe'):
        return sys.executable
    if command.lower() in ('node','node.exe'):
        node = shutil.which(command)
        if node and Path(node).is_absolute():
            return node
    raise ValueError('Use an installed interpreter or an explicit absolute executable path')


def _entry(package,spec,tool):
    args = []
    for arg in spec['args']:
        if not arg.startswith('-') and not Path(arg).is_absolute():
            candidate = (package/arg)
            if candidate.is_file():
                need(sandbox._safe(candidate),'plugin_path')
                arg = str(candidate.resolve(strict=True))
        args.append(arg)
    return dict(command=_resolve_command(package,spec['command']),args=args,tool=tool)


def export(package,workspace,skills,tools,target):
    need(sandbox._safe(package) and sandbox._safe(target),'plugin_path')
    package = package.resolve(strict=True)
    workspace = workspace.resolve(strict=True)
    target = target.resolve()
    need(workspace.is_dir() and workspace.parent!=workspace,'workspace')
    for path in (target,package):
        need(not path.is_relative_to(workspace),'workspace_overlap')
    need(not target.is_relative_to(package),'plugin_output')
    info = inspect_package(package)
    data = dict(skills={},plugins={})
    for kind,values in (('skills',skills),('plugins',tools)):
        for item in values:
            name,sep,source = item.partition('=')
            need(sep and source and alias(name) not in data[kind],'invalid_selection')
            if kind=='skills':
                need(source in info['skills'],'unknown_skill')
                value = str(package/info['skills'][source])
            else:
                server,sep,tool = source.partition('/')
                need(sep and server in info['servers'] and 'taskflow' not in server.lower(),'unknown_server')
                value = _entry(package,info['servers'][server],tool)
            data[kind][name] = value
            resolve(data,workspace,kind,name)
    need(skills or tools,'empty_selection')
    payload = (json.dumps(data,indent=2,ensure_ascii=False)+'\n').encode()
    need(len(payload)<=262144 and all(len(v)<=256 for v in data.values()),'plugin_registry')
    with os.fdopen(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0),0o600),'wb') as stream:
        stream.write(payload)
    return dict(output=str(target),skills=list(data['skills']),plugins=list(data['plugins']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command',required=True)
    scan = sub.add_parser('scan',help='Show names only, no scripts or servers are run')
    scan.add_argument('folders',type=Path,nargs='*')
    scan.add_argument('--installed',action='store_true',help='Also examine known user-level skill and plugin roots')
    write = sub.add_parser('export',help='Create a new local allowlist, never overwrite')
    write.add_argument('package',type=Path)
    write.add_argument('--workspace',required=True,type=Path)
    write.add_argument('--output',required=True,type=Path)
    write.add_argument('--skill',action='append',default=[],metavar='ALIAS=SKILL')
    write.add_argument('--tool',action='append',default=[],metavar='ALIAS=SERVER/TOOL')
    opts = parser.parse_args()
    try:
        if opts.command=='scan':
            roots = list(opts.folders)
            if opts.installed:
                roots.extend(installed(Path.home()))
            need(roots,'specify a package or --installed')
            result = preview(dict.fromkeys(roots))
        else:
            result = export(opts.package,opts.workspace,opts.skill,opts.tool,opts.output)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (OSError,ValueError,RecursionError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
