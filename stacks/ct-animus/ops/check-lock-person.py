#!/usr/bin/env python3
"""ops/lock-person against a real Authentik, with a stand-in for the server's command.

Two made-up people sign in. One is locked out: with a wrong name, twice, with the login
stopped, with the server stopped, by name and by ID. The other must notice nothing. Needs
Docker, no root and no way to the internet; a few minutes. Creates containers and a network
named after --prefix and removes exactly those again.

    python3 ops/check-lock-person.py [--prefix name] [--subnet 10.233.201.0/28]
"""
import argparse
import contextlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, file):
    loader = importlib.machinery.SourceFileLoader(name, str(HERE / file))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


login, lock = load('login', 'check-report-events.py'), load('lock_person', 'lock-person')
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
    sys.exit("REFUSED: unknown account")
print(json.dumps({"api_tokens": 1, "app_connections": 0, "page_sessions": 1, "phone_sign_ins": 2}))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--prefix', default='animus-lock-check')
    parser.add_argument('--subnet', default='10.233.201.0/28')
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

        def run(who):
            """Exit code, first word in capitals of the last line, and what the server was asked."""
            (folder / 'asked').unlink(missing_ok=True)
            said = io.StringIO()
            with mock.patch.multiple(lock, DATABASE=database, LOGIN=worker, SERVER=[str(command), *lock.SERVER[1:]]), \
                    mock.patch.object(lock.os, 'geteuid', return_value=0), contextlib.redirect_stdout(said):
                code = lock.main([who])
            shown.append(said.getvalue())
            asked = [json.loads(line) for line in (folder / 'asked').read_text().splitlines()] if (folder / 'asked').exists() else []
            return code, said.getvalue().splitlines(), asked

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
            expect('a wrong ID fails in both halves', (code, said[-1].split('.')[0], said[1], len(called)),
                   (1, 'NOT FINISHED', '  FAILED: the login knows nobody with this ID.', 1))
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
            everything = '\n'.join(shown)
            for secret in ('anna', 'ben', PASSWORD, 'TOKENSECRET', *identity.values()):
                expect('no name, ID, password or token was shown', secret in everything, False)
            print(f'passed: {passed} checks')
        finally:
            login.remove_login(options.prefix)


if __name__ == '__main__':
    main()
