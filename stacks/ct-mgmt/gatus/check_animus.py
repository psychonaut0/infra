#!/usr/bin/env python3
"""The Animus alarms of config.yaml, in the real Gatus against stand-ins.

The stand-in plays Cloudflare, GitHub, Telegram and hub.lan. Behind "Cloudflare" runs the
real gate with its real rules, so "closed" means what the gate really answers. Gatus gets
config.yaml with only the intervals of the Animus entries shortened (the notices' daily
reminder to the five minutes Gatus allows at least); its settings file is made from .env.example. Its other entries reach nothing here and are not looked at.

Needs Docker, openssl and PyYAML, no root and no way to the internet; about twelve minutes.
Creates containers and a network named after --prefix and removes exactly those again.

    gatus/check_animus.py [--prefix name] [--subnet 10.233.201.0/28]
"""
import argparse
import http.client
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
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = Path(__file__).resolve().parent
PYTHON = 'python@sha256:9bbb8720ae0a24a6ca8dd678bfdf57818fe70caf54c52a53ec01d8db43405056'
DOMAIN = 'example.org'
HUB, AUTH, GITHUB, TELEGRAM = f'hub.{DOMAIN}', f'auth.{DOMAIN}', 'api.github.com', 'api.telegram.org'
TELEGRAM_TOKEN = 'telegram-check-token-000000'
REPORT_TOKEN = 'report-check-token-' + 'r' * 40
ISSUER = f'https://{AUTH}/application/o/alkion-lan/'
REFUSED = 'Not allowed at the gate'
HANDLED = {'goauthentik/authentik': 'GHSA-aaaa-aaaa-aaaa', 'caddyserver/caddy': 'GHSA-bbbb-bbbb-bbbb',
           'cloudflare/cloudflared': 'GHSA-cccc-cccc-cccc'}
NEW, NEWER, NEWEST = 'GHSA-newn-ewne-wnew', 'GHSA-newr-ewrn-ewrr', 'GHSA-wwst-wwst-wwst'
ADVISORIES = '/repos/{}/security-advisories'
# A page that would break a Telegram message, if it got into one.
PAGE = '<!DOCTYPE html><title>`admin` *_[</title>' + '<script>`x`</script>' * 600
BLOCKED = '<html><title>Attention Required! | Cloudflare</title>Sorry, you have been blocked</html>'
ENTRIES = {name: f'important/{name}' for name in (
    'Animus hub at home', 'Animus hub public', 'Animus login public', 'Animus closed: login admin page',
    'Animus closed: login admin API', 'Animus closed: default login flow', 'Animus closed: system info',
    'Animus closed: plain HTTP', 'Animus new notice: authentik', 'Animus notice list: authentik',
    'Animus new notice: Caddy', 'Animus notice list: Caddy', 'Animus new notice: cloudflared',
    'Animus notice list: cloudflared', 'Animus failed sign-ins', 'Animus report and setup check')}
SIGN_INS, SETUP = 'Animus failed sign-ins', 'Animus report and setup check'
BEAT = 20  # seconds, in place of 1h40m
# The notices' daily reminder, as config.yaml has it: see the comment there.
REMINDER = '23h'


# --- The stand-in, run inside its own container ---------------------------------------

def stand_in():
    """Every name this check needs, in one program. `rules` overrides the good answers."""
    lock = threading.Lock()
    rules, seen, messages = {}, [], []

    def good(host, method, path):
        if host == 'hub.lan' or (host == HUB and path == '/healthz'):
            return {'gate': True} if host == HUB else {'status': 200, 'body': '{"status":"ok"}'}
        if host in (HUB, AUTH):
            return {'gate': True}
        if host == GITHUB:
            repo = '/'.join(path.split('/')[2:4])
            return {'status': 200, 'body': json.dumps([{'ghsa_id': HANDLED.get(repo, 'GHSA-none')}])}
        return {'status': 404, 'body': 'unknown'}

    def service(host, path):
        """The server and the login behind the gate."""
        if path == '/healthz':
            return 200, '{"status":"ok"}'
        if path == '/application/o/alkion-lan/.well-known/openid-configuration':
            return 200, json.dumps({'issuer': ISSUER})
        return 200, 'the service answered'

    def markdown_ok(text):
        """Telegram refuses a message that is too long or has an open mark."""
        open_marks, code = set(), False
        for character in text:
            if character == '`':
                code = not code
            elif not code and character in '*_':
                open_marks ^= {character}
        return len(text) <= 4096 and not code and not open_marks

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def answer(self, status, body='', headers=()):
            data = body.encode()
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def do_GET(self):
            self.route()

        def do_POST(self):
            self.route()

        def route(self):
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            host = (self.headers.get('Host') or '').split(':')[0]
            path = self.path.split('?')[0]
            port = self.server.server_address[1]
            if port == 8000:
                with lock:
                    if path == '/control':
                        rules.clear()
                        rules.update(json.loads(body))
                    return self.answer(200, json.dumps({'seen': seen, 'messages': messages}))
            if port in (8095, 9000):
                seen.append({'service': port, 'path': path})
                return self.answer(*service(host, path))
            if host == TELEGRAM:
                message = json.loads(body)
                accepted = path == f'/bot{TELEGRAM_TOKEN}/sendMessage' and markdown_ok(message['text'])
                with lock:
                    messages.append({'text': message['text'], 'accepted': accepted, 'at': time.time()})
                return self.answer(200 if accepted else 400, '{}')
            scheme = 'https' if port == 443 else 'http'
            key = f'{scheme}://{host}{path}'
            with lock:
                seen.append({'key': key, 'at': time.time()})
                rule = rules.get(key)
                if rule and 'times' in rule:
                    if rule['times'] <= 0:
                        rule = None
                    else:
                        rule['times'] -= 1
            if rule is None:
                rule = {'status': 403, 'body': BLOCKED} if scheme == 'http' and host == HUB else \
                    good(host, self.command, path)
            if rule.get('drop'):
                self.close_connection = True
                return None
            if rule.get('hang'):
                time.sleep(rule['hang'])
                self.close_connection = True
                return None
            if rule.get('gate'):
                return self.through_the_gate(host, scheme)
            return self.answer(rule['status'], rule.get('body', ''), rule.get('headers', ()))

        def through_the_gate(self, host, scheme):
            """What Cloudflare and the tunnel program do: its two headers in front of the gate."""
            connection = http.client.HTTPConnection('gate', 8080, timeout=8)
            connection.request(self.command, self.path, headers={
                'Host': host, 'X-Forwarded-Proto': scheme, 'Cf-Connecting-IP': '192.0.2.77'})
            reply = connection.getresponse()
            self.answer(reply.status, reply.read().decode(),
                        [(n, v) for n, v in reply.getheaders() if n.lower() in ('x-animus-gate', 'location')])
            connection.close()

        def log_message(self, *args):
            pass

    for port in (80, 8000, 8095, 9000, 443):
        server = http.server.ThreadingHTTPServer(('0.0.0.0', port), Handler)
        if port == 443:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain('/check/server.pem', '/check/server.key')
            server.socket = context.wrap_socket(server.socket, server_side=True)
            server.serve_forever()
        threading.Thread(target=server.serve_forever, daemon=True).start()


# --- The check ------------------------------------------------------------------------

def run(*command, check=True):
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if check and result.returncode != 0:
        raise SystemExit(f'{" ".join(command[:3])} failed: {result.stderr.strip()[-800:]}')
    return result.stdout.strip()


def shortened(text):
    """config.yaml with only the Animus entries' intervals cut, each change counted."""
    start = text.index('  # --- Animus: the home server')
    end = text.index('  - name: Backup freshness')
    reports = text.index('external-endpoints:')
    block, tail = text[start:end], text[reports:]
    for old, new, count in (('interval: 1m\n', 'interval: 10s\n', 3), ('interval: 5m\n', 'interval: 10s\n', 5),
                            ('interval: 6h\n', 'interval: 10s\n', 6)):
        assert block.count(old) == count, f'{old!r}: {block.count(old)} places, not {count}'
        block = block.replace(old, new)
    reminder = f'minimum-reminder-interval: {REMINDER}\n'
    assert block.count(reminder) == 3, f'{reminder!r}: {block.count(reminder)} places, not 3'
    block = block.replace(reminder, 'minimum-reminder-interval: 5m\n')
    assert tail.count('interval: 1h40m\n') == 1
    tail = tail.replace('interval: 1h40m\n', f'interval: {BEAT}s\n')
    return text[:start] + block + text[end:reports] + tail


def settings_file(path, **changes):
    """gatus/.env as .env.example describes it, with made-up values."""
    values = {'TELEGRAM_TOKEN': TELEGRAM_TOKEN, 'TELEGRAM_CHAT_ID': '1234', 'PERSONAL_DOMAIN': 'example.net',
              'ANIMUS_PUBLIC_DOMAIN': DOMAIN, 'ANIMUS_REPORT_TOKEN': REPORT_TOKEN,
              'ANIMUS_HANDLED_AUTHENTIK': HANDLED['goauthentik/authentik'],
              'ANIMUS_HANDLED_CADDY': HANDLED['caddyserver/caddy'],
              'ANIMUS_HANDLED_CLOUDFLARED': HANDLED['cloudflare/cloudflared']}
    example = dict(re.findall(r'^([A-Z_]+)=(.*)$', (HERE / '.env.example').read_text(), re.M))
    assert set(example) == set(values), f'.env.example names {sorted(set(example) ^ set(values))} differently'
    code = re.sub(r'(?m)^\s*#.*$', '', (HERE / 'config.yaml').read_text())
    used = set(re.findall(r'\$\{([A-Za-z_]+)\}', code))
    assert used <= set(example), f'.env.example lacks {sorted(used - set(example))}'
    values.update(changes)
    path.write_text(''.join(f'{key}={value}\n' for key, value in values.items() if value is not None))


def certificates(folder):
    names = ','.join(f'DNS:{name}' for name in (HUB, AUTH, GITHUB, TELEGRAM))
    (folder / 'names').write_text(f'subjectAltName={names}\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n')
    run('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=check authority',
        '-keyout', str(folder / 'ca.key'), '-out', str(folder / 'ca.pem'),
        '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign')
    run('openssl', 'req', '-newkey', 'rsa:2048', '-nodes', '-subj', f'/CN={HUB}',
        '-keyout', str(folder / 'server.key'), '-out', str(folder / 'server.csr'))
    run('openssl', 'x509', '-req', '-in', str(folder / 'server.csr'), '-CA', str(folder / 'ca.pem'),
        '-CAkey', str(folder / 'ca.key'), '-CAcreateserial', '-days', '2', '-extfile', str(folder / 'names'),
        '-out', str(folder / 'server.pem'))
    for name in ('ca.pem', 'server.pem', 'server.key'):
        (folder / name).chmod(0o644)


class Check:
    def __init__(self, prefix, subnet, folder):
        self.prefix, self.subnet, self.folder = prefix, subnet, folder
        self.names = {role: f'{prefix}-{role}' for role in ('standin', 'gate', 'gatus')}
        self.passed, self.read = 0, 0

    def expect(self, name, condition, detail=''):
        if not condition:
            raise SystemExit(f'FAILED: {name} {detail}')
        self.passed += 1
        print(f'ok: {name}', flush=True)

    def address(self, role):
        return run('docker', 'inspect', '-f', '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}',
                   self.names[role])

    def start(self):
        certificates(self.folder)
        (self.folder / 'config.yaml').write_text(shortened((HERE / 'config.yaml').read_text()))
        shutil.copy(__file__, self.folder / 'stand_in.py')
        gate = HERE.parent.parent / 'ct-animus' / 'gate'
        image = re.search(r'image: (caddy:\S+)', (gate / 'docker-compose.yml').read_text())[1]
        run('docker', 'network', 'create', '--internal', '--subnet', self.subnet, self.prefix)
        aliases = [part for name in (HUB, AUTH, GITHUB, TELEGRAM, 'hub.lan', 'api', 'auth-inside')
                   for part in ('--network-alias', name)]
        run('docker', 'run', '-d', '--name', self.names['standin'], '--network', self.prefix, *aliases,
            '--user', f'{os.getuid()}:{os.getgid()}', '-v', f'{self.folder}:/check:ro', PYTHON,
            'python', '-I', '/check/stand_in.py', '--stand-in')
        run('docker', 'run', '-d', '--name', self.names['gate'], '--network', self.prefix, '--network-alias', 'gate',
            '-e', f'PUBLIC_DOMAIN={DOMAIN}', '-e', f'DOOR_SUBNET={self.subnet}',
            '-v', f'{gate / "Caddyfile"}:/etc/caddy/Caddyfile:ro', image)
        self.control({})

    def gatus(self, **changes):
        """(Re)starts the monitor with the settings file as `changes` make it."""
        run('docker', 'rm', '-f', self.names['gatus'], check=False)
        settings_file(self.folder / 'gatus.env', **changes)
        # A name server where nobody listens: only the stand-in's names resolve.
        run('docker', 'run', '-d', '--name', self.names['gatus'], '--network', self.prefix, '--dns', '127.0.0.1',
            '--env-file', str(self.folder / 'gatus.env'), '-e', 'SSL_CERT_FILE=/check/ca.pem',
            '-v', f'{self.folder}:/check:ro', '-v', f'{self.folder / "config.yaml"}:/config/config.yaml:ro',
            'twinproduction/gatus:v5.37.0')

    def control(self, rules):
        """Sets the stand-in's answers; returns what it has seen."""
        url = f'http://{self.address("standin")}:8000/control'
        for attempt in range(50):
            try:
                with urllib.request.urlopen(url, json.dumps(rules).encode(), timeout=5) as answer:
                    return json.load(answer)
            except OSError:
                time.sleep(0.2)
        raise SystemExit('the stand-in does not answer')

    def log(self):
        with urllib.request.urlopen(f'http://{self.address("standin")}:8000/', timeout=5) as answer:
            return json.load(answer)

    def news(self):
        """The Animus messages since the last look: (entry, 'triggered' or 'resolved', text)."""
        messages = self.log()['messages']
        fresh, self.read = messages[self.read:], len(messages)
        result = []
        for message in fresh:
            found = re.search(r'for \*(.+?)\* has been (triggered|resolved)', message['text'])
            if found and found[1].startswith('important/Animus'):
                assert message['accepted'], f'Telegram would refuse: {message["text"][:600]}'
                for secret in (REPORT_TOKEN, TELEGRAM_TOKEN):
                    assert secret not in message['text'], f'a secret in the message of {found[1]}'
                result.append((found[1].removeprefix('important/'), found[2], message['text']))
        return result

    def statuses(self):
        """What the status page shows. Gatus keeps an answer for 10 seconds."""
        url = f'http://{self.address("gatus")}:8080/api/v1/endpoints/statuses'
        with urllib.request.urlopen(url, timeout=10) as answer:
            return {f'{e.get("group")}/{e["name"]}': e['results'] for e in json.load(answer)}

    def report(self, sign_ins=None, setup=None, failed=0, check='success', ran=True, uptime=3600):
        """The real program of ct-animus sends to this monitor, with docker, systemctl and the
        time since the start stood in for. sign_ins and setup: the reason it is to give."""
        program = HERE.parent.parent / 'ct-animus' / 'ops' / 'send-animus-report'
        loader = importlib.machinery.SourceFileLoader('report', str(program))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader('report', loader))
        loader.exec_module(module)
        settings = self.folder / 'report.env'
        example = (program.parent / 'report.env.example').read_text()
        settings.write_text(example.replace('192.168.3.12', self.address('gatus'))
                            .replace('REPLACE_WITH_THE_TOKEN', REPORT_TOKEN))
        settings.chmod(0o600)

        def runner(command, **kwargs):
            if command[0] == 'docker':
                return subprocess.CompletedProcess(command, 0, f'{failed}\n', '')
            state = f'LoadState=loaded\nActiveState=inactive\nSubState=dead\nResult={check}\n' \
                    f'ExecMainStatus={0 if check == "success" else 1}\n' \
                    f'ExecMainExitTimestamp={f"@{int(time.time()) - 60}" if ran else ""}\n'
            return subprocess.CompletedProcess(command, 0, state, '')

        out = io.StringIO()
        status = module.main(['--settings', str(settings)], runner=runner, owner=os.getuid(), sleep=time.sleep,
                             out=out, uptime=lambda: uptime)
        said = [f'bad ({reason})' if reason else 'good' for reason in (sign_ins, setup)]
        assert (status, out.getvalue()) == (0, f'report sent: sign-ins {said[0]}, setup check {said[1]}\n'), \
            out.getvalue()

    def wait(self, seconds, report=True):
        """Passes time; good reports arrive every 8 seconds while `report`."""
        end = time.time() + seconds
        while time.time() < end:
            if report:
                self.report()
            time.sleep(min(8, max(0, end - time.time())))


def key(host, path, scheme='https'):
    return f'{scheme}://{host}{path}'


LIST = {repo: key(GITHUB, ADVISORIES.format(repo)) for repo in HANDLED}
HOME = key('hub.lan', '/healthz', 'http')
HEALTH, DISCOVERY = key(HUB, '/healthz'), key(AUTH, '/application/o/alkion-lan/.well-known/openid-configuration')
ADMIN, API = key(AUTH, '/if/admin/'), key(AUTH, '/api/v3/root/config/')
FLOW, INFO = key(AUTH, '/if/flow/default-authentication-flow/'), key(HUB, '/v1/system/info')
PLAIN = key(HUB, '/healthz', 'http')


def scenario(check):
    check.gatus()
    time.sleep(3)
    check.expect('the two entries of the report are not on the status page before the first report',
                 not {ENTRIES[SIGN_INS], ENTRIES[SETUP]} & set(check.statuses()))
    check.report()

    print('-- everything good')
    check.wait(35)
    statuses = check.statuses()
    for name, full in ENTRIES.items():
        results = statuses.get(full) or []
        check.expect(f'{name}: passes', bool(results) and results[-1]['success'],
                     json.dumps(results[-1:], ensure_ascii=False)[:600])
    check.expect('no message', check.news() == [])
    seen = check.log()['seen']
    check.expect('the closed places are answered by the gate, not by a service',
                 {entry['path'] for entry in seen if 'service' in entry}
                 == {'/healthz', '/application/o/alkion-lan/.well-known/openid-configuration'})

    print('-- one failure fewer than each limit')
    two = {'status': 502, 'body': 'bad gateway', 'times': 2}
    rules = {url: dict(two) for url in (HOME, HEALTH, DISCOVERY, ADMIN, API, FLOW, INFO, PLAIN)}
    check.control(rules)
    check.wait(45)
    # Three failed looks at a list is one fewer than four; the notice entries stay quiet.
    check.control({url: {'drop': True} for url in LIST.values()})
    check.wait(24)
    check.control({})
    check.wait(25)
    check.expect('no message', check.news() == [], )
    statuses = check.statuses()
    for name in ('Animus hub public', 'Animus closed: login admin page', 'Animus notice list: authentik'):
        check.expect(f'{name}: did fail meanwhile', any(not r['success'] for r in statuses[ENTRIES[name]]))

    print('-- plain HTTP with Cloudflare\'s rule gone: the gate refuses it')
    check.control({PLAIN: {'gate': True}})
    check.wait(45)
    check.expect('no message', check.news() == [])

    print('-- each alarm')
    check.control({
        HOME: {'status': 500},
        HEALTH: {'status': 302, 'headers': [['Location', f'https://{AUTH}/if/admin/']]},
        DISCOVERY: {'status': 200, 'body': json.dumps({'issuer': 'http://auth.lan/application/o/alkion-lan/'})},
        ADMIN: {'status': 200, 'body': PAGE},
        API: {'status': 302, 'headers': [['Location', f'https://{AUTH}/if/admin/']]},
        FLOW: {'status': 403, 'body': 'Forbidden by the login itself'},
        INFO: {'hang': 14},
        PLAIN: {'status': 301, 'headers': [['Location', f'https://{HUB}/healthz']]},
        LIST['goauthentik/authentik']: {'status': 200, 'body': json.dumps([{'ghsa_id': NEW}])},
        LIST['caddyserver/caddy']: {'status': 403, 'body': '{"message":"API rate limit exceeded"}'},
        LIST['cloudflare/cloudflared']: {'drop': True},
    })
    many = 'too many failed sign-ins'
    check.report(many, failed=10)
    time.sleep(12)  # one interval of the notice entries, fewer than three of the others
    first = check.news()
    check.expect('failed sign-ins are told at once, and the new notice',
                 sorted((name, state) for name, state, _ in first)
                 == [(SIGN_INS, 'triggered'), ('Animus new notice: authentik', 'triggered')],
                 str([entry[:2] for entry in first]))
    notice = next(text for name, _, text in first if 'notice' in name)
    check.expect('the message names the new notice', NEW in notice and HANDLED['goauthentik/authentik'] in notice)
    told = list(first)
    for turn in range(8):
        check.report(many, failed=10)
        time.sleep(8)
    told += check.news()
    wanted = sorted((name, 'triggered') for name in ENTRIES if name not in (
        'Animus new notice: Caddy', 'Animus new notice: cloudflared', 'Animus notice list: authentik', SETUP))
    check.expect('each of the twelve other alarms once, each naming its entry',
                 sorted((name, state) for name, state, _ in told) == wanted,
                 str(sorted(entry[:2] for entry in told)))
    admin = next(text for name, _, text in told if name == 'Animus closed: login admin page')
    check.expect('a page that got through is not in the message', '<script>' not in admin and len(admin) < 1000)
    print(f'   for example:\n{admin}\n')
    print(f'   and:\n{notice}\n')
    results = check.statuses()[ENTRIES[SIGN_INS]]
    check.expect('the reason of a bad report is on the status page',
                 any(many in e for e in results[-1].get('errors') or []))

    print('-- a failed setup check while the sign-ins alarm is open')
    check.report(many, 'the setup check failed', failed=10, check='exit-code')
    second = check.news()
    check.expect('it is told too, by its own entry',
                 [entry[:2] for entry in second] == [(SETUP, 'triggered')], str([entry[:2] for entry in second]))
    time.sleep(11)  # the status page's own cache
    results = check.statuses()[ENTRIES[SETUP]]
    check.expect('with its reason on the status page',
                 any('the setup check failed' in e for e in results[-1].get('errors') or []))

    print('-- everything good again')
    check.control({})
    check.wait(45)
    resolved = sorted(entry[:2] for entry in check.news())
    wanted = sorted((name, 'resolved') for name in ENTRIES
                    if 'new notice' not in name and name != 'Animus notice list: authentik')
    check.expect('each alarm but the notice says that it ended', resolved == wanted, str(resolved))

    print('-- just after a start the setup check has not run yet')
    check.report(ran=False, uptime=30)
    check.expect('no alarm in the first ten minutes', check.news() == [])
    time.sleep(11)
    check.expect('and a good half on the status page', check.statuses()[ENTRIES[SETUP]][-1]['success'])
    check.report(setup='the setup check has not run', ran=False, uptime=700)
    check.expect('after them it is one', [entry[:2] for entry in check.news()] == [(SETUP, 'triggered')])
    check.report()
    check.expect('which ends with a run of the check',
                 [entry[:2] for entry in check.news()] == [(SETUP, 'resolved')])

    print('-- the server answers, but not that it is well')
    check.control({HOME: {'status': 200, 'body': PAGE}, HEALTH: {'status': 200, 'body': '{"status":"degraded"}'}})
    check.wait(45)
    unwell = check.news()
    check.expect('both health entries tell it, though the status is 200',
                 sorted(entry[:2] for entry in unwell)
                 == [('Animus hub at home', 'triggered'), ('Animus hub public', 'triggered')],
                 str([entry[:2] for entry in unwell]))
    check.expect('in short messages', all(len(text) < 1000 for _, _, text in unwell))
    print(f'   for example:\n{unwell[0][2]}\n')
    check.control({})
    check.wait(35)
    check.expect('and end with the good answer',
                 sorted(entry[:2] for entry in check.news())
                 == [('Animus hub at home', 'resolved'), ('Animus hub public', 'resolved')])

    print('-- the missing report')
    sent = time.time()
    check.report()
    check.wait(BEAT - 6, report=False)
    check.expect(f'no message {BEAT - 6} s after the last report', check.news() == [])
    check.wait(BEAT * 2 + 6, report=False)
    missing = check.news()
    check.expect('the missing report is told once, by one entry',
                 [entry[:2] for entry in missing] == [(SETUP, 'triggered')],
                 str([entry[:2] for entry in missing]))
    at = next(m['at'] for m in reversed(check.log()['messages']) if SETUP in m['text']) - sent
    check.expect(f'it came {at:.0f} s after the last report: between one and two intervals', BEAT <= at <= 2 * BEAT + 3)
    check.report()
    check.expect('and ends with the next report',
                 [entry[:2] for entry in check.news()] == [(SETUP, 'resolved')])

    print('-- handling a notice: one line in the settings, then the monitor starts anew')
    newer = {LIST['goauthentik/authentik']: {'status': 200, 'body': json.dumps([{'ghsa_id': NEW}])}}
    check.control(newer)
    check.gatus(ANIMUS_HANDLED_AUTHENTIK=NEW)
    time.sleep(3)
    check.wait(30)
    check.expect('no message for the handled notice', check.news() == [])

    print('-- a newer notice while one is open: named by the daily reminder')
    def listed(notice):
        check.control({LIST['goauthentik/authentik']: {'status': 200, 'body': json.dumps([{'ghsa_id': notice}])}})
    listed(NEWER)
    check.wait(24)
    opened = check.news()
    check.expect('the next notice is told',
                 [entry[:2] for entry in opened] == [('Animus new notice: authentik', 'triggered')]
                 and NEWER in opened[0][2], str([entry[:2] for entry in opened]))
    listed(NEWEST)
    check.wait(250)
    check.expect('one still newer says nothing of its own', check.news() == [])
    check.wait(70)
    again = check.news()
    check.expect('the reminder comes and names the newest one',
                 [entry[:2] for entry in again] == [('Animus new notice: authentik', 'triggered')]
                 and NEWEST in again[0][2], str([entry[:2] for entry in again]))
    logs = run('docker', 'logs', check.names['gatus']) + \
        subprocess.run(['docker', 'logs', check.names['gatus']], capture_output=True, text=True).stderr
    check.expect('no token in the monitor\'s log', REPORT_TOKEN not in logs and TELEGRAM_TOKEN not in logs)

    print('-- settings that are missing')
    check.control({})
    check.gatus(ANIMUS_REPORT_TOKEN=None)
    time.sleep(4)
    state = run('docker', 'inspect', '-f', '{{.State.Running}}', check.names['gatus'])
    check.expect('without the report\'s token Gatus does not start at all', state == 'false', state)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--stand-in', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--prefix', default='animus-monitor-check')
    parser.add_argument('--subnet', default='10.233.201.0/28')
    args = parser.parse_args()
    if args.stand_in:
        return stand_in()
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        folder.chmod(0o755)
        check = Check(args.prefix, args.subnet, folder)
        try:
            check.start()
            scenario(check)
            print(f'passed: {check.passed} checks')
        finally:
            run('docker', 'rm', '-f', '-v', *check.names.values(), check=False)
            run('docker', 'network', 'rm', args.prefix, check=False)


if __name__ == '__main__':
    sys.exit(main())
