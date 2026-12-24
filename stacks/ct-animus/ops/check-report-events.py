#!/usr/bin/env python3
"""The count of ops/send-animus-report against a real Authentik database.

Failed sign-ins are made the real way, through a login flow that asks name and password on
one page, as ours does: wrong passwords, unknown names and a wrong code. Then the program's
own query counts them. At the end it runs the guide's commands for a known password and
refused codes (README.md) as they stand there. Needs Docker, no root and no way to the internet; a few minutes. Creates containers and a network named
after --prefix and removes exactly those again.

    python3 ops/check-report-events.py [--prefix name] [--subnet 10.233.200.0/28]
"""
import argparse
import importlib.machinery
import importlib.util
from pathlib import Path
import re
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

# Makes the throw-away login's default flow ask as `animus-lan-normal` does (blueprints/alkion-lan.yaml).
ONE_PAGE = r'''
from authentik.stages.identification.models import IdentificationStage
from authentik.stages.password.models import PasswordStage
stage = IdentificationStage.objects.get(name="default-authentication-identification")
stage.password_stage = PasswordStage.objects.get(name="default-authentication-password")
stage.user_fields = ["username"]
stage.case_insensitive_matching = True
stage.show_matched_user = True
stage.pretend_user_exists = True
stage.save()
'''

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
        shown = ask({'component': stage, 'uid_field': name, 'password': password})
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


def guide(container, name):
    """The guide's three commands for the machine, for this container and account."""
    text = (HERE / 'README.md').read_text()
    here = re.findall(r'^(docker exec .*ct-animus-auth-worker-1 ak .*)$', text, re.MULTILINE)
    there = re.findall(r'^ssh (?:-t )?ct-animus (.*ct-animus-auth-worker-1 ak .*)$', text, re.MULTILINE)
    if len(here) != 3 or [line.replace("'docker", 'docker').replace('"\' 2>', '" 2>') for line in there] != here:
        raise SystemExit("the guide's commands for the machine and over ssh are not the same three")
    return [line.replace('ct-animus-auth-worker-1', container).replace('NAME', name, 1) for line in here]


def docker(*args, check=True, text=None):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, input=text, timeout=600)
    if check and result.returncode != 0:
        raise SystemExit(f'docker {args[0]} failed: {result.stderr.strip()[-800:]}')
    return result.stdout.strip()


def names(prefix):
    return f'{prefix}-db', f'{prefix}-server', f'{prefix}-worker'


def start_login(prefix, subnet):
    """A throw-away login whose default flow asks name and password on one page.
    check-lock-person.py uses it too."""
    database, server, worker = names(prefix)
    environment = [part for key, value in {
        'AUTHENTIK_SECRET_KEY': 'only-for-this-check-' + 'x' * 40,
        'AUTHENTIK_POSTGRESQL__HOST': database, 'AUTHENTIK_POSTGRESQL__USER': 'authentik',
        'AUTHENTIK_POSTGRESQL__NAME': 'authentik', 'AUTHENTIK_POSTGRESQL__PASSWORD': PASSWORD,
        'AUTHENTIK_BOOTSTRAP_PASSWORD': PASSWORD, 'AUTHENTIK_BOOTSTRAP_EMAIL': 'owner@example.org',
        'AUTHENTIK_DISABLE_UPDATE_CHECK': 'true', 'AUTHENTIK_ERROR_REPORTING__ENABLED': 'false',
        'AUTHENTIK_DISABLE_STARTUP_ANALYTICS': 'true'}.items() for part in ('-e', f'{key}={value}')]
    docker('network', 'create', '--internal', '--subnet', subnet, prefix)
    docker('run', '-d', '--name', database, '--network', prefix, '-e', f'POSTGRES_PASSWORD={PASSWORD}',
           '-e', 'POSTGRES_USER=authentik', '-e', 'POSTGRES_DB=authentik', POSTGRES)
    for name, role in ((server, 'server'), (worker, 'worker')):
        docker('run', '-d', '--name', name, '--network', prefix, '--shm-size', '512m', '--cpus', '3',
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
    docker('exec', server, 'ak', 'shell', '-c', ONE_PAGE)


def remove_login(prefix):
    docker('unpause', names(prefix)[0], check=False)
    docker('rm', '-f', '-v', *names(prefix), check=False)
    docker('network', 'rm', prefix, check=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--prefix', default='animus-report-check')
    parser.add_argument('--subnet', default='10.233.200.0/28')
    args = parser.parse_args()
    database, server, worker = names(args.prefix)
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

    def number():
        return int(sql(report.QUERY))

    def events():
        return int(sql("SELECT count(*) FROM authentik_events_event WHERE action = 'login_failed';"))

    def visit(name, password, code='wrong', key=''):
        return docker('exec', '-i', server, 'python', '-', name, password, code, key, text=VISITOR)

    try:
        start_login(args.prefix, args.subnet)

        def wrong(name):
            expect(f'refused: {name}', visit(name, 'wrong'), 'refused password')

        def age(table, column, minutes, where='true'):
            sql(f"UPDATE {table} SET {column} = now() - interval '{minutes} minutes' WHERE {where};")

        event_table, try_table = 'authentik_events_event', 'authentik_policies_reputation_reputation'

        expect('a new login: nothing to count', (number(), counted()), (0, NONE))
        expect('a right name and password, on one page', visit('akadmin', PASSWORD), 'ended at xak-flow-redirect')
        expect('a sign-in that worked counts nothing', (events(), number()), (0, 0))
        for _ in range(3):
            wrong('akadmin')
        expect('wrong passwords of a known name', (events(), number()), (3, 3))
        wrong('AkAdmin')
        expect('a known name in other letters is counted once', (events(), number()), (4, 4))
        sql(f"UPDATE {try_table} SET identifier = 'AKADMIN' WHERE identifier = 'akadmin';")
        expect('however its row is written, it is no unknown name', number(), 4)
        for name in ('nobody-one', 'nobody-two', 'nobody-three'):
            wrong(name)
        expect('unknown names are no events, and are counted', (events(), number()), (4, 7))
        wrong('nobody-one')
        expect('the same unknown name again from the same address', number(), 7)
        docker('exec', server, 'ak', 'shell', '-c',
               'from authentik.core.models import User\n'
               'from authentik.stages.authenticator_totp.models import TOTPDevice\n'
               'TOTPDevice.objects.create(user=User.objects.get(username="akadmin"), name="check",'
               ' key="11"*20, confirmed=True)')
        expect('a wrong code', visit('akadmin', PASSWORD), 'refused code')
        wrong('nobody-four')
        expect('nine failed sign-ins are still good', (events(), number(), counted()), (5, 9, NONE))
        wrong('nobody-five')
        expect('ten are bad', (events(), number(), counted()), (5, 10, BAD))

        age(try_table, 'updated', 61, "identifier = 'nobody-two'")
        expect('an unknown name older than an hour: nine', (number(), counted()), (9, NONE))
        age(event_table, 'created', 61, "event_uuid = (SELECT event_uuid FROM authentik_events_event "
            "WHERE action = 'login_failed' LIMIT 1)")
        expect('a wrong password older than an hour: eight', number(), 8)
        def times():
            return sql(f"SELECT updated, expires FROM {try_table} WHERE identifier = 'nobody-two';")

        # The login moves only the row's score: a name counts in the hour of its first try.
        first = times()
        wrong('nobody-two')
        expect('a further try of that name leaves the times of its row', (times() == first, number()), (True, 8))
        age(try_table, 'updated', 59)
        age(event_table, 'created', 59, "action = 'login_failed'")
        expect('all ten 59 minutes old', (number(), counted()), (10, BAD))
        sql("UPDATE authentik_events_event SET action = 'authorize_application' WHERE action = 'login_failed';")
        expect('events of another kind: only the unknown names', (number(), counted()), (5, NONE))
        age(try_table, 'updated', 61)
        expect('all of it older than an hour', number(), 0)

        # What the guide says for a known password and refused codes.
        def shell(command, text=None):
            result = subprocess.run(['bash', '-c', command], capture_output=True, text=True, input=text, timeout=120)
            return (result.stdout.strip().splitlines() or [''])[-1]

        def right(password):
            return visit('akadmin', password, 'right', '11' * 20)

        change, lift, end = guide(worker, 'akadmin')
        nobody = [command.replace('akadmin', 'nobody-one') for command in (lift, end)]
        for command in nobody:
            expect('a name without an account', shell(command), 'no such account, nothing changed')
        sql("UPDATE authentik_stages_authenticator_totp_totpdevice SET throttling_failure_count = 12, "
            "throttling_failure_timestamp = now();")
        expect('the right code after many wrong ones', right(PASSWORD), 'refused code')
        expect('the guide lifts the wait', shell(lift), 'wait lifted, devices: 1')
        expect('the right code afterwards', right(PASSWORD), 'ended at xak-flow-redirect')
        changed = PASSWORD + '-changed'
        expect('the guide changes the password', shell(change.replace(' -it ', ' -i '), f'{changed}\n{changed}\n'),
               "Password changed successfully for user 'akadmin'")
        expect('the old password', visit('akadmin', PASSWORD), 'refused password')
        expect('the new one gets to the code', visit('akadmin', changed), 'refused code')
        sessions = 'SELECT count(*) > 0 FROM authentik_core_authenticatedsession;'
        expect('a new password ends no session', sql(sessions), 't')
        expect('the guide ends them', (shell(end).startswith('ended, sessions, codes, access, refresh: '), sql(sessions)), (True, 'f'))

        expect('a database that is not there', report.failed_sign_ins(f'{args.prefix}-none', subprocess.run),
               "the login's event list can't be read")
        docker('pause', database)
        expect('a database that does not answer', counted(), "the login's event list can't be read")
        docker('unpause', database)
        docker('stop', database)
        expect('a stopped database', counted(), "the login's event list can't be read")
        print(f'passed: {passed} checks')
    finally:
        remove_login(args.prefix)


if __name__ == '__main__':
    main()
