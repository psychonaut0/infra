#!/usr/bin/env python3
"""Offline tests of ops/lock-person; no container. `docker` and the server's command are
stood in for. ops/check-lock-person.py runs the same program against a real Authentik.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


lock = load('lock_person', HERE / 'lock-person')
NAME, PERSON, SECRET = 'anna', '01890a5d-ac96-774b-bcce-b302099a8057', 'TOPSECRET'
COUNTS = {'api_tokens': 1, 'app_connections': 0, 'page_sessions': 2, 'phone_sign_ins': 1}
FOUND, OFF, ENDED = (PERSON + '\n', '', 0), ('{"event": "x"}\nlock-person: off\n', '', 0), (json.dumps(COUNTS) + '\n', '', 0)


class LockPerson(unittest.TestCase):
    def run_with(self, *arguments, look=FOUND, login=OFF, server=ENDED, root=True):
        """The exit code and what was said. An answer is (output, errors, code) or an exception."""
        self.calls = []

        def runner(command, **options):
            kind = 'server' if command[0].endswith('compose.py') else 'look' if 'psql' in command else 'login'
            self.calls.append((kind, command, options))
            answer = {'look': look, 'login': login, 'server': server}[kind]
            if isinstance(answer, BaseException):
                raise answer
            return subprocess.CompletedProcess(command, answer[2], answer[0], answer[1])
        said = io.StringIO()
        with mock.patch.object(lock.os, 'geteuid', return_value=0 if root else 1000), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = lock.main(list(arguments), runner=runner)
        for secret in (NAME, PERSON, PERSON.upper(), SECRET):
            self.assertNotIn(secret, said.getvalue())
        return code, said.getvalue()

    def order(self):
        return [kind for kind, *_ in self.calls]

    def test_both_halves_in_their_order(self):
        code, said = self.run_with(NAME)
        self.assertEqual((code, self.order()), (0, ['look', 'login', 'server']))
        self.assertEqual(said.splitlines()[-1], 'LOCKED OUT, in the login and at the server.')
        self.assertIn('api_tokens 1, app_connections 0, page_sessions 2, phone_sign_ins 1', said)
        look, login, server = self.calls
        self.assertIn(f'who={NAME}', look[1])
        self.assertIn('PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=20000', look[1])
        self.assertIn(f'WHO={PERSON}', login[1])
        self.assertEqual(server[1], ['/usr/local/lib/animus-backup/compose.py', '--profile', 'operator', 'run', '--rm', 'migrate',
                                     'db', 'revoke-access', '--account', PERSON])

    def test_the_guarded_launcher_takes_this_form(self):
        with mock.patch.object(sys, 'path', [str(HERE.parent / 'backup'), *sys.path]):
            launcher = load('launcher', HERE.parent / 'backup/compose.py')
        self.assertEqual(lock.SERVER[1:6], launcher.OPERATOR)

    def test_an_id_needs_no_look_up(self):
        for given in (PERSON, PERSON.upper()):
            code, _ = self.run_with(given)
            self.assertEqual((code, self.order(), self.calls[1][1][-1]), (0, ['login', 'server'], PERSON))

    def test_a_wrong_name_does_nothing(self):
        code, said = self.run_with(NAME, look=('', '', 0))
        self.assertEqual((code, self.order()), (1, ['look']))
        self.assertTrue(said.startswith('NOBODY HAS THIS NAME. Nothing was done.'))

    def test_a_wrong_id_fails_in_both_halves(self):
        code, said = self.run_with(PERSON, login=('lock-person: nobody\n', '', 0), server=('', 'REFUSED: unknown account\n', 1))
        self.assertEqual((code, self.order()), (1, ['login', 'server']))
        self.assertIn('the login knows nobody with this ID', said)
        self.assertIn('REFUSED: unknown account', said)
        self.assertIn('NOT FINISHED. Neither half worked', said)

    def test_the_login_fails_and_the_server_s_half_still_runs(self):
        for login in (('', 'container is not running ' + SECRET, 1), ('lock-person: on\n', '', 0), ('lock-person: off\n', '', 1), (SECRET, '', 0),
                      ('lock-person: off\nlock-person: on\n', '', 0), subprocess.TimeoutExpired('docker', 180), FileNotFoundError(SECRET)):
            with self.subTest(login=login):
                code, said = self.run_with(NAME, login=login)
                self.assertEqual((code, self.order()), (1, ['look', 'login', 'server']))
                self.assertIn('done: api_tokens 1', said)
                self.assertTrue(said.splitlines()[-1].startswith('NOT FINISHED. The person can sign in again at any moment.'), said)

    def test_the_server_fails(self):
        for server, reason in ((('', f'{SECRET}\nREFUSED: access not revoked\n', 1), 'REFUSED: access not revoked'),
                               (('', 'REFUSED: usage: hub-api db revoke-access (no arguments)\n', 1), 'no arguments'),
                               (('', f'REFUSED: no account {PERSON}\n', 1), 'REFUSED: no account …'),
                               (('', 'FAIL: operator launcher blocked; inspect hold/external control privately\n', 1), 'launcher blocked'),
                               ((SECRET, SECRET, 1), 'refused without a reason'), ((SECRET, '', 0), "isn't the counts"), (('{}', '', 0), "isn't the counts"),
                               (('[]', '', 0), "isn't the counts"), (('', '', 0), "isn't the counts"),
                               ((json.dumps({'token': SECRET}), '', 0), "isn't the counts"), ((json.dumps({SECRET: 1}), '', 0), "isn't the counts"),
                               (subprocess.TimeoutExpired('compose.py', 900), 'no answer within 900 seconds'), (PermissionError(SECRET), "can't be run")):
            with self.subTest(server=server):
                code, said = self.run_with(NAME, server=server)
                self.assertEqual((code, self.order()), (1, ['look', 'login', 'server']))
                self.assertIn(reason, said)
                self.assertTrue(said.splitlines()[-1].startswith('NOT FINISHED. No new sign-in, but a phone'), said)

    def test_no_look_up_is_said_and_nothing_is_done(self):
        for look in (('', SECRET, 1), (SECRET, '', 0), (f'{PERSON}\n{PERSON}\n', '', 0), subprocess.TimeoutExpired('docker', 30)):
            with self.subTest(look=look):
                code, said = self.run_with(NAME, look=look)
                self.assertEqual((code, self.order()), (1, ['look']))
                self.assertIn('NOT LOCKED OUT. Nothing was done', said)
                self.assertIn("with the person's ID instead of the name", said)

    def test_stopped_by_hand_is_not_finished(self):
        code, said = self.run_with(NAME, login=KeyboardInterrupt())
        self.assertEqual(code, 1)
        self.assertIn('STOPPED, SO NOT FINISHED', said)

    def test_only_root_and_only_a_name(self):
        code, said = self.run_with(NAME, root=False)
        self.assertEqual((code, self.calls), (1, []))
        self.assertIn('NOTHING WAS DONE', said)
        for given in ((), ('',), ('a\nb',), ('x' * 151,), (NAME, NAME)):
            with self.subTest(given=given), self.assertRaises(SystemExit) as ended:
                self.run_with(*given)
            self.assertEqual((ended.exception.code, self.calls), (2, []))


if __name__ == '__main__':
    unittest.main()
