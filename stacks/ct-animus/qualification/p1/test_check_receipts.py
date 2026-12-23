#!/usr/bin/env python3
"""Offline checks of the comparison that decides whether a campaign passed."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('check_receipts', ROOT / 'check-receipts.py')
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
VARIES = {'applied_without_explicit_apply', 'commit', 'native_commit', 'auth_image_id', 'seconds_left_before',
          'slots_stored', 'raw_leaves_checked', 'raw_values_checked', 'keyed_values_checked', 'raw_positive_control',
          'executor_requests', 'executor_redirects'}


def full(value, shared, key=''):
    """A run in which everything is as expected."""
    if isinstance(value, str) and value.startswith('@'):
        return full(shared[value[1:]], shared, key)
    if isinstance(value, dict):
        return {k: full(v, shared, k) for k, v in value.items()}
    if isinstance(value, list):
        return [full(v, shared, key) for v in value]
    return 'any' if value == '*' else value


class CheckReceiptsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_with(self, campaign, change=lambda receipts: None):
        expected = json.loads((ROOT / 'expected' / f'{campaign}.json').read_text())
        receipts = {name: full(value, expected['shared']) for name, value in expected['receipts'].items()}
        change(receipts)
        results = Path(tempfile.mkdtemp(dir=self.folder))
        for name, value in receipts.items():
            if name.startswith('records/'):
                value = {**value, 'steps': []}
            (results / name).parent.mkdir(exist_ok=True)
            (results / name).write_text(value if isinstance(value, str) else json.dumps(value))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = check.main([campaign, str(results)], out)
        return status, out.getvalue().splitlines()

    def test_the_expected_run_passes(self):
        for campaign, count in (('redesign', 191), ('native', 60)):
            status, lines = self.run_with(campaign)
            self.assertEqual((status, json.loads(lines[-1])), (0, {
                'receipts': 'as expected', 'expected': count, 'found': count, 'differences': 0}))
            self.assertEqual(len(lines), 1)

    def test_every_single_deviation_fails(self):
        def value(receipts):
            receipts['30c-limit.json']['limit']['30_at_once_new_sessions'] = {'wrong_password': 11, 'refused:current': 19}

        def dirty(receipts):
            receipts['00-up.json']['tree_clean'] = False

        def passes(receipts):
            receipts['46-drift-inject-animus-lan-login-gate.json'].update({'pass': True, 'exit': 0})
        cases = {
            'a value': value, 'uncommitted changes': dirty, 'a fault nobody reported': passes,
            'missing': lambda r: r.pop('27-refresh.json'), 'empty': lambda r: r.update({'27-refresh.json': ''}),
            'cut off': lambda r: r.update({'27-refresh.json': '{"refresh":'}), 'null': lambda r: r.update({'27-refresh.json': 'null'}),
            'additional': lambda r: r.update({'27b-more.json': {}}),
            'a set that broke': lambda r: r.update({'21-main.json': {'main': {'harness_error': 'KeyError'}}}),
            'a missing case': lambda r: r['21-main.json']['main'].popitem(),
            'an additional case': lambda r: r['21-main.json']['main'].update(more=1),
            'another commit at the end': lambda r: r['140-end.json'].update(commit='other'),
            'another file at the end': lambda r: r['140-end.json'].update(blueprint_sha256='other'),
            'one instead of true': lambda r: r['05-drift-base.json'].update({'pass': 1}),
            'a varying value that is not there': lambda r: r['00-up.json'].update(commit=None),
        }
        for label, change in cases.items():
            with self.subTest(case=label):
                status, lines = self.run_with('redesign', change)
                self.assertEqual(status, 1)
                self.assertEqual(json.loads(lines[-1])['receipts'], 'different')
                self.assertGreaterEqual(len(lines), 2)

    def test_native_records_count_too(self):
        def used_again(receipts):
            receipts['records/replays.json']['harness_checks']['authorize_replay_same_jar'] = 'code_issued'
        self.assertEqual(self.run_with('native', used_again)[0], 1)
        self.assertEqual(self.run_with('native', lambda r: r.pop('records/happy.json'))[0], 1)

    def test_what_cannot_be_compared_is_no_success(self):
        out = io.StringIO()
        self.assertEqual(check.main([], out), 2)
        self.assertEqual(check.main(['other', str(self.folder)], out), 2)
        self.assertEqual(check.main(['redesign', str(self.folder / 'nothing')], out), 1)

    def test_only_what_varies_is_left_open(self):
        def stars(value, key=''):
            if isinstance(value, dict):
                for k, v in value.items():
                    # In an inventory, the hashes of the rules are keyed by the rule; the drift check compares those.
                    yield from stars(v, 'rule_sha256' if key == 'expression_sha256' else k)
            elif isinstance(value, list):
                for v in value:
                    yield from stars(v, key)
            elif value == '*':
                yield key
        for path in sorted((ROOT / 'expected').glob('*.json')):
            expected = json.loads(path.read_text())
            for key in set(stars([expected['shared'], expected['receipts']])):
                self.assertTrue(key in VARIES or key.endswith('_sha256'), key)

    def test_campaigns_end_with_the_comparison_and_wait_for_each_background_run(self):
        for campaign in ('redesign', 'native'):
            script = (ROOT / campaign / 'run.sh').read_text()
            body = script.split('  campaign)')[1].split('  down)')[0]
            self.assertEqual(body.count(' &\n'), 1)
            self.assertIn('slow+=("$!")', body)
            self.assertIn('for pid in "${slow[@]}"; do wait "$pid" || {', body)
            self.assertIsNone(re.search(r'^\s*wait\s*$', script, re.M))
            tail = body.rstrip().splitlines()[-2:]
            self.assertRegex(tail[0], r'" (redesign|native) "\$(out|OUT)" \|\| \{ echo .*failed.*; exit 1; \}$')
            self.assertEqual(tail[1].strip(), 'echo \'{"campaign": "done"}\' ;;')


if __name__ == '__main__':
    unittest.main(verbosity=1)
