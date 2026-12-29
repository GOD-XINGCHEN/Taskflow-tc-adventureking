"""Launch native servers after moving their entire installation offline."""
from pathlib import Path
import subprocess
import sys
from threading import Timer
import unittest

if __package__:
    from . import test_native_plugins as native
else:
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import test_native_plugins as native


class HostRelocation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native.prepare_plugins(cls)

    def test_relocated_stdio_servers(self):
        destination = self.base / '迁移后的插件 installed here'
        destination.mkdir()
        for host in native.PLUGINS:
            with self.subTest(host=host):
                original = self.out / host
                folder = original.rename(destination / host)
                self.assertFalse(original.exists())
                self.assertTrue((folder / 'src/server.py').is_file())
                argv = native.command(self, folder, host)
                if host == 'kimi':
                    self.assertEqual(argv[5], './src/server.py')
                else:
                    self.assertEqual(Path(argv[5]), folder / 'src/server.py')
                self.check_session(folder, host, argv)

    def check_session(self, folder, host, argv):
        with subprocess.Popen(argv, cwd=folder, env=self.env, encoding='utf8',
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            # Bound blocking reads as well as the final wait for EOF shutdown.
            watchdog = Timer(35, process.kill)
            watchdog.start()
            try:
                peer = self.fixtures.Peer(process)
                hello = peer.rpc('initialize', dict(protocolVersion='2025-11-25', capabilities={},
                                                    clientInfo=dict(name='relocation', version='1')))
                self.assertEqual(hello['protocolVersion'], '2025-11-25')
                self.assertEqual(hello['instructions'], self.fixtures.MODEL_PROMPT)
                process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
                process.stdin.flush()
                context = peer.call('pm_context')
                self.assertEqual(context['host'], host)
                self.assertEqual(context['root'], str(self.project))
                self.assertEqual(context['workspaceScope'], 'fixed')
                self.assertEqual(context['historyScope'], 'process')
                self.assertEqual(context['modelPrompt'], self.fixtures.MODEL_PROMPT)
                process.stdin.close()
                self.assertEqual(process.wait(timeout=12), 0)
            finally:
                watchdog.cancel()
                if process.poll() is None:
                    process.kill()
                watchdog.join()


if __name__ == '__main__':
    unittest.main()
