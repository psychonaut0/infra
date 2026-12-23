#!/usr/bin/env python3
"""Offline checks of the P1 redesign isolation harness; starts nothing."""
import importlib.util
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('t4_actor', ROOT / 'actor.py')
actor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(actor)


class HarnessTests(unittest.TestCase):
    def test_run_script_stays_isolated(self):
        script = (ROOT / 'run.sh').read_text()
        self.assertIn('docker network create --internal', script)
        for forbidden in (' -p ', '--publish', 'docker.sock', '--network host', '--privileged', 'docker pull'):
            self.assertNotIn(forbidden, script)
        runs = re.findall(r'docker run [^\n]*', script)
        self.assertEqual(len(runs), 5)  # the file check of an image, Postgres, worker, server, actor
        common = re.search(r'common=\((.*?)\)', script, re.S).group(1)
        self.assertIn('--network "$n"', common)
        self.assertIn('docker run --rm --network none --user 1000:1000 --log-driver none --entrypoint sha256sum', runs[0])
        for line in runs[1:]:
            self.assertTrue('--network "$n"' in line or '--network "$(name)"' in line or '"${common[@]}"' in line, line)
        # Only the private state directory is mounted writable.
        writable = [m for m in re.findall(r'-v "([^"]+:[^"]+)"', script) if not m.endswith(':ro')]
        self.assertEqual(writable, ['$STATE:/state'])
        # The worker sees the installed blueprint where CT117's worker does, read-only.
        self.assertIn('-v "$STATE/bp:/blueprints/ct-animus:ro"', script)
        # The drift check only reads: it never gets a writable mount or a password.
        self.assertIn('python3 -I "$DRIFT" --db-container "$(name)-pg"', script)
        self.assertIn('stat -c %a "$STATE")" == 700', script)

    def test_up_receipt_records_provenance(self):
        script = (ROOT / 'run.sh').read_text()
        self.assertIn('{ provenance; exit 0; }', script)
        for field in ('"commit": git("rev-parse", "HEAD")', '"tree_clean"', '"blueprint_sha256"',
                      '"rollback_sha256"', '"drift_sha256"', '"auth_image_id"'):
            self.assertIn(field, script)

    def test_actor_reports_no_secrets_and_talks_only_to_the_fixture(self):
        source = (ROOT / 'actor.py').read_text()
        self.assertIn('http.client.HTTPConnection("auth-server", 9000', source)
        self.assertEqual(source.count('HTTPConnection('), 1)
        printed = re.findall(r'print\((.*)\)', source)
        self.assertEqual(printed, ['"T4ACTOR " + json.dumps(results, sort_keys=True)'])

    def test_campaign_stops_when_a_step_it_builds_on_failed(self):
        script = (ROOT / 'run.sh').read_text()
        campaign = script.split('  campaign)')[1]
        for step in ('39d-drift-forward', '132-drift-rollback', '134d-drift-rollback-old-image', '137-drift-reforward'):
            self.assertIn(f'must "$out/{step}.json" \'"pass": true\'', campaign)
        self.assertIn('05-drift-base 09-drift-base 14-drift-forward; do must', campaign)
        # An apply that is still running would save the old context over the new one.
        seed = (ROOT / 'seed.py').read_text()
        self.assertIn('    settle(instance)\n    instance.context = CONTEXT\n', seed)
        self.assertIn('raise SystemExit("the instance lost its context")', seed)
        self.assertIn('    settle(instance)\n    return {"valid": valid', seed)

    def test_accounts_that_must_stay_out_exist_and_never_sign_in_as_expected(self):
        import ast
        import json
        tree = ast.parse((ROOT / 'seed.py').read_text())
        values = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and node.targets[0].id in ('ELIGIBLE', 'USERS', 'NEVER_SIGNED_IN'):
                exec(compile(ast.Module([node], []), 'seed.py', 'exec'), values)
        never = values['NEVER_SIGNED_IN']
        self.assertEqual((len(set(never)), set(never) - set(values['USERS'])), (len(never), set()))
        expected = json.loads((ROOT.parent / 'expected' / 'redesign.json').read_text())
        self.assertEqual(expected['receipts']['121-sessions.json'], {
            'never_but_signed_in': [], 'never_checked': len(never), 'owner_has_session': True, 'owner_has_login_event': True})

        def signed_in(value):
            if isinstance(value, dict):
                yield value.get('session_user')
                for inner in value.values():
                    yield from signed_in(inner)
        self.assertEqual(set(signed_in(expected['receipts'])) & set(never), set())
        self.assertIn('t4-owner', set(signed_in(expected['receipts'])))

    def test_images_are_checked_by_their_files_before_use(self):
        script = (ROOT / 'run.sh').read_text()
        self.assertEqual(script.count('"$files" == "$expected"'), 1)
        self.assertIn('check_image "${2:-new}"\n', script.split('  up)')[1].split('docker network create')[0])
        self.assertIn('check_image "$2"; echo "$2" > "$STATE/image"; restart_auth ;;', script)
        for line in re.findall(r'^(?:OLD_)?AUTH_FILES=(.*)$', script, re.M):
            self.assertRegex(line, r'^([0-9a-f]{64},){2}[0-9a-f]{64}$')

    def test_each_browser_profile_has_a_connection_of_its_own(self):
        import ipaddress
        browser = actor.Browser()
        seen = {browser.address}
        for _ in range(20):
            browser.clear()
            seen.add(browser.address)
        self.assertGreater(len(seen), 15)
        for address in seen:
            self.assertIn(ipaddress.ip_address(address), ipaddress.ip_network('2001:db8::/33'))  # below the fixed ones
        fixed = actor.Browser(actor.WINDOW)
        fixed.clear()
        self.assertEqual(fixed.address, actor.WINDOW)
        slots = re.search(r'WINDOW_SLOTS = "animus-lan/password-try/(.*?/64)/"', (ROOT / 'seed.py').read_text()).group(1)
        self.assertEqual(str(ipaddress.ip_network(actor.WINDOW + '/64', strict=False)), slots)

    def test_notice_texts_are_those_of_the_blueprint_and_the_deployed_file(self):
        stack = ROOT.parents[2]
        for text, version in actor.NOTICES.items():
            name = 'blueprints/alkion-lan.yaml' if version == 'current' else 'rollback/alkion-lan-20261223-rollback.yaml'
            self.assertEqual((stack / name).read_text().count(text + '\n'), 1, version)

    def test_totp_matches_rfc_6238(self):
        key = b'12345678901234567890'
        self.assertEqual(actor.hotp(key, 59 // 30, digits=8), 94287082)
        self.assertEqual(actor.hotp(key, 1111111109 // 30, digits=8), 7081804)

    def test_pkce_is_s256(self):
        verifier, challenge = actor.pkce()
        self.assertTrue(43 <= len(verifier) <= 128)
        self.assertRegex(challenge, r'^[A-Za-z0-9_-]{43}$')


if __name__ == '__main__':
    unittest.main(verbosity=1)
