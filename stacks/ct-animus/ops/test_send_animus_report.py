#!/usr/bin/env python3
"""Offline tests of ops/send-animus-report; no container, database or systemd.

`docker` and `systemctl` are stood in for; the monitor is a small server on this machine
that writes down what arrives. ops/check-report-events.py runs the same count against a
real Authentik database.
"""
import http.server
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader('report', str(HERE / 'send-animus-report'))
spec = importlib.util.spec_from_loader('report', loader)
report = importlib.util.module_from_spec(spec)
loader.exec_module(report)

NOW = 1_800_000_000
TOKEN = 'T0ken-that-must-never-show-' + 'a' * 24
PASSED = {'LoadState': 'loaded', 'ActiveState': 'inactive', 'SubState': 'dead', 'Result': 'success',
          'ExecMainStatus': '0', 'ExecMainExitTimestamp': f'@{NOW - 3600}'}
SIGN_INS, CHECK = (f'/api/v1/endpoints/important_animus-{name}/external'
                   for name in ('failed-sign-ins', 'report-and-setup-check'))
RUNNING = PASSED | {'ActiveState': 'activating', 'SubState': 'start', 'ExecMainExitTimestamp': ''}


class Monitor(http.server.ThreadingHTTPServer):
    """Answers each POST with the next of `answers` (the last one stays)."""

    def __init__(self):
        self.received, self.answers = [], [200]
        super().__init__(('127.0.0.1', 0), Handler)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        url = urlsplit(self.path)
        self.server.received.append((url.path, {k: v[0] for k, v in parse_qs(url.query).items()},
                                     self.headers.get('Authorization')))
        answer = self.server.answers.pop(0) if len(self.server.answers) > 1 else self.server.answers[0]
        if answer is None:  # the connection ends without an answer
            self.close_connection = True
            return
        self.send_response(answer)
        if answer == 302:
            self.send_header('Location', '/elsewhere')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        self.server.received.append(('GET ' + self.path, {}, self.headers.get('Authorization')))
        self.send_response(200)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, *args):
        pass


class Report(unittest.TestCase):
    def setUp(self):
        self.monitor = Monitor()
        threading.Thread(target=self.monitor.serve_forever, daemon=True).start()
        self.addCleanup(self.monitor.server_close)
        self.addCleanup(self.monitor.shutdown)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.url = f'http://127.0.0.1:{self.monitor.server_address[1]}'
        self.settings = self.write(f'# comment\nMONITOR_URL={self.url}\nREPORT_TOKEN={TOKEN}\n')
        self.failed, self.units, self.commands, self.slept = '0', [PASSED], [], []
        self.up = 3600.0

    def write(self, text, mode=0o600):
        path = Path(self.directory.name) / 'report.env'
        path.write_text(text)
        path.chmod(mode)
        return path

    def runner(self, command, **kwargs):
        self.commands.append((command, kwargs.get('input')))
        if command[0] == 'docker':
            if isinstance(self.failed, Exception):
                raise self.failed
            if self.failed is None:
                return subprocess.CompletedProcess(command, 2, '', 'psql: error: connection refused')
            return subprocess.CompletedProcess(command, 0, self.failed + '\n', '')
        unit = self.units.pop(0) if len(self.units) > 1 else self.units[0]
        if unit is None:
            return subprocess.CompletedProcess(command, 1, '', 'Failed to connect to bus')
        return subprocess.CompletedProcess(command, 0, ''.join(f'{k}={v}\n' for k, v in unit.items()), '')

    def run_report(self, *extra):
        out = io.StringIO()
        status = report.main(['--settings', str(self.settings), *extra], runner=self.runner, now=lambda: NOW,
                             sleep=self.slept.append, owner=os.getuid(), out=out, uptime=lambda: self.up)
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertNotIn('127.0.0.1', out.getvalue())
        for command, text in self.commands:
            self.assertNotIn(TOKEN, ' '.join(command) + (text or ''))
        return status, out.getvalue()

    def sent(self):
        """What the monitor got: the two halves in order, each with its success and reason."""
        received, self.monitor.received = self.monitor.received, []
        self.assertEqual([entry[0] for entry in received], [SIGN_INS, CHECK])
        self.assertEqual({entry[2] for entry in received}, {f'Bearer {TOKEN}'})
        return [(query['success'], query.get('error')) for _, query, _ in received]

    def check(self, sign_ins=None, setup=None):
        """Runs the report; each half is good, or bad with these words."""
        status, out = self.run_report()
        wanted = [('false', reason) if reason else ('true', None) for reason in (sign_ins, setup)]
        self.assertEqual((status, self.sent()), (0, wanted), out)

    def test_failed_sign_ins_on_both_sides_of_the_limit(self):
        for count, reason in (('0', None), ('9', None), ('10', 'too many failed sign-ins'),
                              ('4000', 'too many failed sign-ins')):
            with self.subTest(count):
                self.failed = count
                self.check(sign_ins=reason)

    def test_the_count_is_read_only_and_of_the_last_hour(self):
        self.run_report('--db-container', 'some-db')
        command, query = next(entry for entry in self.commands if entry[0][0] == 'docker')
        self.assertIn('some-db', command)
        self.assertIn('PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=20000', command)
        self.assertTrue(query.startswith('BEGIN READ ONLY;'))
        self.assertIn("action = 'login_failed' AND created > now() - interval '1 hour'", query)
        # And the tries with names that no account has, which are no events.
        self.assertIn("public.authentik_policies_reputation_reputation r", query)
        self.assertIn("r.updated > now() - interval '1 hour'", query)
        self.assertIn("upper(u.username) = upper(r.identifier)", query)

    def test_a_count_that_cannot_be_had_is_bad(self):
        for value in (None, OSError('no docker'), subprocess.TimeoutExpired('docker', 30), '', 'x', '1\n2'):
            with self.subTest(repr(value)):
                self.failed = value
                self.check(sign_ins="the login's event list can't be read")

    def test_the_setup_check(self):
        day = 26 * 3600
        for name, unit, reason in (
                ('passed just under 26 hours ago', PASSED | {'ExecMainExitTimestamp': f'@{NOW - day + 1}'}, None),
                ('passed 26 hours ago', PASSED | {'ExecMainExitTimestamp': f'@{NOW - day}'},
                 'the setup check is older than 26 hours'),
                ('failed', PASSED | {'ActiveState': 'failed', 'Result': 'exit-code', 'ExecMainStatus': '1'},
                 'the setup check failed'),
                ('stopped by a signal', PASSED | {'ActiveState': 'failed', 'Result': 'timeout'},
                 'the setup check failed'),
                ('failed and then reset', PASSED | {'ExecMainStatus': '2'}, 'the setup check failed'),
                ('never run', PASSED | {'ExecMainExitTimestamp': ''}, 'the setup check has not run'),
                ('unknown to systemd', PASSED | {'LoadState': 'not-found', 'ExecMainExitTimestamp': ''},
                 'the setup check is unknown'),
                ('no answer from systemd', None, "the setup check can't be asked")):
            with self.subTest(name):
                self.units = [unit]
                self.check(setup=reason)

    def test_a_running_check_is_waited_for(self):
        self.units = [RUNNING, RUNNING, PASSED]
        self.check()
        self.assertEqual(self.slept, [10, 10])
        self.units, self.slept = [RUNNING], []
        self.check(setup='the setup check is still running')
        self.assertEqual(self.slept, [10] * 6)

    def test_both_reasons(self):
        self.failed, self.units = '12', [PASSED | {'ExecMainStatus': '1', 'Result': 'exit-code'}]
        self.check('too many failed sign-ins', 'the setup check failed')

    def test_just_after_a_start_a_check_that_has_not_run_is_no_failure(self):
        never = PASSED | {'ExecMainExitTimestamp': ''}
        for up, reason in ((0.0, None), (599.9, None), (600.0, 'the setup check has not run'),
                           (float('inf'), 'the setup check has not run')):
            with self.subTest(up=up):
                self.up, self.units = up, [never]
                self.check(setup=reason)
        # Everything else counts from the first minute.
        self.up = 30.0
        self.units = [never | {'Result': 'exit-code', 'ExecMainStatus': '1'}]
        self.check(setup='the setup check failed')
        self.units = [PASSED | {'ExecMainExitTimestamp': f'@{NOW - 27 * 3600}'}]
        self.check(setup='the setup check is older than 26 hours')

    def test_the_uptime_is_read(self):
        file = Path(self.directory.name) / 'uptime'
        file.write_text('123.45 678.90\n')
        self.assertEqual(report.read_uptime(file), 123.45)
        file.write_text('')
        self.assertEqual(report.read_uptime(file), float('inf'))
        self.assertEqual(report.read_uptime(file.with_name('none')), float('inf'))

    def test_a_monitor_that_does_not_take_it(self):
        for name, answers, said in (('401', [401], 'HTTP 401'), ('500', [500], 'HTTP 500'),
                                    ('nothing', [None], 'no answer'), ('a redirect', [302], 'HTTP 302')):
            with self.subTest(name):
                self.monitor.received, self.monitor.answers, self.slept = [], list(answers), []
                status, out = self.run_report()
                self.assertEqual(status, 1, out)
                self.assertIn(f'not delivered: sign-ins good, setup check good; the monitor gave {said}', out)
                self.assertEqual(self.slept, [20, 60, 120])
                # Four tries of the first half, the redirect was not followed, and the half
                # that stops the monitor's waiting is not sent.
                self.assertEqual([entry[0] for entry in self.monitor.received], [SIGN_INS] * 4)

    def test_the_second_half_alone_not_taken(self):
        self.monitor.answers = [200, 404]
        status, out = self.run_report()
        self.assertEqual(status, 1, out)
        self.assertIn('the monitor gave HTTP 404', out)
        self.assertEqual([entry[0] for entry in self.monitor.received], [SIGN_INS] + [CHECK] * 4)

    def test_a_monitor_that_comes_back(self):
        self.monitor.answers = [500, None, 200]
        status, out = self.run_report()
        self.assertEqual((status, [entry[0] for entry in self.monitor.received], self.slept),
                         (0, [SIGN_INS] * 3 + [CHECK], [20, 60]), out)

    def test_nobody_listens(self):
        self.settings = self.write(f'MONITOR_URL=http://127.0.0.1:1\nREPORT_TOKEN={TOKEN}\n')
        status, out = self.run_report()
        self.assertEqual(status, 1)
        self.assertIn('the monitor gave no answer', out)

    def test_broken_settings_send_nothing(self):
        good = f'MONITOR_URL={self.url}\nREPORT_TOKEN={TOKEN}\n'
        for name, text, mode in (('open to others', good, 0o640), ('no token', f'MONITOR_URL={self.url}\n', 0o600),
                                 ('doubled', good + good, 0o600), ('extra', good + 'OTHER=1\n', 0o600),
                                 ('short token', f'MONITOR_URL={self.url}\nREPORT_TOKEN=abc\n', 0o600),
                                 ('token with a space', good.replace(TOKEN, TOKEN + ' x'), 0o600),
                                 ('address with a path', good.replace(self.url, self.url + '/api'), 0o600),
                                 ('address with a query', good.replace(self.url, self.url + '?x=1'), 0o600),
                                 ('address with a user', good.replace('//', '//user:pw@'), 0o600),
                                 ('the placeholder', good.replace(TOKEN, 'REPLACE_WITH_THE_TOKEN'), 0o600)):
            with self.subTest(name):
                self.settings = self.write(text, mode)
                status, out = self.run_report()
                self.assertEqual((status, self.monitor.received, self.commands), (2, [], []), out)

    def test_settings_of_another_user_or_through_a_link(self):
        out = io.StringIO()
        status = report.main(['--settings', str(self.settings)], runner=self.runner, owner=os.getuid() + 1, out=out)
        self.assertEqual(status, 2)
        link = Path(self.directory.name) / 'link.env'
        link.symlink_to(self.settings)
        self.settings = link
        self.assertEqual(self.run_report()[0], 2)
        self.assertEqual(self.monitor.received, [])

    def test_the_example_needs_only_a_token(self):
        text = (HERE / 'report.env.example').read_text()
        url, token = report.read_settings(self.write(text.replace('REPLACE_WITH_THE_TOKEN', 'f' * 64)), os.getuid())
        self.assertEqual((url, token), ('http://192.168.3.12:8080', 'f' * 64))


if __name__ == '__main__':
    unittest.main()
