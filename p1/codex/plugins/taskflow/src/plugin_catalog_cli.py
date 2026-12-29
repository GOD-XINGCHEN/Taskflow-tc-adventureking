"""Inspect local packages without starting servers. Export only named grants."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import attempt_sandbox as sandbox
from node_catalog import alias, resolve
from planner import need
from plugin_scan import _inspect_packages, inspect_package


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
            packages = _inspect_packages(path, by_host=True)
        except ValueError:
            results.append(dict(path=str(path),error='unreadable'))
            continue
        for info in packages:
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
    def package_file(value):
        if not Path(value).is_absolute():
            candidate = package/value
            if candidate.is_file():
                need(sandbox._safe(candidate),'plugin_path')
                return str(candidate.resolve(strict=True))
        return value

    path_options = ('--config','--file','--path','--input')
    value_options = ('-X','-W','--check-hash-based-pycs')
    run_options = ('-m','-c','-e','--eval')
    preload_options = ()
    command = Path(spec['command']).name.lower()
    python = re.fullmatch(r'python(?:\d+(?:\.\d+)?)?(?:\.exe)?',command) is not None
    node = command in ('node','node.exe')
    if node:
        value_options = ('-C','--conditions','--input-type')
        preload_options = ('-r','--require','--import','--loader','--experimental-loader')
        run_options = ('-e','--eval','-p','--print')
    interpreter_options = value_options + run_options + preload_options
    args = []
    script_pending = True
    argv = iter(spec['args'])
    for arg in argv:
        if arg == '--':
            args.append(arg)
            if not script_pending or not (python or node):
                args.extend(argv)
                break
            # The interpreter's separator introduces the script, even if it starts with '-'.
            script = next(argv,None)
            if script is None:
                break
            args.append(package_file(script))
            script_pending = False
            continue
        option,sep,value = arg.partition('=')
        if script_pending and python:
            # Only flags without operands can precede a value-taking short option.
            flag = re.match(r'-[bBdEhiIOPqRsSuvVx]*([cmWX])',arg)
            if flag:
                if flag.end() == len(arg):
                    option = '-' + flag[1]
                elif flag[1] in 'cm':
                    # The module name or code is attached to the option.
                    script_pending = False
        if option in path_options or (script_pending and option in interpreter_options):
            if option in run_options or option in path_options:
                script_pending = False
            if not sep:
                args.append(arg)
                value = next(argv,None)
                if value is None:
                    break
            # Node preloads can be module names. Only rebase explicit paths.
            if option in path_options or (option in preload_options and value.startswith(('./','.\\'))):
                value = package_file(value)
            arg = option+sep+value if sep else value
        elif script_pending and not arg.startswith('-'):
            # After the script, even strings containing separators can be literals.
            arg = package_file(arg)
            script_pending = False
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
    fd = staged = opened = None
    try:
        fd,staged = tempfile.mkstemp(dir=target.parent)
        with (opened := os.fdopen(fd,'wb')) as stream:
            if stream.write(payload)!=len(payload):
                raise OSError('Incomplete plugin registry write')
            stream.flush()
            os.fsync(fd)
        # Publish only a closed file. Windows rename refuses existing targets
        # even on volumes without hard links. POSIX rename would overwrite.
        if os.name=='nt':
            os.rename(staged,target)
            staged = None
        else:
            os.link(staged,target)
    finally:
        if fd is not None and opened is None:
            os.close(fd)
        if staged is not None:
            Path(staged).unlink(missing_ok=True)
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
            need(opts.folders or opts.installed,'specify a package or --installed')
            roots = list(opts.folders)
            if opts.installed:
                roots.extend(installed(Path.home()))
            result = preview(dict.fromkeys(roots))
        else:
            result = export(opts.package,opts.workspace,opts.skill,opts.tool,opts.output)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (OSError,ValueError,RecursionError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
