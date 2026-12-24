#!/usr/bin/env python3
"""ops/lock-person against a real Authentik, with a stand-in for the server's command.

Two made-up people sign in. One is locked out: with a wrong name, twice, with the login
stopped, with the server stopped, by name and by ID. The other must notice nothing.

Then the way back, with the guide's own commands (README.md, "Let somebody in again"): a
second login with blueprints/alkion-lan.yaml, behind the real gate. The two sign in from
outside with password and code, as far as the code for the app. Anna is locked out, gets a new
password and a new code app and is switched on; after each step it is tried who gets in.

Needs Docker, no root and no way to the internet; about ten minutes. Creates containers and
networks named after --prefix and removes exactly those again.

    python3 ops/check-lock-person.py [--prefix name] [--subnet 10.233.201.0/28]
        [--range 10.233.204.0/22] [--image name] [--only back]
"""
import argparse
import base64
import contextlib
import hashlib
import hmac
import http.cookiejar
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import re
import secrets
import signal
import struct
import subprocess
import sys
import tempfile
import time
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, file, folder=HERE):
    loader = importlib.machinery.SourceFileLoader(name, str(folder / file))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


login, lock = load('login', 'check-report-events.py'), load('lock_person', 'lock-person')
behind = load('behind', 'check-login.py', HERE.parent / 'gate')
gate = behind.gate
docker, PASSWORD = login.docker, login.PASSWORD
IN, REFUSED = 'ended at xak-flow-redirect', 'refused password'

# Two people, and for each the tokens that an app at the login would hold.
PEOPLE = f'''
from django.utils.timezone import now
from authentik.core.models import User
from authentik.flows.models import Flow
from authentik.providers.oauth2.models import AccessToken, OAuth2Provider, RefreshToken
flow = Flow.objects.get(slug="default-provider-authorization-implicit-consent")
provider, _ = OAuth2Provider.objects.get_or_create(name="check", defaults=dict(client_id="check", authorization_flow=flow, invalidation_flow=flow))
for name in ("anna", "ben"):
    who, _ = User.objects.get_or_create(username=name, defaults=dict(name=name))
    who.is_active = True
    who.set_password("{PASSWORD}")
    who.save()
    for kind in (AccessToken, RefreshToken):
        kind.objects.create(provider=provider, user=who, auth_time=now(), token="TOKENSECRET-" + name, _id_token="{{}}")
print("PEOPLE DONE")
'''

# The setup of the stack, applied as its blueprint instance does it, and the two people in its
# group. Anna also has what switching off leaves: recovery codes and tokens of the login.
SETUP = f'''
from pathlib import Path
from authentik.blueprints.v1.importer import Importer
from authentik.core.models import Group, Token, User
from authentik.stages.authenticator_static.models import StaticDevice, StaticToken
from authentik.stages.authenticator_totp.models import TOTPDevice
importer = Importer.from_string(Path("/tmp/alkion-lan.yaml").read_text(), {{"animus_issuance_profile": "owner-commissioning"}})
if importer.validate()[0] and importer.apply():
    for name in ("anna", "ben"):
        who = User.objects.create(username=name, name=name)
        who.set_password("{PASSWORD}")
        who.save()
        Group.objects.get(name="animus-lan-normal").users.add(who)
        print("KEY", name, TOTPDevice.objects.create(user=who, name="old", confirmed=True).key)
        StaticToken.objects.create(device=StaticDevice.objects.create(user=who, name="old", confirmed=True), token="RECOVERYSECRET" + name)
        for intent in ("api", "app_password"):
            Token.objects.create(user=who, identifier=intent + name, intent=intent, expiring=False)
    print("SETUP DONE")
'''


def commands_of_the_way_back():
    """The guide's four commands for letting somebody in again, in its order."""
    text = (HERE / 'README.md').read_text().split('\n#### Let somebody in again\n')[1].split('\n#### ')[0]
    found = [block.strip() for block in re.findall(r'(?s)```sh\n(.*?)```', text)]
    if [len(block.splitlines()) for block in found] != [1] * 4 or found[0] != '/opt/stacks/ct-animus/ops/lock-person PERSON':
        raise SystemExit("the guide doesn't have its four commands for letting somebody in again")
    return found


def code_of(key, turn=0):
    """The code that an app with this key shows now, or some turns from now."""
    digest = hmac.new(key, struct.pack('>Q', int(time.time() // 30) + turn), hashlib.sha1).digest()
    return str((struct.unpack('>I', digest[digest[-1] & 15:][:4])[0] & 0x7fffffff) % 1000000).zfill(6)


class Browser:
    """One browser outside, with an address of its own: what it asks goes through the gate."""
    seen = 0

    def __init__(self, stage):
        Browser.seen += 1
        self.stage, self.address, self.jar = stage, f'198.51.100.{Browser.seen}', http.cookiejar.CookieJar()

    def ask(self, method, address, form=None):
        body = b'' if form is None else json.dumps(form).encode()
        asked = Request(behind.NEW + address, data=body or None, method=method)
        self.jar.add_cookie_header(asked)
        headers = [('Connection', 'close'), ('Accept', 'application/json'), ('Origin', behind.NEW)]
        headers += [('Cookie', asked.get_header('Cookie'))] if asked.has_header('Cookie') else []
        headers += [('X-authentik-CSRF', cookie.value) for cookie in self.jar if cookie.name == 'authentik_csrf']
        headers += [('Content-Type', 'application/json')] if body else []
        raw = gate.request(behind.HOST, method, address, headers, body, base=gate.cloudflare(self.address))
        status, got, body = gate.answer(self.stage.ask([raw], limit=30)[0])
        if 'transfer-encoding' in got:
            body = self.joined(body)
        answer = mock.Mock()
        answer.info.return_value = mock.Mock(get_all=lambda name, default=None: got.get(name.lower(), default))
        self.jar.extract_cookies(answer, asked)
        return status, got, body

    @staticmethod
    def joined(body):
        whole = b''
        while body:
            size, _, body = body.partition(b'\r\n')
            size = int(size, 16)
            if not size:
                break
            whole, body = whole + body[:size], body[size + 2:]
        return whole

    def sign_in(self, name, password, code):
        """The app's way: its address at the login, the page, name and password, the code of
        the code app, and back with a code for the app. Says how far it got."""
        def moved(got):
            to = urlsplit(got['location'][0])
            return to.path + (f'?{to.query}' if to.query else '')
        proof = base64.urlsafe_b64encode(hashlib.sha256(secrets.token_bytes(32)).digest()).rstrip(b'=').decode()
        start = '/application/o/authorize/?' + urlencode({
            'client_id': 'alkion-lan', 'redirect_uri': 'http://127.0.0.1:43819/callback', 'response_type': 'code', 'scope': 'openid profile offline_access',
            'state': 'x', 'nonce': 'x' * 16, 'code_challenge': proof, 'code_challenge_method': 'S256', 'prompt': 'login'})
        status, got, _ = self.ask('GET', start)
        for _ in range(4):
            if status != 302 or urlsplit(moved(got)).path == '/if/flow/animus-lan-normal/':
                break
            status, got, _ = self.ask('GET', moved(got))
        if status != 302:
            return f'no way to the sign-in page: {status}'
        page = moved(got)
        if self.ask('GET', page)[0] != 200:
            return 'the sign-in page does not open'
        steps = '/api/v3/flows/executor/animus-lan-normal/?' + urlencode({'query': urlsplit(page).query})

        def step(form=None):
            status, got, body = self.ask('GET' if form is None else 'POST', steps, form)
            for _ in range(4):
                if status != 302:
                    break
                status, got, body = self.ask('GET', moved(got))
            return json.loads(body) if status == 200 else {'component': f'answer {status}'}
        shown = step()
        for wanted, form in (('ak-stage-identification', {'uid_field': name, 'password': password}), ('ak-stage-authenticator-validate', {'code': code})):
            if shown['component'] != wanted:
                return f'unexpected: {shown["component"]}'
            shown = step({'component': wanted, **form})
            if shown['component'] in (wanted, 'ak-stage-access-denied'):
                return 'refused password' if 'password' in form else 'refused code'
        if shown['component'] != 'xak-flow-redirect':
            return f'unexpected: {shown["component"]}'
        to = urlsplit(shown['to'])
        status, got, _ = self.ask('GET', f'{to.path}?{to.query}')
        back = got.get('location', [''])[0]
        return 'in' if status == 302 and back.startswith('http://127.0.0.1:43819/callback?') and 'code' in parse_qs(urlsplit(back).query) else f'no code for the app: {status}'


def way_back(options, folder, run, expect):
    """Locked out, a new password, a new code app, switched on: with the guide's commands."""
    locking, change, renew, switch_on = commands_of_the_way_back()
    (folder / 'gate').mkdir()
    stage = behind.Login(f'{options.prefix}-back', options.range, folder / 'gate')
    stage.image = options.image
    machine = stage.stand_ins['auth']
    try:
        stage.up()
        print('waiting for the second login to set itself up', flush=True)
        docker('cp', str(HERE.parent / 'blueprints/alkion-lan.yaml'), f'{machine}:/tmp/alkion-lan.yaml')
        for _ in range(100):  # What the setup refers to arrives with the first blueprints.
            made = subprocess.run(['docker', 'exec', machine, 'ak', 'shell', '-c', SETUP], capture_output=True, text=True, timeout=300)
            if 'SETUP DONE' in made.stdout and subprocess.run(['docker', 'exec', machine, 'ak', 'healthcheck'], capture_output=True).returncode == 0:
                break
            time.sleep(4)
        expect("the stack's setup behind the real gate", 'SETUP DONE' in made.stdout, True)
        old = {name: bytes.fromhex(key) for name, key in re.findall('^KEY (anna|ben) ([0-9a-f]{40})$', made.stdout, re.MULTILINE)}

        def sql(statement):
            return docker('exec', '-i', stage.postgres, 'psql', '-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1', '-U', 'authentik', '-d', 'authentik', '-f', '-', text=statement)

        def has(name):
            """On or off, and how many code apps, recovery sets and tokens of the login."""
            tables = 'authentik_stages_authenticator_totp_totpdevice', 'authentik_stages_authenticator_static_staticdevice', 'authentik_core_token'
            return sql('SELECT is_active, ' + ', '.join(f'(SELECT count(*) FROM {table} WHERE user_id = u.id)' for table in tables)
                       + f" FROM authentik_core_user u WHERE username = '{name}';")

        def guide(command, name, text=None):
            command = command.replace('ct-animus-auth-worker-1', machine).replace('PERSON', name).replace(' -it ', ' -i ')
            result = subprocess.run(['bash', '-c', command], capture_output=True, text=True, input=text, timeout=180)
            # The login's shell says some lines of its own first.
            return [line for line in result.stdout.splitlines() if line and not re.match(r'### |[0-9]+ objects imported', line)]

        def enter(name, password, key, turn=0):
            return Browser(stage).sign_in(name, password, code_of(key, turn))

        def fresh():
            """A code is taken once: wait for the next one."""
            time.sleep(31 - time.time() % 30)

        nobody, new_password = 'nobody with this name is switched off, nothing changed', secrets.token_urlsafe(16)
        off = 'nothing changed: nobody with this name is switched off, or they have no code app'
        identity = sql("SELECT uuid FROM authentik_core_user WHERE username = 'anna';")
        (folder / 'people').write_text(json.dumps([identity]))
        for name in old:
            expect(f'{name} signs in from outside, with password and code', (enter(name, PASSWORD, old[name]), has(name)), ('in', 't|1|1|2'))
        expect('the commands do nothing to somebody who is on', (guide(renew, 'ben'), guide(switch_on, 'ben'), has('ben')), ([nobody], [off], 't|1|1|2'))
        expect('and nothing for a wrong name', (guide(renew, 'nobody'), guide(switch_on, 'nobody')), ([nobody], [off]))

        fresh()
        code, said, _ = run(locking.rsplit(' ', 1)[1].replace('PERSON', 'anna'), stage.postgres, machine)
        expect('step 1, anna is locked out', (code, said[-1]), (0, 'LOCKED OUT, in the login and at the server.'))
        expect('she still has code app, recovery codes and tokens', has('anna'), 'f|1|1|2')
        expect('she gets no further than the password', enter('anna', PASSWORD, old['anna']), 'refused password')

        said = guide(change, 'anna', f'{new_password}\n{new_password}\n')
        expect('step 2, a new password', any('Password changed successfully' in line for line in said), True)
        expect('still locked out, with either password', (has('anna'), enter('anna', PASSWORD, old['anna']), enter('anna', new_password, old['anna'])),
               ('f|1|1|2', 'refused password', 'refused password'))

        given = []
        for turn in ('step 3, a new code app in the place of all that', 'run again, another one in its place'):
            said = guide(renew, 'anna')
            expect(turn, (len(said), said[0], has('anna')), (2, f'removed, code devices and tokens: {1 if given else 4}', 'f|1|0|0'))
            address = urlsplit(said[1])
            fields = parse_qs(address.query)
            expect('its setup address', (address.scheme, address.netloc, address.path, fields['digits'], fields['period'], fields['algorithm'], fields['issuer'], len(fields['secret'][0])),
                   ('otpauth', 'totp', '/Animus%3Aanna', ['6'], ['30'], ['SHA1'], ['Animus'], 32))
            given.append(base64.b32decode(fields['secret'][0]))
        expect('two different ones', len({*given, old['anna']}), 3)
        expect('still locked out, with all that is new', (enter('anna', new_password, given[1]), has('anna')), ('refused password', 'f|1|0|0'))

        expect('step 4, switched on', (guide(switch_on, 'anna'), has('anna')), (['switched on'], 't|1|0|0'))
        fresh()
        expect('the new password and a code of the new app', enter('anna', new_password, given[1]), 'in')
        fresh()
        expect('the old password', enter('anna', PASSWORD, given[1]), 'refused password')
        expect('the new password and a code of the old app', enter('anna', new_password, old['anna']), 'refused code')
        time.sleep(5)  # Each wrong code makes the login wait before it looks at the next one.
        expect('and of the app made void', enter('anna', new_password, given[0]), 'refused code')
        time.sleep(10)
        fresh()
        expect('the new app still works', enter('anna', new_password, given[1]), 'in')
        expect('ben keeps everything, and signs in', (has('ben'), enter('ben', PASSWORD, old['ben'])), ('t|1|1|2', 'in'))

        docker('exec', machine, 'ak', 'shell', '-c', "from authentik.stages.authenticator_totp.models import TOTPDevice; who = User.objects.get(username='ben'); "
               "TOTPDevice.objects.filter(user=who).delete(); who.is_active = False; who.save()")
        expect('nobody without a code app is switched on', (guide(switch_on, 'ben'), has('ben')), ([off], 'f|0|1|2'))

        log = subprocess.run(['docker', 'logs', machine], capture_output=True, text=True)
        events = sql('SELECT row_to_json(e) FROM authentik_events_event e;')
        expect('the events tell of the new code app', 'totpdevice' in events, True)
        for key in given:
            for spelled in (key.hex(), base64.b32encode(key).decode()):
                expect('no key in the log or the events', spelled in log.stdout + log.stderr + events, False)
        expect('nor the new password', new_password in log.stdout + log.stderr + events, False)
        return identity
    finally:
        stage.down()


# In the place of the guarded launcher with `hub-api db revoke-access --account ID`: what
# it is asked goes into a file; it knows two people, and `mode` says whether it works.
SERVER = '''#!/usr/bin/env python3
import json, pathlib, sys
here = pathlib.Path(__file__).parent
with (here / "asked").open("a") as asked:
    asked.write(json.dumps(sys.argv[1:]) + "\\n")
if (here / "mode").read_text() != "works":
    sys.exit("REFUSED: without a reason that can be shown; look at docker ps and check-config.py")
if sys.argv[-2] != "--account" or sys.argv[-1] not in json.loads((here / "people").read_text()):
    sys.exit("REFUSED: no such account")
print(json.dumps({"api_tokens": 1, "app_connections": 0, "page_sessions": 1, "phone_sign_ins": 2}))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--prefix', default='animus-lock-check')
    parser.add_argument('--subnet', default='10.233.201.0/28')
    parser.add_argument('--range', default='10.233.204.0/22', help='a free private range for the login behind the gate')
    parser.add_argument('--image', default=behind.LOGIN, help='the login behind the gate')
    parser.add_argument('--only', choices=['back'], help='only the way back')
    options = parser.parse_args()
    database, server, worker = login.names(options.prefix)
    passed, shown = 0, []

    def expect(name, got, wanted):
        nonlocal passed
        if got != wanted:
            raise SystemExit(f'FAILED: {name}: got {got!r}, wanted {wanted!r}')
        passed += 1
        print(f'ok: {name}', flush=True)

    def sql(statement):
        return docker('exec', '-i', database, 'psql', '-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1', '-U', 'authentik', '-d', 'authentik', '-f', '-', text=statement)

    def visit(name):
        return docker('exec', '-i', server, 'python', '-', name, PASSWORD, 'none', '', text=login.VISITOR)

    def state(name):
        """Whether the person is on, and how many sessions and tokens they have."""
        mine = f"(SELECT id FROM authentik_core_user WHERE username = '{name}')"
        return tuple(sql(f"SELECT (SELECT is_active FROM authentik_core_user WHERE username = '{name}'), "
                         f"(SELECT count(*) FROM authentik_core_authenticatedsession WHERE user_id = {mine}), "
                         f"(SELECT count(*) FROM authentik_providers_oauth2_accesstoken WHERE user_id = {mine}), "
                         f"(SELECT count(*) FROM authentik_providers_oauth2_refreshtoken WHERE user_id = {mine});").split('|'))

    def people():
        made = docker('exec', worker, 'ak', 'shell', '-c', PEOPLE)
        expect('two people with tokens', 'PEOPLE DONE' in made, True)
        for name in ('anna', 'ben'):
            expect(f'{name} signs in', visit(name), IN)

    def wait_for_login():
        for _ in range(100):
            if all(subprocess.run(['docker', 'exec', name, 'ak', 'healthcheck'], capture_output=True).returncode == 0 for name in (server, worker)):
                return
            time.sleep(3)
        raise SystemExit('the login did not come back')

    with tempfile.TemporaryDirectory(prefix='animus-lock-') as folder:
        folder = Path(folder)
        command = folder / 'compose.py'
        command.write_text(SERVER)
        command.chmod(0o755)
        (folder / 'mode').write_text('works')

        def run(who, database=database, worker=worker):
            """Exit code, first word in capitals of the last line, and what the server was asked."""
            (folder / 'asked').unlink(missing_ok=True)
            said = io.StringIO()
            with mock.patch.multiple(lock, DATABASE=database, LOGIN=worker, SERVER=[str(command), *lock.SERVER[1:]]), \
                    mock.patch.object(lock.os, 'geteuid', return_value=0), contextlib.redirect_stdout(said):
                # It ignores Ctrl-C from its two halves on; this check must not.
                kept = {number: signal.getsignal(number) for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)}
                try:
                    code = lock.main([who])
                finally:
                    for number, handler in kept.items():
                        signal.signal(number, handler)
            shown.append(said.getvalue())
            asked = [json.loads(line) for line in (folder / 'asked').read_text().splitlines()] if (folder / 'asked').exists() else []
            return code, said.getvalue().splitlines(), asked

        def locking_out():
            try:
                login.start_login(options.prefix, options.subnet)
                people()
                identity = {name: sql(f"SELECT uuid FROM authentik_core_user WHERE username = '{name}';") for name in ('anna', 'ben')}
                (folder / 'people').write_text(json.dumps(list(identity.values())))
                asked = [[*lock.SERVER[1:], '--account', identity['anna']]]
                ben = state('ben')
                expect('both are on and have a session and two tokens', (state('anna'), ben), (('t', '1', '1', '1'),) * 2)

                for wrong in ('nobody', 'Anna', "x' OR '1'='1", "anna'; UPDATE authentik_core_user SET is_active = false; --", ':who'):
                    code, said, called = run(wrong)
                    expect(f'a wrong name ({wrong}) does nothing', (code, said[0], called), (1, 'NOBODY HAS THIS NAME. Nothing was done. Capital letters count.', []))
                code, said, called = run('00000000-0000-4000-8000-000000000000')
                expect('a wrong ID fails in both halves', (code, said[-1].split(',')[0], said[1], len(called)),
                       (1, 'NOT FINISHED. The login knows nobody with this ID', '  FAILED: the login knows nobody with this ID.', 1))
                account = '00000000-0000-4000-8000-000000000001'
                (folder / 'people').write_text(json.dumps([*identity.values(), account]))
                code, said, called = run(account)
                expect('an ID that only the server knows', (code, said[-1].split(',')[0], called[0][-1]),
                       (1, 'NOT FINISHED. The server ended the access of this ID', account))
                expect('nobody was switched off', (state('anna'), state('ben')), (ben, ben))

                for turn in ('the first time', 'a second time'):
                    code, said, called = run('anna')
                    expect(f'anna is locked out, {turn}', (code, said[-1], called), (0, 'LOCKED OUT, in the login and at the server.', asked))
                    expect('the counts are shown', said[3], '  done: api_tokens 1, app_connections 0, page_sessions 1, phone_sign_ins 2')
                    expect('she is off, without sessions and tokens', state('anna'), ('f', '0', '0', '0'))
                    expect('a new sign-in is refused', visit('anna'), REFUSED)
                    expect('ben keeps everything', state('ben'), ben)
                expect('ben signs in', visit('ben'), IN)

                people()
                (folder / 'mode').write_text('stopped')
                code, said, called = run('anna')
                expect('with the server stopped it is not finished', (code, said[-1].split(',')[0], called), (1, 'NOT FINISHED. No new sign-in', asked))
                expect('but the login has switched her off', (state('anna'), visit('anna')), (('f', '0', '0', '0'), REFUSED))
                (folder / 'mode').write_text('works')
                expect('run again, it is', run('anna')[0], 0)

                people()
                docker('stop', server, worker)
                code, said, called = run('anna')
                expect('with the login stopped the server\'s half still runs', (code, called, said[3][:22]), (1, asked, '  done: api_tokens 1, '))
                expect('and it says that it is not finished', said[-1].split('.')[0], 'NOT FINISHED')
                expect('she is still on', state('anna')[0], 't')
                docker('stop', database)
                code, said, called = run('anna')
                expect('without the database a name is not enough', (code, said[0].split('.')[0], called), (1, 'NOT LOCKED OUT', []))
                code, said, called = run(identity['anna'])
                expect('but the ID is', (code, said[-1].split('.')[0], called), (1, 'NOT FINISHED', asked))
                docker('start', database, server, worker)
                wait_for_login()
                code, said, called = run(identity['anna'])
                expect('once the login is back it finishes, also by ID', (code, called, state('anna')[0], visit('anna')), (0, asked, 'f', REFUSED))
                expect('ben signs in', visit('ben'), IN)
            finally:
                login.remove_login(options.prefix)
            return identity.values()

        ids = [] if options.only else locking_out()
        ids = [*ids, way_back(options, folder, run, expect)]
        everything = '\n'.join(shown)
        for secret in ('anna', 'ben', PASSWORD, 'SECRET', *ids):
            expect('no name, ID, password or token was shown', secret in everything, False)
        print(f'passed: {passed} checks')


if __name__ == '__main__':
    main()
