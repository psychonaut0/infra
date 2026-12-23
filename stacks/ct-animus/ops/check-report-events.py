#!/usr/bin/env python3
"""The count of ops/send-animus-report against a real Authentik database.

Failed sign-ins are made the real way, through the login's own flow: a wrong password, an
unknown name and a wrong code. Then the program's own query counts them. Needs Docker, no
root and no way to the internet; a few minutes. Creates containers and a network named
after --prefix and removes exactly those again.

    python3 ops/check-report-events.py [--prefix name] [--subnet 10.233.200.0/28]
"""
import argparse
import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import time

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader('report', str(HERE / 'send-animus-report'))
spec = importlib.util.spec_from_loader('report', loader)
report = importlib.util.module_from_spec(spec)
loader.exec_module(report)

POSTGRES = 'postgres@sha256:839fbb5a4942a7758dd93e18b42ea5649807491a0545b5eeeb8f0b8bb11857a5'
AUTHENTIK = 'ghcr.io/goauthentik/server:2026.8.7'
PASSWORD = 'check-only-password-1'
BAD, NONE = 'too many failed sign-ins', None

# Runs inside the login's container: one sign-in through the default flow, as a browser does it.
VISITOR = r'''
import base64, hashlib, hmac, http.cookiejar, json, struct, sys, time, urllib.request
name, password, code = sys.argv[1:4]
url = 'http://127.0.0.1:9000/api/v3/flows/executor/default-authentication-flow/?query='
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def ask(body=None):
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    for cookie in jar:
        if cookie.name == 'authentik_csrf':
            headers['X-authentik-CSRF'] = cookie.value
    data = None if body is None else json.dumps(body).encode()
    with opener.open(urllib.request.Request(url, data, headers), timeout=30) as answer:
        return json.load(answer)
shown = ask()
for turn in range(6):
    stage = shown.get('component')
    if stage == 'ak-stage-identification':
        shown = ask({'component': stage, 'uid_field': name})
    elif stage == 'ak-stage-password':
        shown = ask({'component': stage, 'password': password})
        if shown.get('component') == stage:
            print('refused password'); break
    elif stage == 'ak-stage-authenticator-validate':
        if not shown.get('selected_challenge') and shown.get('device_challenges'):
            shown = ask({'component': stage, 'selected_challenge': shown['device_challenges'][0]})
        if code == 'right':
            key = bytes.fromhex(sys.argv[4])
            digest = hmac.new(key, struct.pack('>Q', int(time.time() // 30)), hashlib.sha1).digest()
            offset = digest[-1] & 15
            value = str((struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7fffffff) % 1000000).zfill(6)
        else:
            value = '000000'
        shown = ask({'component': stage, 'code': value})
        if shown.get('component') == stage:
            print('refused code'); break
    else:
        print('ended at', stage); break
'''


def docker(*args, check=True, text=None):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, input=text, timeout=600)
    if check and result.returncode != 0:
        raise SystemExit(f'docker {args[0]} failed: {result.stderr.strip()[-800:]}')
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--prefix', default='animus-report-check')
    parser.add_argument('--subnet', default='10.233.200.0/28')
    args = parser.parse_args()
    network, database = args.prefix, f'{args.prefix}-db'
    server, worker = f'{args.prefix}-server', f'{args.prefix}-worker'
    environment = [part for key, value in {
        'AUTHENTIK_SECRET_KEY': 'only-for-this-check-' + 'x' * 40,
        'AUTHENTIK_POSTGRESQL__HOST': database, 'AUTHENTIK_POSTGRESQL__USER': 'authentik',
        'AUTHENTIK_POSTGRESQL__NAME': 'authentik', 'AUTHENTIK_POSTGRESQL__PASSWORD': PASSWORD,
        'AUTHENTIK_BOOTSTRAP_PASSWORD': PASSWORD, 'AUTHENTIK_BOOTSTRAP_EMAIL': 'owner@example.org',
        'AUTHENTIK_DISABLE_UPDATE_CHECK': 'true', 'AUTHENTIK_ERROR_REPORTING__ENABLED': 'false',
        'AUTHENTIK_DISABLE_STARTUP_ANALYTICS': 'true'}.items() for part in ('-e', f'{key}={value}')]
    passed = 0

    def expect(name, got, wanted):
        nonlocal passed
        if got != wanted:
            raise SystemExit(f'FAILED: {name}: got {got!r}, wanted {wanted!r}')
        passed += 1
        print(f'ok: {name}: {got!r}')

    def sql(statement):
        return docker('exec', '-i', database, 'psql', '-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1', '-U', 'authentik',
                      '-d', 'authentik', '-f', '-', text=statement)

    def counted():
        return report.failed_sign_ins(database, subprocess.run)

    def events():
        return int(sql("SELECT count(*) FROM authentik_events_event WHERE action = 'login_failed';"))

    def visit(name, password, code='wrong', key=''):
        return docker('exec', '-i', server, 'python', '-', name, password, code, key, text=VISITOR)

    try:
        docker('network', 'create', '--internal', '--subnet', args.subnet, network)
        docker('run', '-d', '--name', database, '--network', network, '-e', f'POSTGRES_PASSWORD={PASSWORD}',
               '-e', 'POSTGRES_USER=authentik', '-e', 'POSTGRES_DB=authentik', POSTGRES)
        for name, role in ((server, 'server'), (worker, 'worker')):
            docker('run', '-d', '--name', name, '--network', network, '--shm-size', '512m', '--cpus', '3',
                   *environment, AUTHENTIK, role)
        print('waiting for the login to set itself up', flush=True)
        deadline = time.time() + 600
        while True:
            ready = subprocess.run(['docker', 'exec', database, 'psql', '-At', '-U', 'authentik', '-d', 'authentik',
                                    '-c', "SELECT (SELECT count(*) FROM authentik_flows_flowstagebinding b "
                                    "JOIN authentik_flows_flow f ON f.flow_uuid = b.target_id "
                                    "WHERE f.slug = 'default-authentication-flow') >= 4 AND EXISTS "
                                    "(SELECT 1 FROM authentik_core_user WHERE username = 'akadmin' "
                                    "AND password NOT LIKE '!%')"], capture_output=True, text=True)
            answering = subprocess.run(['docker', 'exec', server, 'ak', 'healthcheck'], capture_output=True)
            if ready.stdout.strip() == 't' and answering.returncode == 0:
                break
            if time.time() > deadline:
                raise SystemExit('the login did not come up')
            time.sleep(5)

        expect('a new login: nothing to count', (events(), counted()), (0, NONE))
        expect('a right password', visit('akadmin', PASSWORD), 'ended at xak-flow-redirect')
        expect('a sign-in that worked is another kind of event', events(), 0)
        for turn in range(7):
            expect(f'wrong password {turn + 1}', visit('akadmin', 'wrong'), 'refused password')
        expect('an unknown name', visit('nobody-at-all', 'wrong'), 'refused password')
        docker('exec', server, 'ak', 'shell', '-c',
               'from authentik.core.models import User\n'
               'from authentik.stages.authenticator_totp.models import TOTPDevice\n'
               'TOTPDevice.objects.create(user=User.objects.get(username="akadmin"), name="check",'
               ' key="11"*20, confirmed=True)')
        expect('a wrong code', visit('akadmin', PASSWORD), 'refused code')
        expect('nine failed sign-ins are still good', (events(), counted()), (9, NONE))
        expect('a tenth', visit('akadmin', 'wrong'), 'refused password')
        expect('ten are bad', (events(), counted()), (10, BAD))

        sql("UPDATE authentik_events_event SET created = now() - interval '61 minutes' WHERE event_uuid = "
            "(SELECT event_uuid FROM authentik_events_event WHERE action = 'login_failed' LIMIT 1);")
        expect('one of them older than an hour: nine', counted(), NONE)
        sql("UPDATE authentik_events_event SET created = now() - interval '59 minutes' "
            "WHERE action = 'login_failed';")
        expect('all ten 59 minutes old', counted(), BAD)
        sql("UPDATE authentik_events_event SET action = 'authorize_application' WHERE action = 'login_failed';")
        expect('ten events of another kind', counted(), NONE)

        expect('a database that is not there', report.failed_sign_ins(f'{args.prefix}-none', subprocess.run),
               "the login's event list can't be read")
        docker('pause', database)
        expect('a database that does not answer', counted(), "the login's event list can't be read")
        docker('unpause', database)
        docker('stop', database)
        expect('a stopped database', counted(), "the login's event list can't be read")
        print(f'passed: {passed} checks')
    finally:
        docker('unpause', database, check=False)
        docker('rm', '-f', '-v', server, worker, database, check=False)
        docker('network', 'rm', network, check=False)


if __name__ == '__main__':
    main()
