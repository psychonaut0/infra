#!/usr/bin/env python3
"""door.py: which settings it takes, in which order it works, and what closes
the door. Run as: unshare --user --map-root-user --net python3 gate/check-door.py

The firewall rule is loaded into the empty network namespace of this test. The
containers are real, under names of their own; systemctl is a stand-in.
"""
import base64
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
PREFIX = os.environ.get('CHECK_PREFIX', 'animus-door-check')
RANGE = os.environ.get('CHECK_RANGE', '10.233.100')  # The first three numbers of a free private range.
PYTHON = 'python@sha256:9bbb8720ae0a24a6ca8dd678bfdf57818fe70caf54c52a53ec01d8db43405056'
BRIDGE = f'br-{zlib.crc32(PREFIX.encode()):08x}'
TUNNEL = '11111111-1111-4111-8111-111111111111'
GOOD = {'PUBLIC_DOMAIN': 'example.org', 'DOOR_SUBNET': f'{RANGE}.0/28', 'OUT_SUBNET': f'{RANGE}.16/28', 'PUBLIC_DNS_IPV4': '9.9.9.9'}


def load():
    spec = importlib.util.spec_from_file_location('door', HERE / 'door.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        self.door = load()
        folder = tempfile.TemporaryDirectory(prefix='animus-door-')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'secrets').mkdir()
        self.write('secrets/gate.env', ''.join(f'{k}={v}\n' for k, v in GOOD.items()))
        self.write('secrets/tunnel-credentials.json', json.dumps({'AccountTag': 'a', 'TunnelSecret': 'b', 'TunnelID': TUNNEL}))

    def write(self, name, text, mode=0o600):
        path = self.root / name
        path.unlink(missing_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path


class Settings(Base):
    def read(self):
        return self.door.settings(self.root, owners=False)

    def refused(self, note):
        with self.assertRaises(self.door.Refused, msg=note) as caught:
            self.read()
        for value in GOOD.values():
            self.assertNotIn(value, str(caught.exception))

    def test_good(self):
        values = self.read()
        self.assertEqual(values['TUNNEL_ID'], TUNNEL)
        for known in ('X=1\n', 'HUB_PUBLIC_ORIGIN=https://hub.example.org\n', 'ACCOUNT_RETURN_ADDRESS=https://hub.example.org/account/callback\n'):
            self.write('.env', known)
            self.read()

    def test_refused(self):
        bad = {'PUBLIC_DOMAIN': [None, '', 'example', 'Example.org', 'hub.example.org', 'auth.example.org', 'home.lan', 'example.org.', 'https://example.org',
                                 'example.org:80', 'exa mple.org', "example.org'}", '{$HOME}', '-a.org', 'example.org`', 'REPLACE_PUBLIC_DOMAIN', '192.0.2.1'],
               'DOOR_SUBNET': [None, '', '0.0.0.0/0', '10.0.0.0/8', '10.1.1.1/28', '192.0.2.0/28', '10.1.1.0/30', 'fd00::/64', GOOD['OUT_SUBNET'], 'x'],
               'OUT_SUBNET': [None, '', '8.8.8.0/24', '10.1.1.0', 'x'],
               'PUBLIC_DNS_IPV4': [None, '', '192.168.1.1', '127.0.0.1', '10.0.0.1', '224.0.0.1', '2620:fe::fe', '9.9.9.9 }', 'x']}
        for key, values in bad.items():
            for value in values:
                chosen = {**GOOD, key: value}
                self.write('secrets/gate.env', ''.join(f'{k}={v}\n' for k, v in chosen.items() if v is not None))
                self.refused(f'{key}={value}')
        text = ''.join(f'{k}={v}\n' for k, v in GOOD.items())
        for more in ('PUBLIC_DOMAIN=example.org\n', 'EXTRA=1\n', 'no setting\n'):
            self.write('secrets/gate.env', text + more)
            self.refused(more)
        self.write('secrets/gate.env', text, 0o640)
        self.refused('mode')
        self.write('secrets/gate.env', text)
        for known in ('HUB_PUBLIC_ORIGIN=https://hub.example.com\n', 'ACCOUNT_RETURN_ADDRESS=https://hub.example.com/account/callback\n'):
            self.write('.env', known)
            self.refused(known)
        (self.root / '.env').unlink()
        for text in ('', '{}', '[]', 'null', json.dumps({'AccountTag': 'a', 'TunnelSecret': 'b', 'TunnelID': 'x"\ny: z'}), json.dumps({'AccountTag': '', 'TunnelSecret': 'b', 'TunnelID': TUNNEL})):
            self.write('secrets/tunnel-credentials.json', text)
            self.refused(text)
        (self.root / 'secrets/tunnel-credentials.json').unlink()
        self.refused('no credentials')

    def test_owner_is_checked(self):
        with self.assertRaises(self.door.Refused):
            self.door.settings(self.root)  # The credentials don't belong to the container's user.


class Life(Base):
    """run, stop, status, open and close with real containers and a real rule."""
    @classmethod
    def setUpClass(cls):
        subprocess.run(['docker', 'network', 'create', '--internal', '--subnet', f'{RANGE}.32/28', f'{PREFIX}_gate'], check=True, capture_output=True)
        cls.addClassCleanup(subprocess.run, ['docker', 'network', 'rm', f'{PREFIX}_gate'], capture_output=True)

    def setUp(self):
        super().setUp()
        door, project = self.door, f'{PREFIX}-project'
        self.files = self.root / 'installed'
        self.files.mkdir()
        self.root.chmod(0o755)
        text = (HERE / 'docker-compose.yml').read_text()
        for old, new in (('name: ct-animus-gate\n', f'name: {project}\n'), ('name: ct-animus_gate\n', f'name: {PREFIX}_gate\n'),
                         ('br-animus-door', BRIDGE + 'd'), ('br-animus-out', BRIDGE + 'o'), ('  out:\n', '  out:\n    internal: true\n')):
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        self.real = text
        # A tunnel program that stays alive without a way to Cloudflare.
        lines = [f'    image: {PYTHON}' if 'cloudflared:' in line and 'image' in line else
                 '    command: [python, -c, "import time; time.sleep(600)"]' if 'command: [tunnel' in line else line for line in text.splitlines()]
        self.compose = self.files / 'docker-compose.yml'
        self.compose.write_text('\n'.join(lines) + '\n')
        for name in ('Caddyfile', 'tunnel.yml'):
            (self.files / name).write_text((HERE / name).read_text())
        door.HERE, door.STACK, door.RUNTIME, door.PROJECT = self.files, self.root, self.root / 'run', project
        door.NETWORKS = {'gate': {f'{PREFIX}_gate', f'{project}_door'}, 'tunnel': {f'{project}_door', f'{project}_out'}}
        door.BRIDGES = {f'{project}_door': BRIDGE + 'd', f'{project}_out': BRIDGE + 'o'}
        settings = door.settings
        door.settings = lambda: settings(self.root, owners=False)
        self.enabled = self.active = False
        # Only one user exists in this namespace; let the container read instead.
        owner = mock.patch.object(door.os, 'fchown', side_effect=lambda descriptor, *_: os.fchmod(descriptor, 0o444))
        self.fchown = owner.start()
        self.addCleanup(owner.stop)
        real = door.command
        def command(arguments, **options):
            if arguments[0] != 'systemctl':
                return real(arguments, **options)
            if arguments[1] in ('is-enabled', 'is-active'):
                word = arguments[1][3:]
                word = word if getattr(self, word) else 'no'
                return subprocess.CompletedProcess(arguments, 0, word + '\n', '')
            self.calls.append(arguments[1:])
            if arguments[1] == 'enable':
                self.enabled = True
            if arguments[1] == 'disable' and self.unit_works:
                self.enabled = self.active = False
            return subprocess.CompletedProcess(arguments, 0 if self.unit_works else 1, '', '')
        door.command = command
        self.calls, self.unit_works = [], True
        self.addCleanup(subprocess.run, ['docker', 'network', 'rm', f'{project}_door', f'{project}_out'], capture_output=True)
        self.addCleanup(door.stop)
        self.addCleanup(subprocess.run, ['nft', 'flush', 'ruleset'], capture_output=True)

    def table(self):
        return self.door.live_rule()

    def running(self):
        return sorted(i['Config']['Labels']['com.docker.compose.service'] for i in self.door.containers().values() if i['State']['Running'])

    def run_until(self, happens):
        """Starts run(), waits until it says it is ready, lets something happen."""
        said = threading.Event()
        def later():
            said.wait(60)
            happens()
        helper = threading.Thread(target=later)
        helper.start()
        with mock.patch.object(self.door, 'ready', said.set), contextlib.redirect_stdout(io.StringIO()):
            try:
                self.door.run()
            finally:
                said.set()
                helper.join()

    def test_open_then_every_way_it_ends(self):
        def look():
            self.assertEqual(self.fchown.call_args.args[1:], (65532, 65532))
            self.assertEqual(self.running(), ['gate', 'tunnel'])
            self.assertIsNotNone(self.table())
            settings = (self.root / 'run/tunnel.yml').read_text()
            self.assertIn(f'tunnel: "{TUNNEL}"', settings)
            self.assertIn('hostname: "hub.example.org"', settings)
            self.assertNotIn('@', settings.replace('door.py', ''))
        def and_then(*arguments):
            def happens():
                try:
                    look()
                finally:
                    subprocess.run(arguments, check=True, capture_output=True)
            return happens
        with self.assertRaisesRegex(self.door.Refused, 'rule was changed or removed'):
            self.run_until(and_then('nft', 'delete', 'table', 'inet', self.door.TABLE))
        self.door.stop()
        self.assertEqual(self.door.containers(), {})
        with self.assertRaisesRegex(self.door.Refused, 'tunnel does not run'):
            self.run_until(and_then('docker', 'kill', f'{PREFIX}-project-tunnel-1'))
        with self.assertRaises(SystemExit) as ended:
            self.run_until(lambda: os.kill(os.getpid(), signal.SIGTERM))
        self.assertEqual(ended.exception.code, 0)
        # The owner's commands on what runs now.
        with mock.patch.object(self.door, 'unit', return_value='activating'):
            self.assertEqual(self.door.status()[0], 1)
        self.assertEqual(self.door.status()[0], 1, 'containers without the unit')
        self.active = True
        self.assertIn('no connection to Cloudflare', self.door.status()[1])
        with mock.patch.object(self.door, 'connected', return_value=True):
            self.assertEqual(self.door.status(), (0, 'OPEN, connected to Cloudflare. It will be closed after a restart.'))
            self.enabled = True
            self.assertEqual(self.door.status(), (0, 'OPEN, connected to Cloudflare. It opens again after a restart.'))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.door.open_door(), 0)
            self.assertEqual([c[0] for c in self.calls], ['enable', 'restart'])
            subprocess.run(['nft', 'delete', 'table', 'inet', self.door.TABLE], check=True)
            self.assertIn('WRONG: the firewall rule is missing', self.door.status()[1])
        # Closing works with broken settings, and takes the containers down even
        # if the unit can't be reached; then it says that it isn't closed for good.
        self.write('secrets/gate.env', 'broken')
        self.unit_works = False
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.door.close_door(), 1)
        self.assertEqual(self.door.containers(), {})
        self.unit_works = True
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(self.door.close_door(), 0)
        self.assertEqual(said.getvalue(), 'CLOSED. It stays closed after a restart.\n')
        with self.assertRaises(self.door.Refused):
            self.door.open_door()
        self.assertFalse(self.enabled, 'broken settings must not switch the unit on')

    def test_nothing_starts_without_the_rule(self):
        real = self.door.command
        def no_rule(arguments, **options):
            if arguments[:2] == ['nft', '-f']:
                raise self.door.Refused('nft failed')
            return real(arguments, **options)
        with mock.patch.object(self.door, 'command', no_rule), mock.patch.object(self.door, 'start') as start:
            with self.assertRaisesRegex(self.door.Refused, 'nft'):
                self.door.run()
        start.assert_not_called()
        with mock.patch.object(self.door, 'live_rule', return_value=None), mock.patch.object(self.door, 'start') as start:
            with self.assertRaises(self.door.Refused):
                self.door.run()
        start.assert_not_called()
        order = []
        with mock.patch.object(self.door, 'load_rule', side_effect=lambda v: order.append(('rule', self.running()))), \
                mock.patch.object(self.door, 'start', side_effect=lambda v: order.append(('start', []))), \
                mock.patch.object(self.door, 'wrong_bridges', return_value='stop here'):
            with self.assertRaises(self.door.Refused):
                self.door.run()
        self.assertEqual(order, [('rule', []), ('start', [])])
        self.write('secrets/gate.env', 'PUBLIC_DOMAIN=\n')
        with self.assertRaises(self.door.Refused):
            self.door.run()
        self.assertEqual(self.door.containers(), {})

    def test_without_internet_the_tunnel_program_ends_and_the_unit_tries_again(self):
        self.compose.write_text(self.real)
        credentials = self.write('credentials.json', json.dumps(
            {'AccountTag': '0' * 32, 'TunnelSecret': base64.b64encode(b'x' * 32).decode(), 'TunnelID': TUNNEL}), 0o644)
        values = self.door.settings()
        self.door.settings = lambda: {**values, 'TUNNEL_CREDENTIALS': str(credentials)}
        with mock.patch.object(self.door, 'ready'), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(self.door.Refused, 'tunnel does not run'):
                self.door.run()
        text = (HERE / 'animus-door.service').read_text()
        for line in ('Restart=on-failure', 'StartLimitIntervalSec=0', 'Type=notify', 'ExecStart=/usr/local/lib/animus-door/door.py run',
                     'ExecStopPost=/usr/local/lib/animus-door/door.py stop'):
            self.assertIn(line + '\n', text)


if __name__ == '__main__':
    if Path('/proc/self/uid_map').read_text().split()[1] == '0' or os.geteuid() != 0:
        raise SystemExit('run it as: unshare --user --map-root-user --net python3 ' + __file__)
    unittest.main()
