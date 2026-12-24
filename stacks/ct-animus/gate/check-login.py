#!/usr/bin/env python3
"""The real login behind the real gate: what it takes as address, scheme and
client, asked by the server through auth-inside and by a visitor through the gate.

Takes some minutes and about 2 GB. Needs Docker, no root, and no internet once
the images are here. The setup is made up; the reviewed one has its own tests.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('gate', HERE / 'check-gate.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

LOGIN = 'ghcr.io/goauthentik/server:2026.8.7@sha256:1675a017c46ba7f4f15333aeafeeb64538c581673bcbcd36af872cdf7de4e7f7'
POSTGRES = 'postgres:17.11-bookworm@sha256:839fbb5a4942a7758dd93e18b42ea5649807491a0545b5eeeb8f0b8bb11857a5'
DISCOVERY = '/application/o/alkion-lan/.well-known/openid-configuration'
OLD, NEW, HOST = 'http://auth.lan', 'https://auth.example.org', 'auth.example.org'
SETUP = '''
from authentik.core.models import Application
from authentik.crypto.models import CertificateKeyPair
from authentik.flows.models import Flow
from authentik.providers.oauth2.models import OAuth2Provider
flow = Flow.objects.get(slug="default-provider-authorization-implicit-consent")
provider, _ = OAuth2Provider.objects.get_or_create(name="check", defaults=dict(client_id="alkion-lan", client_type="public",
    authorization_flow=flow, invalidation_flow=Flow.objects.get(slug="default-provider-invalidation-flow"), signing_key=CertificateKeyPair.objects.first()))
Application.objects.get_or_create(slug="alkion-lan", defaults=dict(name="check", provider=provider))
print("SETUP DONE")
'''


class Login(gate.Stage):
    """The stage of check-gate.py with the real login in place of its stand-in."""
    def up(self):
        super().up()
        run = gate.run
        run('docker', 'rm', '-f', self.stand_ins['auth'])
        self.postgres = f'{self.prefix}-postgres'
        run('docker', 'run', '-d', '--name', self.postgres, '--network', self.other, '--network-alias', 'auth-postgres', '-e', 'POSTGRES_USER=authentik', '-e', 'POSTGRES_PASSWORD=x',
            '-e', 'POSTGRES_DB=authentik', '--tmpfs', '/var/lib/postgresql/data:size=1g', POSTGRES)
        # The network settings are those of the stack: published nowhere, one alias
        # on the gate network, forwarding headers trusted only from there.
        run('docker', 'create', '--name', self.stand_ins['auth'], '--network', self.other, '--network-alias', 'auth-server', '--memory', '3g', '--cpus', '4', '--shm-size', '512m',
            *[f'-e={k}={v}' for k, v in {
                'AUTHENTIK_POSTGRESQL__HOST': 'auth-postgres', 'AUTHENTIK_POSTGRESQL__NAME': 'authentik', 'AUTHENTIK_POSTGRESQL__USER': 'authentik',
                'AUTHENTIK_POSTGRESQL__PASSWORD': 'x', 'AUTHENTIK_SECRET_KEY': 'e' * 128, 'AUTHENTIK_LISTEN__HTTP': '0.0.0.0:9000', 'AUTHENTIK_WEB__BASE_URL': OLD,
                'AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS': f'192.0.2.12/32,{self.gate_net}', 'AUTHENTIK_ERROR_REPORTING__ENABLED': 'false',
                'AUTHENTIK_DISABLE_UPDATE_CHECK': 'true', 'AUTHENTIK_DISABLE_STARTUP_ANALYTICS': 'true'}.items()], self.image, 'allinone')
        run('docker', 'network', 'connect', '--alias', 'auth-inside', self.stack_net, self.stand_ins['auth'])
        run('docker', 'start', self.stand_ins['auth'])

    def down(self):
        gate.run('docker', 'rm', '-f', '-v', getattr(self, 'postgres', f'{self.prefix}-postgres'), check=False)
        super().down()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', default='animus-login-check')
    parser.add_argument('--range', default='10.233.64.0/18')
    parser.add_argument('--image', default=LOGIN)
    options = parser.parse_args()
    run, end, failed = gate.run, [('Connection', 'close')], False
    with tempfile.TemporaryDirectory(prefix='animus-login-') as folder:
        stage, check = Login(options.prefix, options.range, Path(folder)), gate.Check()
        stage.image = options.image
        api, login = stage.stand_ins['api'], stage.stand_ins['auth']
        try:
            stage.up()
            for _ in range(120):
                if run('docker', 'exec', login, 'ak', 'healthcheck', check=False).returncode == 0:
                    break
                time.sleep(3)
            for _ in range(60):  # The default flows arrive with the first blueprints.
                made = run('docker', 'exec', login, 'ak', 'shell', '-c', SETUP, check=False, timeout=180)
                if 'SETUP DONE' in made.stdout:
                    break
                time.sleep(4)
            check.that('SETUP DONE' in made.stdout, 'no setup: ' + made.stderr[-400:])

            def ask(host, sent_as, headers, address=DISCOVERY):
                raw = gate.request(sent_as, 'GET', address, end + [('User-Agent', 'check-marker')], base=headers)
                status, got, body = gate.answer(stage.ask([raw], sender=api, host=host, port=9000, limit=30)[0])
                if b'chunked' in str(got.get('transfer-encoding')).encode():
                    body = b''.join(re.findall(rb'(?s)[0-9a-f]+\r\n(.*?)\r\n', body))
                return status, got, body

            def addresses(body):
                document = json.loads(body)
                return {document[k].split('/application/')[0] for k in ('issuer', 'jwks_uri', 'userinfo_endpoint', 'token_endpoint', 'authorization_endpoint')}
            # The server's question, as the contract has it: Host and scheme, no more.
            for origin in (OLD, NEW):
                scheme, name = origin.split('://')
                status, _, body = ask('auth-inside', name, [('X-Forwarded-Proto', scheme)])
                check.that(status == 200 and addresses(body) == {origin}, f'through auth-inside as {origin}: {status} {body[:200]}')
                status, _, body = ask('auth-server', name, [('X-Forwarded-Proto', scheme)])
                found = addresses(body) if status == 200 else set()
                check.that(status == 200 and (found == {origin}) == (scheme == 'http'), f'over another network as {origin}: {status} {found}')
            nets = json.loads(run('docker', 'inspect', api).stdout)[0]['NetworkSettings']['Networks']
            log = [json.loads(l) for l in (lambda r: r.stdout + r.stderr)(run('docker', 'logs', login)).splitlines() if 'check-marker' in l and l.startswith('{')]
            peers = {l.get('remote') for l in log}
            check.that(peers == {nets[stage.stack_net]['IPAddress'], nets[stage.other]['IPAddress']}, f'addresses in the login\'s log: {peers}')
            failed |= check.done('the server asks over the gate network, and only there the login takes its word for the scheme')

            # A visitor through the gate.
            visit = lambda address, method='GET', headers=(), body=b'': gate.answer(stage.ask([(HOST, method, address, end + list(headers), body)], limit=30)[0])
            status, got, body = visit(DISCOVERY, headers=[('X-Forwarded-Host', 'forged.example'), ('Forwarded', 'host=forged.example;proto=http'), ('User-Agent', 'visitor-marker')])
            if 'transfer-encoding' in got:
                body = b''.join(re.findall(rb'(?s)[0-9a-f]+\r\n(.*?)\r\n', body))
            check.that(status == 200 and addresses(body) == {NEW}, f'through the gate: {status} {body[:200]}')
            check.that(got.get('cache-control') == [gate.PAGE] and got.get('strict-transport-security') == ['max-age=31536000'], f'headers: {got}')
            log = [json.loads(l) for l in (lambda r: r.stdout + r.stderr)(run('docker', 'logs', login)).splitlines() if 'visitor-marker' in l and l.startswith('{')]
            check.that({l.get('remote') for l in log} == {gate.VISITOR} and {l.get('host') for l in log} == {HOST}, f'in the login\'s log: {[(l.get("remote"), l.get("host")) for l in log]}')
            status, got, _ = visit('/application/o/authorize/?response_type=code&client_id=alkion-lan&redirect_uri=https%3A%2F%2Fx%2F&scope=openid')
            check.that(status in (302, 400) and not any('auth.lan' in v or v.startswith('http:') for v in got.get('location', [])), f'authorize: {status} {got.get("location")}')
            status, got, _ = visit('/application/o/token/', 'POST', [('Content-Type', 'application/x-www-form-urlencoded')], b'grant_type=authorization_code&client_id=alkion-lan&code=x')
            check.that(status == 400 and got.get('cache-control') == [gate.PAGE], f'token: {status} {got.get("cache-control")}')
            failed |= check.done('a visitor through the gate: public address, https, and the client address of Cloudflare')

            # The token address closed to the outside. The server still changes its codes, inside.
            stage.token_address('closed')
            form = b'grant_type=authorization_code&client_id=alkion-lan&code=x'
            kind = [('Content-Type', 'application/x-www-form-urlencoded')]
            status, got, _ = visit('/application/o/token/', 'POST', kind, form)
            check.that(status == 403 and got.get('x-animus-gate') == ['closed'], f'token, closed: {status} {got}')
            raw = gate.request(HOST, 'POST', '/application/o/token/', end + kind, form, base=[('X-Forwarded-Proto', 'https')])
            status, got, body = gate.answer(stage.ask([raw], sender=api, host='auth-inside', port=9000, limit=30)[0])
            check.that(status == 400 and b'invalid_grant' in body and 'x-animus-gate' not in got, f'token, inside: {status} {body[:200]}')
            check.that(visit(DISCOVERY)[0] == 200, 'the login\'s description is closed too')
            stage.token_address('open')
            status, _, _ = visit('/application/o/token/', 'POST', kind, form)
            check.that(status == 400, f'token, open again: {status}')
            failed |= check.done('the token address closed outside, open inside, and opened again')

            # The page's files: each one the image holds has an open address, and kept are only style, script, font and picture.
            files = run('docker', 'exec', login, 'sh', '-c', 'cd /web/dist && find . -type f').stdout.split('\n')
            files = ['/static/dist/' + f[2:] for f in files if f]
            rule = re.search(r"@static expression.*?matches\('(\^/static/dist.*?)'\)", (HERE / 'Caddyfile').read_text())[1]
            # The admin pages' map has names with spaces; the login shows no map.
            unusual = [f for f in files if not re.match(rule, f) and '/assets/maps/' not in f]
            check.that(len(files) > 100 and not unusual, f'{len(files)} files, without an open address: {unusual[:8]}')
            sample = [next((f for f in files if f.endswith(e)), None) for e in ('.js', '.css', '.woff2', '.png', '.svg', '.map', '.json', '.txt')]
            for file in filter(None, sample):
                status, got, _ = visit(file)
                kept = not file.endswith(('.map', '.json', '.txt'))
                check.that(status == 200 and (got.get('cache-control') == [gate.PAGE]) != kept, f'{file}: {status} {got.get("cache-control")}')
                if kept:
                    print('    kept as the login says:', file.rsplit('.')[-1], got.get('cache-control'))
            status, got, _ = visit('/static/dist/no-such-file.js')
            check.that(status == 404 and got.get('cache-control') == [gate.PAGE], f'missing file: {status} {got.get("cache-control")}')
            failed |= check.done('the login page\'s files')
        finally:
            stage.down()
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
