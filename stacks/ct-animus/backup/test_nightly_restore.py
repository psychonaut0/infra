#!/usr/bin/env python3
"""The restore's three commands and the owner's token, with a made-up server and login."""
import base64
import contextlib
import hashlib
import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True
import nightly_restore as restore

loader = importlib.machinery.SourceFileLoader('owner_token', str(Path(__file__).parents[1] / 'ops/owner-token.py'))
owner = importlib.util.module_from_spec(importlib.util.spec_from_loader('owner_token', loader))
loader.exec_module(owner)

SERVER = restore.server  # the tests put a made-up one in its place
OLD, NEW, PLACE, SPACE, APP, OTHER = (f'{n}1111111-1111-4111-8111-111111111111' for n in range(1, 7))


def run(module, *arguments, answers=''):
    """Exit code and everything that the person sees."""
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown), patch.object(sys, 'stdin', io.StringIO(answers)):
        return module.main([str(argument) for argument in arguments]), shown.getvalue()


class RestoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.control, self.copy = Path(temp.name, 'control'), Path(temp.name, 'copy')
        self.old = self.copy / 'etc/animus-control'
        (self.control / 'operations').mkdir(parents=True)
        (self.old / 'operations/first').mkdir(parents=True)
        for name in restore.FILES:
            (self.copy / name).write_text(name)
        self.number(self.old, OLD)
        self.number(self.control, NEW)
        self.write('preparation-record.json', {'installation_id': PLACE, 'generation': OLD})
        self.write('register-app.operation.json', {'command': 'register-app', 'admin': {'payload': {'app_id': APP, 'app': {'name': 'Alkion'}}}})
        # Given, changed later, and sealed but never carried out; the names say nothing about the order.
        self.dates = {self.grant('b', 1, ['a:read', 'a:write']): '2026-11-01T10:00:00Z', self.grant('a', 2, ['a:read']): '2026-12-01T10:00:00Z',
                      self.grant('c', 3, ['b:read'], OTHER): '2026-11-05T10:00:00Z'}
        self.grant('d', 4, ['a:all'])
        self.token = self.control / 'operations/owner.token'
        self.token.write_text('made-up')
        self.calls, self.refuse, self.loaded = [], {}, 'first'
        for name, value in (('CONTROL', self.control), ('USER', os.getuid()), ('server', self.server)):
            self.enterContext(patch.object(restore, name, value))
        self.enterContext(patch.object(restore.os, 'geteuid', return_value=0))

    def number(self, folder, value):
        (folder / 'recovery.env').write_text(f'HUB_RECOVERY_MODE=enforced\nHUB_RECOVERY_GENERATION={value}\n')

    def write(self, name, value):
        (self.old / 'operations/first' / name).write_text(json.dumps(value))

    def grant(self, name, number, capabilities, app=APP):
        operation = f'{number}2222222-2222-4222-8222-222222222222'
        self.write(f'grant-app-{name}.operation.json', {'intent': {'operation_id': operation, 'mode': 'normal', 'space_id': SPACE, 'app_id': app,
                                                                   'grant': {'capabilities': capabilities, 'source_ids': []}}})
        return operation

    def server(self, command, *arguments):
        given = dict(zip(arguments[::2], arguments[1::2]))
        self.calls.append((command, given))
        if command in self.refuse:
            raise restore.Refused(command, self.refuse[command])
        if '--prepare-operation' in given:
            (self.control / 'operations' / given['--prepare-operation'].relative_to(restore.INSIDE)).write_text('{}')
            return {'prepared': True}
        operation = given['--operation-file']
        if operation.parent.name == 'earlier':
            found = operation.name.split('.')[1]
            if found not in self.dates:
                raise restore.Refused(command, restore.NOT_DONE)
            return {'committed_at': self.dates[found]}
        return {'state': 'closed', 'revision': 3, 'committed_at': self.loaded} if command == 'recovery-prepare' else {'state': 'open', 'revision': 4}

    def prepare(self):
        return run(restore, 'prepare', '--copy', self.copy, '--old-machine', 'switched off')

    def here(self, name):
        return json.loads((self.control / f'operations/restore-{NEW}' / name).read_text())

    def test_the_declarations_bind_the_copy_both_numbers_and_the_printed_revision(self):
        self.assertEqual(self.prepare()[0], 0)
        self.assertEqual(run(restore, 'open')[0], 0)
        folder = self.control / f'operations/restore-{NEW}'
        record, declared, opened = (self.here(name) for name in ('preparation-record.json', 'recovery-prepare.input.json', 'recovery-open.input.json'))
        self.assertEqual((record['installation_id'], record['kind'], record['never_opened'], record['generation'], record['previous_generation'],
                          record['allowances']), (PLACE, 'restore', False, NEW, OLD, []))
        self.assertEqual(record['backup_manifest_sha256'], restore.sha(folder / 'backup-manifest.txt'))
        self.assertIn(hashlib.sha256(b'animus.dump').hexdigest() + '  animus.dump', (folder / 'backup-manifest.txt').read_text())
        self.assertEqual(declared['record_sha256'], restore.sha(folder / 'preparation-record.json'))
        self.assertEqual((opened['operation_origin'], opened['expected_closed_revision'], opened['repair_record_sha256']),
                         (NEW, 3, restore.sha(folder / 'repair-record.json')))
        self.assertTrue(all(path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600) for path in folder.rglob('*') if 'operation.json' not in path.name))

    def test_each_part_runs_again_with_the_same_files(self):
        self.prepare()
        folder = self.control / f'operations/restore-{NEW}'
        before = {path: path.read_bytes() for path in folder.glob('*.input.json')}
        (folder / 'recovery-prepare.operation.json').write_text('{"half')
        (folder / 'prepare.receipt.json').unlink()
        self.assertEqual(self.prepare()[0], 0)
        self.assertEqual(before, {path: path.read_bytes() for path in before})
        self.assertEqual(run(restore, 'open')[0], 0)
        self.assertEqual(run(restore, 'open')[0], 0)
        self.assertIn('Nothing changed', self.prepare()[1])

    def test_dumps_loaded_again_have_to_be_opened_again(self):
        self.prepare(), run(restore, 'open')
        self.loaded = 'again'
        self.assertIn('PREPARED', self.prepare()[1])
        self.assertEqual(self.here('prepare.receipt.json')['committed_at'], 'again')
        self.assertEqual(run(restore, 'rights', '--owner-token', self.token)[0], 1)
        self.assertEqual(run(restore, 'open')[0], 0)
        self.assertIn('Nothing changed', self.prepare()[1])

    def test_a_second_restore_still_knows_the_apps_by_name(self):
        self.prepare(), run(restore, 'open')
        shutil.rmtree(self.old / 'operations')
        shutil.copytree(self.control, self.old, dirs_exist_ok=True)  # the copy of the night after
        self.number(self.control, OTHER)
        self.assertEqual((self.prepare()[0], run(restore, 'open')[0]), (0, 0))
        self.assertIn('Give back to Alkion?', run(restore, 'rights', '--owner-token', self.token)[1])

    def test_a_wrong_order_or_number_is_one_sentence_and_nothing_is_done(self):
        cases = ((('open',), None, 'has not finished'), (('rights', '--owner-token', self.token), None, 'has not finished'),
                 (('prepare', '--copy', self.copy, '--old-machine', 'off'), lambda: self.number(self.control, OLD), 'still the one of the copy'),
                 (('prepare', '--copy', self.copy, '--old-machine', 'off'), (self.old / 'recovery.env').unlink, 'no recovery number'),
                 (('prepare', '--copy', self.control, '--old-machine', 'off'), None, 'Not in'))
        for arguments, change, words in cases:
            with self.subTest(words=words, part=arguments[0]):
                if change: change()
                code, shown = run(restore, *arguments)
                self.assertEqual((code, shown.count('\n')), (1, 1))
                self.assertIn(words, shown)
        self.assertEqual(self.calls, [])
        self.assertEqual(list((self.control / 'operations').iterdir()), [self.token])

    def test_a_refusal_shows_the_reason_and_what_to_look_at(self):
        self.refuse['recovery-prepare'] = 'recovery_unavailable'
        code, shown = self.prepare()
        self.assertEqual(code, 1)
        self.assertRegex(shown, r'^STOPPED: recovery-prepare was refused: recovery_unavailable\. .*step 4')

    def test_the_last_rights_really_given_come_back_and_only_after_yes(self):
        self.prepare(), run(restore, 'open')
        self.calls.clear()
        code, shown = run(restore, 'rights', '--owner-token', self.token, answers='yes\n')  # the second question gets no answer
        self.assertEqual(code, 0)
        self.assertRegex(shown, r'(?s)Alkion.*given on 2026-12-01.*Give back to')
        self.assertNotIn('a:all', shown)
        sealed = [given for _, given in self.calls if '--prepare-operation' in given]
        self.assertEqual([(given['--app'], given['--capabilities'], given['--recovery-generation']) for given in sealed], [(APP, 'a:read', NEW)])
        self.assertIn('Not given.', shown)

    def test_without_an_answer_no_rights_come_back(self):
        self.prepare(), run(restore, 'open')
        self.assertEqual(run(restore, 'rights', '--owner-token', self.token)[0], 0)
        self.assertFalse(list(self.control.glob(f'operations/restore-{NEW}/grant-app.*')))

    def test_the_launcher_is_called_and_its_last_line_is_the_reason(self):
        launcher = self.copy / 'launcher'
        launcher.write_text('#!/bin/sh\n[ "$7" = good ] && echo \'{"asked":"\'"$*"\'"}\' && exit\necho first >&2; echo "REFUSED: no" >&2; exit 1\n')
        launcher.chmod(0o755)
        with patch.object(restore, 'LAUNCHER', str(launcher)):
            self.assertEqual(SERVER('good', '--x', Path('/y')), {'asked': '--profile operator run --rm migrate db good --x /y'})
            with self.assertRaisesRegex(Exception, '^bad was refused: no\\.$'):
                SERVER('bad')


class Login(http.server.BaseHTTPRequestHandler):
    """Gives a token for any code; the test looks at what was asked."""
    asked, change = [], {}

    def do_POST(self):
        form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers['Content-Length'])).decode()))
        self.asked.append((self.path, self.headers['Host'], form))
        said = {'iss': 'http://login.test/application/o/alkion-lan/', 'aud': 'alkion-lan', 'sub': 'me', 'nonce': self.change.get('nonce')}
        token = 'x.' + base64.urlsafe_b64encode(json.dumps(said).encode()).decode().rstrip('=') + '.secret-token'
        body = json.dumps({'access_token': token, 'id_token': token, 'expires_in': 600}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *arguments):
        pass


class OwnerTokenTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file, env = Path(temp.name, 'owner.token'), Path(temp.name, '.env')
        env.write_text('CT_IPV4=127.0.0.1\nLOGIN_FQDN=login.test\n')
        Login.asked, Login.change = [], {}
        login = http.server.HTTPServer(('127.0.0.1', 0), Login)
        threading.Thread(target=login.serve_forever, daemon=True).start()
        self.addCleanup(login.server_close)
        self.addCleanup(login.shutdown)
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            port = free.getsockname()[1]
        for name, value in (('ENV', env), ('PORT', port), ('USER', os.getuid()), ('LOGIN_PORT', login.server_port), ('WAIT', 5)):
            self.enterContext(patch.object(owner, name, value))
        self.enterContext(patch.object(owner.os, 'geteuid', return_value=0))
        self.port = port

    def sign_in(self, nonce=None, **answer):
        """Run the sign-in and bring the browser's answer back; what was shown, and the address's values."""
        result, shown, ready = [], io.StringIO(), threading.Event()
        real = owner.wait_for_code

        def wait(state, say):
            def told():
                say()
                ready.set()
            return real(state, told)

        def program():
            with patch.object(owner, 'wait_for_code', wait), contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
                result.append(owner.main(['sign-in', '--out', str(self.file)]))
        thread = threading.Thread(target=program)
        thread.start()
        self.assertTrue(ready.wait(5))
        values = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(re.search(r'http://login\S+', shown.getvalue())[0]).query))
        Login.change['nonce'] = nonce or values['nonce']
        for path in ('/favicon.ico', '/callback?code=stolen&state=wrong'):
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(f'http://127.0.0.1:{self.port}{path}')
        answer = {'code': 'secret-code', **answer}
        urllib.request.urlopen(f'http://127.0.0.1:{self.port}/callback?' + urllib.parse.urlencode({**answer, 'state': values['state']})).read()
        thread.join(10)
        return result[0], shown.getvalue(), values

    def test_sign_in_writes_only_the_token_and_shows_no_secret(self):
        code, shown, values = self.sign_in()
        self.assertEqual(code, 0)
        self.assertTrue(self.file.read_text().endswith('.secret-token\n'))
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        path, host, form = Login.asked[0]
        self.assertEqual((path, host, form['code'], form['redirect_uri']), ('/application/o/token/', 'login.test', 'secret-code', owner.BACK))
        digest = hashlib.sha256(form['code_verifier'].encode()).digest()
        self.assertEqual(values['code_challenge'], base64.urlsafe_b64encode(digest).decode().rstrip('='))
        for secret in ('secret-token', 'secret-code', form['code_verifier']):
            self.assertNotIn(secret, shown)
        self.assertIn('good for 10 minutes', shown)

    def test_an_answer_that_is_not_ours_leaves_no_file(self):
        self.assertEqual(self.sign_in(nonce='of somebody else')[0], 1)
        self.assertFalse(self.file.exists())

    def test_a_refused_sign_in_asks_for_no_token(self):
        self.assertEqual(self.sign_in(code='')[0], 1)
        self.assertEqual((Login.asked, self.file.exists()), ([], False))

    def test_nobody_signs_in(self):
        with patch.object(owner, 'WAIT', 0.1):
            self.assertIn('within five minutes', run(owner, 'sign-in', '--out', self.file)[1].splitlines()[-1])
        self.assertFalse(self.file.exists())

    def test_an_old_file_is_never_overwritten(self):
        self.file.write_text('earlier')
        self.assertEqual(run(owner, 'sign-in', '--out', self.file)[0], 1)
        self.assertEqual(self.file.read_text(), 'earlier')

    def test_end_revokes_and_deletes_also_without_the_login(self):
        self.file.write_text('a.b.secret-token\n')
        self.assertEqual(run(owner, 'end', self.file)[0], 0)
        self.assertEqual((Login.asked[0][0], Login.asked[0][2]['token'], self.file.exists()), ('/application/o/revoke/', 'a.b.secret-token', False))
        self.file.write_text('a.b.secret-token\n')
        with patch.object(owner, 'LOGIN_PORT', self.port):
            code, shown = run(owner, 'end', self.file)
        self.assertEqual((code, self.file.exists()), (1, False))
        self.assertNotIn('secret-token', shown)

    def test_end_leaves_a_file_without_a_token_alone(self):
        self.file.write_text('something else\n')
        self.assertEqual(run(owner, 'end', self.file)[0], 1)
        self.assertEqual((Login.asked, self.file.read_text()), ([], 'something else\n'))


if __name__ == '__main__':
    unittest.main()
