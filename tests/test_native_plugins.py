"""Black-box checks for the native TaskFlow packages and project launchers."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import NamedTuple
import unittest


HERE = Path(__file__).resolve().parent


class Plugin(NamedTuple):
    manifest: str
    variable: str | None
    config: str | None = None  # An omitted config means an inline server.
    fallbacks: tuple[str, ...] = ()


PLUGINS = {
    'qoder': Plugin('.qoder-plugin/plugin.json', '${QODER_PLUGIN_ROOT}', '.mcp.json'),
    'workbuddy': Plugin('.workbuddy-plugin/plugin.json', '${CODEBUDDY_PLUGIN_ROOT}',
                        'mcp.json', ('.workbuddy/mcp.json',)),
    'codebuddy': Plugin('.codebuddy-plugin/plugin.json', '${CODEBUDDY_PLUGIN_ROOT}',
                        'mcp.json', ('.codebuddy/mcp.json',)),
    'kimi': Plugin('kimi.plugin.json', None,
                   fallbacks=('.kimi-code/mcp.json', '.kimi/mcp.json')),
    'qwen': Plugin('qwen-extension.json', '${extensionPath}'),
    'antigravity': Plugin('plugin.json', '${PLUGIN_ROOT}', 'mcp_config.json'),
    'openclaw': Plugin('plugin.json', '${PLUGIN_ROOT}', 'mcp.json'),
}


def build_plugins(case, out, *extra):
    builder = HERE / 'build_harness.py'
    if not builder.is_file():
        root = HERE.parent if HERE.name == 'tests' else HERE
        builder = root / 'tools/build_harness.py'
    subprocess.run([sys.executable, '-I', '-B', str(builder), 'all', out,
                    '--workspace', case.project, *extra],
                   check=True, cwd=case.base, env=case.env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.PIPE, timeout=25)


def prepare_plugins(cls):
    """Give each test class a separate build, workspace and private home."""
    if __package__:
        from . import test_harnesses as fixtures
    else:
        if str(HERE) not in sys.path:  # Direct invocation with python -I.
            sys.path.insert(0, str(HERE))
        import test_harnesses as fixtures

    cls.fixtures = fixtures
    cls.base = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
    cls.project = cls.base / '本地 & offline project'
    cls.project.mkdir()
    cls.out = cls.base / 'generated plugins'
    home = cls.base / 'home'
    home.mkdir()
    cls.env = {key: os.environ[key] for key in ('PATH', 'SYSTEMROOT', 'WINDIR', 'PATHEXT', 'LANG')
               if key in os.environ}
    cls.env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / 'roaming'),
                   LOCALAPPDATA=str(home / 'local'), XDG_DATA_HOME=str(home / 'data'),
                   XDG_CONFIG_HOME=str(home / 'config'), CODEX_HOME=str(home / '.codex'),
                   TMP=str(cls.base), TEMP=str(cls.base), TMPDIR=str(cls.base),
                   TF_ENABLE_CODEX_WORKER='0', TF_ENABLE_AGENT_WORKER='0')
    build_plugins(cls, cls.out)


def check_permissions(case, config):
    for key in ('trust', 'autoApprove', 'alwaysAllow', 'allowAllTools', 'bypassPermissions'):
        case.assertFalse(config.get(key), f'unexpected permission grant: {key}')


def command(case, folder, host, *, fallback=None, profile=None):
    """Validate the published argv before emulating the host's path substitution."""
    plugin = PLUGINS[host]
    config = case.fixtures.config(folder / (fallback or plugin.config or plugin.manifest))
    check_permissions(case, config)
    case.assertEqual(set(config['mcpServers']), {'taskflow'})
    server = config['mcpServers']['taskflow']
    check_permissions(case, server)
    case.assertEqual(server.get('type', 'stdio'), 'stdio')
    if host in ('kimi','openclaw') and not fallback:
        case.assertEqual(server['command'], 'python.exe' if os.name == 'nt' else 'python3')
    else:
        case.assertEqual(server['command'], os.path.abspath(sys.executable))
    if fallback:
        entry = str(folder / 'src/server.py')
    elif host == 'kimi':
        case.assertEqual(server['cwd'], './')
        entry = './src/server.py'
    else:
        entry = plugin.variable + '/src/server.py'
    args = ['-I', '-B', '-X', 'utf8', entry, '--harness', host, '--root', str(case.project)]
    if profile is not None:
        args.extend(['--profile', profile])
    case.assertEqual(server['args'], args)
    argv = [server['command'], *server['args']]
    if not fallback and plugin.variable:
        argv[5] = argv[5].replace(plugin.variable, str(folder))
    return argv


class NativePlugins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prepare_plugins(cls)

    def test_manifests_and_manager_guidance(self):
        for host, plugin in PLUGINS.items():
            with self.subTest(host=host):
                folder = self.out / host
                manifest = self.fixtures.config(folder / plugin.manifest)
                self.assertEqual(manifest['name'], 'taskflow')
                self.assertEqual(manifest['version'], self.fixtures.VERSION)
                check_permissions(self, manifest)
                if host == 'kimi':
                    self.assertEqual(manifest['skills'], './skills/')
                if plugin.config and 'mcpServers' in manifest:
                    self.assertEqual(Path(manifest['mcpServers']), Path(plugin.config))
                guides = ['skills/taskflow/SKILL.md']
                if host == 'qwen':
                    guides.append('QWEN.md')
                for guide in guides:
                    with self.subTest(guide=guide):
                        text = (folder / guide).read_text(encoding='utf8')
                        self.assertNotIn('@MODEL_PROMPT@', text)
                        for rule in (self.fixtures.MODEL_PROMPT, 'nodeCatalog', 'pluginCalls',
                                     'plan.authorizePlugins=true',
                                     '模型或额度许可不包含插件许可', 'taskflow_pm_use',
                                     'plan.hostTools', 'hostRequests', 'taskflow_pm_reply', 'decline=true'):
                            self.assertIn(rule, text)

    def test_profile_is_forwarded_to_every_entry(self):
        out = self.base / 'profile build'
        profile = 'team-1'
        build_plugins(self, out, '--profile', profile)
        for host, plugin in PLUGINS.items():
            for fallback in (None, *plugin.fallbacks):
                with self.subTest(host=host, fallback=fallback):
                    command(self, out / host, host, fallback=fallback, profile=profile)

    def test_fixed_workspace_and_approval_before_execution(self):
        other = self.base / 'other project'
        other.mkdir()
        for host, plugin in PLUGINS.items():
            for fallback in (None, *plugin.fallbacks):
                with self.subTest(host=host, fallback=fallback):
                    folder = self.out / host
                    argv = command(self, folder, host, fallback=fallback)
                    client = self.fixtures.Harness()
                    client.env = self.env
                    # Project launchers must also work outside the plugin directory.
                    client.base = other if fallback else folder
                    with client.open(host, argv=argv) as peer:
                        tools = {tool['name'] for tool in peer.rpc('tools/list')['tools']}
                        self.assertNotIn('taskflow_bind_workspace', tools)
                        peer.call('bind_workspace', fail='host_managed_workspace', root=str(other))
                        context = peer.call('pm_context')
                        self.assertEqual(context['host'], host)
                        self.assertEqual(context['workspaceScope'], 'fixed')
                        self.assertEqual(context['root'], str(self.project))
                        self.assertEqual(context['historyScope'], 'process')
                        row = peer.call('pm_propose', plan=self.fixtures.PLAN, confirm=True)
                        self.assertEqual(row['phase'], 'approval')
                        self.assertFalse(row['attempts'])
                        self.assertEqual(list(self.project.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
