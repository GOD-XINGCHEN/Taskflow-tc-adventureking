"""Generate offline local plugins. No host is installed or configured."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'p1/codex/plugins/taskflow/src'
sys.path[:0] = [str(ROOT/'tools'), str(SRC)]
from build_codex import check_output, collect_tree, directory, read_file
from deployment import HARNESSES, PLUGIN_HOSTS, data_root, valid_profile
from harness_guides import TARGETS, catalog, guide
from harness_clients import client_files
from harness_native import native_files
from server import MODEL_PROMPT, VERSION

TEMPLATES = {
    'claude': ('.claude-plugin/plugin.json',),
    'gemini': ('gemini-extension.json',),
    'copilot': ('plugin.json','mcp.json'),
    'cursor': ('.cursor-plugin/plugin.json','mcp.json'),
}


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False)+'\n').encode()


def template(host, name, tokens, extra):
    folder = directory(ROOT, Path('harnesses')/host/Path(name).parent)
    value = json.loads(read_file(folder/Path(name).name))

    def fill(obj):
        if isinstance(obj,dict):
            return {k:fill(v) for k,v in obj.items()}
        if isinstance(obj,list):
            return [fill(v) for v in obj]
        return tokens.get(obj,obj)
    result = fill(value)
    if isinstance(result.get('mcpServers'),dict):
        result['mcpServers']['taskflow']['args'].extend(extra)
    return json_bytes(result)


def config_files(host, target, root, profile, skill):
    command = os.path.abspath(sys.executable)
    if host in ('copilot','openclaw'):
        # Agent Plugins 1.0 forbids absolute executable paths in command.
        command = 'python.exe' if os.name=='nt' else 'python3'
    extra = ['--profile',profile] if profile else []
    layout = 'copilot' if host=='openclaw' else host
    if layout in TEMPLATES:
        tokens = {'@WORKSPACE@':str(root),'@PYTHON@':command,'@VERSION@':VERSION,'@HARNESS@':host}
        return {name:template(layout,name,tokens,extra) for name in TEMPLATES[layout]}
    args = ['-I','-B','-X','utf8',str(target/'src/server.py'),'--harness',host,'--root',str(root),*extra]
    server = dict(type='stdio',command=command,args=args)
    if host=='opencode':
        local = dict(type='local',command=[command,*args])
        return {'opencode.json':json_bytes({'$schema':'https://opencode.ai/config.json',
                                            'mcp':dict(servers=dict(taskflow=local))}),
                'opencode-v1.json':json_bytes(dict(mcp=dict(taskflow=local)))}
    if host=='vscode':
        return {'.mcp.json':json_bytes(dict(mcpServers=dict(taskflow=dict(server,tools=['*'])))),
                '.vscode/mcp.json':json_bytes(dict(servers=dict(taskflow=server)))}
    if host=='stdio':
        return {'mcp.json':json_bytes(dict(mcpServers=dict(taskflow=server)))}
    if host in PLUGIN_HOSTS:
        return native_files(host,command,args,VERSION,skill)
    return client_files(host,command,args)


def runtime_files():
    base = directory(ROOT,Path('p1/codex/plugins/taskflow'))
    source = directory(base,Path('src'))
    files = {p.relative_to(base).as_posix():p.read_bytes() for p in collect_tree(source,('*.py','board.html'))}
    for name in ('src/server.py','src/board.html','src/deployment.py'):
        if name not in files:
            raise ValueError('missing runtime file '+name)
    for name in ('LICENSE','NOTICE.txt','SECURITY.md'):
        files[name] = read_file(base/name)
    skill = read_file(directory(ROOT,Path('harnesses'))/'SKILL.md').decode('utf8')
    if skill.count('@MODEL_PROMPT@')!=1:
        raise ValueError('missing consent instruction')
    files['skills/taskflow/SKILL.md'] = skill.replace('@MODEL_PROMPT@',MODEL_PROMPT).encode()
    return files


def build(host, output, workspace, profile=None, *, archive=False):
    if host not in (*HARNESSES,'all'):
        raise ValueError('unknown harness')
    if profile is not None and not valid_profile(profile):
        raise ValueError('invalid profile')
    target = Path(os.path.abspath(output))
    if archive and (host not in PLUGIN_HOSTS or target.suffix.lower()!='.zip'):
        raise ValueError('ZIP output requires one plugin host and a new .zip file')
    root = workspace.resolve(strict=True)
    if (not root.is_dir() or root==root.parent or str(root).startswith(('\\\\','//'))
            or any(any(x in str(p) for x in ('${','\r','\n')) for p in (target,root,sys.executable))):
        raise ValueError('expected a local project without variable substitutions')
    if target.is_relative_to(root) or root.is_relative_to(target):
        raise ValueError('output must be outside the project')
    check_output(target,ROOT/'p1/codex')
    check_output(target,ROOT/'harnesses')
    hosts = HARNESSES if host=='all' else (host,)
    files = runtime_files()
    metadata = json.loads(read_file(directory(SRC.parent,Path('.codex-plugin'))/'plugin.json'))
    bundles = {}
    for key in hosts:
        folder = target/key if host=='all' else target
        if data_root():
            store = (data_root()/key).resolve()
            if any(store.is_relative_to(path) or path.is_relative_to(store) for path in (folder,root)):
                raise ValueError('workspace or plugin overlaps TaskFlow data')
        entries = config_files(key,folder,root,profile,files['skills/taskflow/SKILL.md'])
        if TARGETS[key][1] not in entries:
            raise ValueError('missing entry point for '+key)
        if key=='claude':
            manifest = '.claude-plugin/plugin.json'
            entries[manifest] = json_bytes(dict(json.loads(entries[manifest]),author=metadata['author']))
            entries['.claude-plugin/icon.png'] = read_file(directory(SRC.parent,Path('assets'))/'icon.png')
        if key=='gemini':
            entries['GEMINI.md'] = files['skills/taskflow/SKILL.md'].split(b'---',2)[-1].lstrip()
        entries['README.md'] = guide(key,archive=archive)
        bundles[folder] = entries
    if archive:
        # Host importers expect the manifest at the ZIP root. The optional
        # configuration snippets point at a fixed directory, not an archive.
        target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd = os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0),0o600)
        try:
            with os.fdopen(fd,'wb') as stream, zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as package:
                for name,content in {**bundles[target],**files}.items():
                    if not name.startswith(('.kimi/','.kimi-code/','.codebuddy/','.workbuddy/')):
                        package.writestr(name,content)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return [str(target)]
    target.mkdir(mode=0o700,parents=True,exist_ok=False)
    try:
        for folder,entries in bundles.items():
            for name,content in {**entries,**files}.items():
                path = folder/name
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('xb') as stream:
                    stream.write(content)
    except BaseException:
        shutil.rmtree(target)
        raise
    return [str(p) for p in bundles]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list',action='store_true',help='Print supported targets and entry points without writing files')
    parser.add_argument('host',nargs='?',choices=(*HARNESSES,'all'))
    parser.add_argument('output',nargs='?',type=Path,help='New plugin directory or ZIP outside the project')
    parser.add_argument('--workspace',type=Path,help='Existing project, required for builds')
    parser.add_argument('--profile',help='Opt into history shared by this profile within one workspace')
    parser.add_argument('--zip',action='store_true',help='Create one private local plugin ZIP instead of a directory')
    args = parser.parse_args()
    if args.list:
        if any((args.host,args.output,args.workspace,args.profile is not None,args.zip)):
            parser.error('--list must be used alone')
        print(json.dumps(catalog(),indent=2))
        return
    if not (args.host and args.output and args.workspace):
        parser.error('building requires a host, output path and --workspace')
    try:
        paths = build(args.host,args.output,args.workspace,args.profile,archive=args.zip)
        print(json.dumps({'archives' if args.zip else 'directories':paths}))
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
