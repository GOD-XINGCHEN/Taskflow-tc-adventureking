"""Generate offline local plugins. No host is installed or configured."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'p1/codex/plugins/taskflow/src'
sys.path[:0] = [str(ROOT/'tools'), str(SRC)]
from build_codex import check_output, collect_tree, directory, read_file
from deployment import HARNESSES, data_root, valid_profile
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


def config_files(host, target, root, profile):
    command = os.path.abspath(sys.executable)
    if host=='copilot':
        # Agent Plugins 1.0 forbids absolute executable paths in command.
        command = 'python.exe' if os.name=='nt' else 'python3'
    extra = ['--profile',profile] if profile else []
    if host in TEMPLATES:
        tokens = {'@WORKSPACE@':str(root),'@PYTHON@':command,'@VERSION@':VERSION}
        return {name:template(host,name,tokens,extra) for name in TEMPLATES[host]}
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
    return {'mcp.json':json_bytes(dict(mcpServers=dict(taskflow=server)))}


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


def build(host, output, workspace, profile=None):
    if host not in (*HARNESSES,'all'):
        raise ValueError('unknown harness')
    if profile is not None and not valid_profile(profile):
        raise ValueError('invalid profile')
    target = Path(os.path.abspath(output))
    root = workspace.resolve(strict=True)
    if (not root.is_dir() or root==root.parent or str(root).startswith(('\\\\','//'))
            or any('${' in str(p) or '\n' in str(p) for p in (target,root))):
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
        entries = config_files(key,folder,root,profile)
        if key=='claude':
            manifest = '.claude-plugin/plugin.json'
            entries[manifest] = json_bytes(dict(json.loads(entries[manifest]),author=metadata['author']))
            entries['.claude-plugin/icon.png'] = read_file(directory(SRC.parent,Path('assets'))/'icon.png')
        if key=='gemini':
            entries['GEMINI.md'] = files['skills/taskflow/SKILL.md'].split(b'---',2)[-1].lstrip()
        entries['README.md'] = (f'# TaskFlow for {key}\n\n'
            'TaskFlow plans dependency graphs, runs approved tasks and verifies the outputs before merging. '
            'Use Python 3.13 or newer and open the project selected at build time. '
            'Check taskflow_pm_context before planning. Confirm the project path and the scope of model access. '
            'Inspect the integration checks and output.md before delivery. '
            'Keep this generated directory private. It contains local paths.\n\n'
            'See the [manager skill](skills/taskflow/SKILL.md) for usage and approval rules.\n').encode()
        bundles[folder] = entries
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
    parser.add_argument('host',choices=(*HARNESSES,'all'))
    parser.add_argument('output',type=Path,help='New plugin directory outside the project')
    parser.add_argument('--workspace',type=Path,required=True)
    parser.add_argument('--profile',help='Opt into history shared by this profile within one workspace')
    args = parser.parse_args()
    try:
        print(json.dumps(dict(directories=build(args.host,args.output,args.workspace,args.profile))))
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
