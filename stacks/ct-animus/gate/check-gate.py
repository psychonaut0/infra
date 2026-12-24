#!/usr/bin/env python3
"""The real gate with its real rules, in front of two stand-ins that write down
exactly what reaches them. Needs Docker, no root, and no way to the internet.

Creates containers and networks named after --prefix inside --range and removes
exactly those again.
"""
import argparse
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import zlib

HERE = Path(__file__).resolve().parent
PYTHON = 'python@sha256:9bbb8720ae0a24a6ca8dd678bfdf57818fe70caf54c52a53ec01d8db43405056'
HUB, AUTH = 'hub.example.org', 'auth.example.org'
VISITOR = '192.0.2.77'
SECRET = 'TOPSECRET'
METHODS = ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'TRACE', 'CONNECT', 'PROPFIND', 'get')
ASSET = '/account/assets/0123456789abcdef0123456789abcdef/'
UUID = '01890a5d-ac96-774b-bcce-b302099a8057'
# The app's own sign-in at the server: one form for a token, one to end it.
SIGN_IN = ('/alkion-sync/sign-in/token', '/alkion-sync/sign-in/revoke')

# --- The one table of open addresses: name, methods, address, what may be kept.
PAGE, DATA, FILE = 'no-store, no-transform', 'no-store', 'public, max-age=600'
READ, LOOK, ANY_PAGE = ('GET', 'HEAD'), ('GET',), ('GET', 'HEAD', 'OPTIONS')
OPEN = [
    (HUB, READ, '/healthz', DATA),
    (HUB, READ, '/openapi.json', DATA),
    (HUB, READ, '/.well-known/alkion-sync', DATA),
    (HUB, LOOK, '/alkion-sync/v1/session', DATA),
    (HUB, LOOK, '/alkion-sync/v1/feed', DATA),
    (HUB, LOOK, '/alkion-sync/v1/listing', DATA),
    (HUB, ('POST',), '/alkion-sync/v1/fetch', DATA),
    (HUB, ('POST',), '/alkion-sync/v1/push', DATA),
    *[(HUB, ('POST',), address, DATA) for address in SIGN_IN],
    (HUB, ANY_PAGE, '/v1/me', DATA),
    (HUB, ANY_PAGE, '/v1/me/changes', DATA),
    *[(HUB, ANY_PAGE, f'/v1/me/{c}', DATA)
      for c in ('exercises', 'splits', 'workouts', 'bodyweight', 'goals', 'settings')],
    (HUB, ANY_PAGE, f'/v1/me/workouts/{UUID}', DATA),
    (HUB, ANY_PAGE, '/v1/me/exercises/~Odd_but.fine-1', DATA),
    (HUB, ANY_PAGE, '/.well-known/oauth-authorization-server', DATA),
    (HUB, ANY_PAGE, '/.well-known/oauth-protected-resource', DATA),
    (HUB, ('POST', 'OPTIONS'), '/oauth/token', DATA),
    (HUB, ('POST', 'OPTIONS'), '/oauth/revoke', DATA),
    (HUB, ('GET', 'HEAD', 'POST'), '/oauth/authorize', PAGE),
    (HUB, READ, '/account', PAGE),
    (HUB, READ, '/account/developers', PAGE),
    (HUB, LOOK, '/account/sign-in', PAGE),
    (HUB, LOOK, '/account/callback', PAGE),
    (HUB, ('POST',), '/account/sign-out', PAGE),
    (HUB, ('GET', 'HEAD', 'POST'), '/account/remove-all', PAGE),
    (HUB, ('POST',), '/account/tokens', PAGE),
    (HUB, READ, '/account/tokens/new', PAGE),
    (HUB, READ, f'/account/tokens/{UUID}', PAGE),
    (HUB, ('POST',), f'/account/tokens/{UUID}/remove', PAGE),
    (HUB, ('POST',), f'/account/phones/{UUID}/remove', PAGE),
    (HUB, ('POST',), '/account/apps', PAGE),
    # An ID may be spelled "new" here, so this address also takes the POST of the next line.
    (HUB, ('GET', 'HEAD', 'POST'), '/account/apps/new', PAGE),
    (HUB, ('GET', 'HEAD', 'POST'), f'/account/apps/{UUID}', PAGE),
    (HUB, READ, f'/account/apps/{UUID}/change', PAGE),
    (HUB, ('POST',), f'/account/apps/{UUID}/remove', PAGE),
    (HUB, READ, ASSET + 'pages.css', FILE),
    (HUB, READ, ASSET + 'pages.js', FILE),
    (HUB, READ, ASSET + 'SpaceGrotesk-Variable.ttf', FILE),
    (HUB, READ, ASSET + 'SpaceMono-Regular.ttf', FILE),
    (AUTH, LOOK, '/application/o/authorize/', PAGE),
    (AUTH, ('POST',), '/application/o/token/', PAGE),
    (AUTH, LOOK, '/application/o/alkion-lan/.well-known/openid-configuration', PAGE),
    (AUTH, LOOK, '/if/flow/animus-lan-normal/', PAGE),
    (AUTH, ('GET', 'POST'), '/api/v3/flows/executor/animus-lan-normal/', PAGE),
    (AUTH, LOOK, '/flows/-/cancel/', PAGE),
    (AUTH, LOOK, '/static/dist/flow/FlowInterface-2026.8.7.js', FILE),
    (AUTH, LOOK, '/static/dist/styles/authentik.css', FILE),
    (AUTH, LOOK, '/static/dist/assets/icons/icon.png', FILE),
    (AUTH, LOOK, '/static/dist/node_modules/@patternfly/fonts/Red-Hat.woff2', FILE),
    (AUTH, LOOK, '/static/dist/flow/FlowInterface-2026.8.7.js.map', PAGE),
    (AUTH, LOOK, '/static/dist/data', PAGE),
]

# --- Closed, asked with GET and with POST, each exactly as written.
CLOSED_HUB = '''
/v1/system/info /v1/system/info/ /v1/data-spaces /v1/data-spaces/ /v1/data-spaces/1/workouts /v1 /v1/ /docs /docs/
/metrics /admin /account/ /account/callback/ /account/nothing /account/tokens/ /account/tokens/a/b/c
/account/apps/ /account/apps/a/b /account/assets/ /account/assets/x/pages.css
/account/assets/0123456789abcdef0123456789abcdef/pages.html /account/assets/0123456789abcdef0123456789abcdef/../../x.css
/v1/me/ /v1/me/unknown /v1/me/workouts/ /v1/me/workouts/a/b /v1/me/workouts/.. /v1/me/workouts/. /v1/me/workouts/..?a=1
/v1/me/changes/ /v1/me/workouts/%61 /v1/me/workouts/a%2Fb /v1/mE /v1/me; /v1/me;a=1 /v1/me/../system/info
/v1/me/..%2f..%2fv1%2fsystem%2finfo /v1/me/%2e%2e/system/info /v1/me%2f..%2fsystem%2finfo /v1/me%00 /v1/me%0a /v1/me%20
//v1/me /v1//me /./v1/me /x/../v1/me /%2fv1/me /%761/me /v1/%6de /v1/me%2Fworkouts /V1/ME /\\v1/me /v1\\me /v1/me\\..\\system
//healthz /healthz/ /healthz/. /healthz/.. /healthz/../v1/system/info /healthz;x /healthz%3F /healthz%3Fx=1 /Healthz
/HEALTHZ /healthz%20 /healthz%0d%0aX: /healthz.json /healthz&x /healthz#x /healthz?x#y /healthz?"x" /healthz?\u00e9
/heal%74hz /%68ealthz /%2e/healthz /..;/healthz /healthz%2f%2e%2e%2fv1%2fsystem%2finfo /.%2e/healthz
/oauth /oauth/ /oauth/authorize/ /oauth/Authorize /oauth//authorize /oauth/introspect /oauth/userinfo /oauth/token/
/alkion-sync /alkion-sync/ /alkion-sync/v1 /alkion-sync/v1/ /alkion-sync/v1/other /alkion-sync/v2/session
/alkion-sync/v1/session/ /alkion-sync/v1//session /alkion-sync/v1/../v1/session /alkion-sync/v1/session%2f
/.well-known /.well-known/ /.well-known/openid-configuration /.well-known/oauth-authorization-server/x
/.well-known/oauth-protected-resource/v1/me /openapi.json/ /openapi_json /openapi.jsonx /favicon.ico /robots.txt
/index.html /? /?x=1 /account?x#y * healthz ?x http://hub.example.org/healthz https://hub.example.org/healthz
http://auth.example.org/if/flow/animus-lan-normal/ http://api:8095/v1/system/info http://x@hub.example.org/healthz
/application/o/token/ /if/flow/animus-lan-normal/ /static/dist/styles/authentik.css
/alkion-sync/sign-in /alkion-sync/sign-in/ /alkion-sync/sign-in/other /alkion-sync/sign-in/v1/push /alkion-sync/token /alkion-sync/revoke
/alkion-sync/v1/sign-in/token /alkion-sync/v1/token /alkion-sync/v1/../sign-in/token /alkion-sync/v2/sign-in/token /sign-in/token
//alkion-sync/sign-in/token /alkion-sync//sign-in/token /alkion-sync/./sign-in/token /x/../alkion-sync/sign-in/token /Alkion-Sync/sign-in/token
/alkion-sync/Sign-In/token /alkion-sync/sign_in/token /alkion-sync/signin/token /alkion-sync/sign%2Din/token /alkion-sync/sign-in%2ftoken
/alkion-sync/sign-in/token/revoke http://hub.example.org/alkion-sync/sign-in/token https://hub.example.org/alkion-sync/sign-in/revoke
'''.split()
CLOSED_HUB += ['/account/phones', '/account/phones/', '/account/phones/x', '/account/phones/new', f'/account/phones/{UUID}', f'/account/phones/{UUID}/', f'/account/phones/{UUID}/change',
               f'/account/phones/{UUID}/remove/', f'/account/phones/{UUID}/remove/x', f'/account/phones/{UUID}/x/remove', f'/account/phones/{UUID}//remove', f'/account/phones//{UUID}/remove',
               f'/account//phones/{UUID}/remove', f'//account/phones/{UUID}/remove', '/account/phones//remove', '/account/phones/remove', '/account/phones/../remove', f'/account/phones/{UUID}/Remove',
               f'/account/phones/{UUID}/removex', f'/account/phones/{UUID}%2fremove', f'/account/phones/{"a" * 65}/remove', f'/account/phone/{UUID}/remove']
# Endings and spellings beside each address of the app's sign-in.
CLOSED_HUB += [address + end for address in SIGN_IN for end in ('/', '//', '/.', '/..', '/x', 's', '.json', ';', ';a=1', '&x', '%00', '%0a', '%20', '%2f', '%3F', '%3Fx=1',
                                                                 '#x', '?x#y', '?"x"', '?\u00e9', '\\\\')]
CLOSED_HUB += [spelled for address in SIGN_IN for front, word in [address.rsplit('/', 1)] for spelled in (
    f'{front}//{word}', f'{front}/./{word}', f'{front}/../sign-in/{word}', f'{front}/{word.upper()}', f'{front}/{word.title()}', f'{front}/%{ord(word[0]):02x}{word[1:]}',
    f'{front}\\\\{word}', f'{front}/x/..%2f{word}', f'{front}/%2e/{word}')]
CLOSED_AUTH = '''
/ /if/admin/ /if/admin /if/user/ /if/flow/default-authentication-flow/ /if/flow/default-invalidation-flow/
/if/flow/animus-lan-authorization/ /if/flow/animus-lan-normal /if/flow/animus-lan-normal/x /if/flow/animus-lan-normal//
/if/flow/ANIMUS-LAN-NORMAL/ /if/flow/animus-lan-normal%2f /if/flow/animus-lan-norma%6c/ /if//flow/animus-lan-normal/
//if/flow/animus-lan-normal/ /if/flow/../flow/animus-lan-normal/ /if/flow/animus-lan-normal/../default-authentication-flow/
/if/flow/animus-lan-normal;/ /if/flow/animus-lan-normal/;x /if/flow/animus-lan-normal/%2e%2e/x/ /If/flow/animus-lan-normal/
/api/v3/ /api/v3/core/users/ /api/v3/core/tokens/ /api/v3/root/config/ /api/v3/schema/ /api/v3/admin/version/
/api/v3/flows/executor/default-authentication-flow/ /api/v3/flows/executor/animus-lan-authorization/
/api/v3/flows/executor/animus-lan-normal /api/v3/flows/executor/animus-lan-normal/../../../core/users/
/api/v3/flows/executor/animus-lan-normal%2f..%2f..%2f /api/v3/flows/inspector/animus-lan-normal/ /api//v3/core/users/
/flows/-/default/authentication/ /flows/-/default/invalidation/ /flows/-/cancel /flows/-/cancel/x /flows/-/cancel//
/application/o/userinfo/ /application/o/userinfo /application/o/revoke/ /application/o/introspect/ /application/o/device/
/application/o/alkion-lan/jwks/ /application/o/alkion-lan/end-session/ /application/o/alkion-lan/
/application/o/other/.well-known/openid-configuration /application/o/alkion-lan/.well-known/openid-configuration/
/application/o/alkion-lan/xwell-known/openid-configuration /application/o/authorize /application/o/authorize//
/application/o/authorize/..;/userinfo/ /application/o/Authorize/ /application/o/%61uthorize/ /application/o/token
/application/o/token/x /application/o/token// /application/o/Token/ /application/o/tok%65n/ /application/o/token/%2e%2e/userinfo/
/application/o//token/ /application/o/./token/ /application/o/token;/ /application/o/token%2f /application/o/tokens/ /application/o/x/token/
/application/o/alkion-lan/register/ /application/saml/x/ /source/oauth/x/ /ws/client/ /ws/ /-/health/live/ /-/metrics/
/metrics /outpost.goauthentik.io/ /outpost.goauthentik.io/ping /setup /setup/ /media/x.png /files/media/x.png
/static/ /static/dist/ /static/dist/.env /static/dist/../authentik/x.js /static/dist/x/..%2f..%2fy.js /static/dist//x.js
/static/dist/%2e%2e/x.js /static/dist/x.js%00 /static/dist/x.js?a=<b> /static/dist/x.js/ /static/authentik/x.js
/static/dist/x\\y.js /static/dist/.hidden/x.js /static/dist/x.js;y /STATIC/dist/x.js /healthz /account /v1/me /oauth/token
/alkion-sync/sign-in/token /alkion-sync/sign-in/revoke
http://auth.example.org/application/o/authorize/ http://auth-inside:9000/if/admin/ https://x/if/flow/animus-lan-normal/ *
'''.split()

FORBIDDEN = '''Forwarded;X-Forwarded-For;X-Forwarded-Host;X-Forwarded-Port;X-Forwarded-Server;X-Forwarded-Ssl;X-Forwarded-Scheme;
X-Forwarded-By;X-Forwarded;X-Forwarded-Client-Cert;X-Forwarded-User;x-FORWARDED-for;X_Forwarded_For;X_Forwarded_Proto;
X_FORWARDED_HOST;X-Forwarded_Proto;X-Real-IP;X_Real_IP;True-Client-IP;Client-IP;X-Client-IP;X-Cluster-Client-IP;
Cf-Pseudo-IPv4;Cf-Connecting-IPv6;CF_CONNECTING_IP;Fastly-Client-IP;Cf-Visitor;Cf-Ray;Cf-IPCountry;Cdn-Loop;Via;Proxy;
Proxy-Authorization;X-Host;X-Url-Scheme;X-Scheme;Front-End-Https;Remote_User;X-Original-Anything;X-Rewrite-Anything;
X_HTTP_Method_Override;X_Original_URL;X-Authentik-Remote-IP;X-Authentik-Outpost-Token;HTTP_X_FORWARDED_PROTO'''.replace('\n', '').split(';')
REWRITING = '''X-HTTP-Method-Override X-HTTP-Method X-Method-Override X-Original-URL X-Original-URI X-Original-Host X-Original-Method
X-Rewrite-URL X-Rewrite-URI X-Forwarded-Uri X-Forwarded-Method X-Forwarded-Prefix X-Forwarded-Path x-http-method-override'''.split()


def run(*arguments, check=True, timeout=120, **options):
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=timeout, **options)
    if check and result.returncode != 0:
        raise RuntimeError(f'{" ".join(arguments[:4])}: {result.stderr.strip()[-600:]}')
    return result


class Check:
    """Counts what holds and collects what doesn't."""
    def __init__(self):
        self.good, self.bad = 0, []

    def that(self, ok, text):
        if ok:
            self.good += 1
        else:
            self.bad.append(text)
        return ok

    def done(self, title):
        print(f'{"FAIL" if self.bad else "PASS"}: {title}: {self.good} hold, {len(self.bad)} do not', flush=True)
        for text in self.bad[:12]:
            print('   ', text[:400])
        failed, self.good, self.bad = bool(self.bad), 0, []
        return failed


class Stage:
    def __init__(self, prefix, network_range, folder):
        self.prefix, self.folder = prefix, folder
        nets = ipaddress.ip_network(network_range).subnets(new_prefix=24)
        self.gate_net, self.door_net, self.out_net, self.other_net = [str(next(iter(n.subnets(new_prefix=28)))) for n, _ in zip(nets, range(4))]
        self.project = f'{prefix}-project'
        self.stand_ins = {'api': f'{prefix}-api', 'auth': f'{prefix}-auth'}
        self.client, self.neighbour = f'{prefix}-visitor', f'{prefix}-neighbour'
        self.stack_net, self.other = f'{prefix}_gate', f'{prefix}_other'
        self.gate, self.tunnel = f'{self.project}-gate-1', f'{self.project}-tunnel-1'
        # The real file. Only names that belong to the real machine change, and the
        # tunnel program gets no way out: nothing here talks to Cloudflare.
        bridge = f'br-{zlib.crc32(prefix.encode()):08x}'
        text = (HERE / 'docker-compose.yml').read_text()
        for old, new in (('name: ct-animus-gate\n', f'name: {self.project}\n'), ('name: ct-animus_gate\n', f'name: {self.stack_net}\n'),
                         ('br-animus-door', bridge + 'd'), ('br-animus-out', bridge + 'o'),
                         ('  out:\n', '  out:\n    internal: true\n'), ('./Caddyfile', str(HERE / 'Caddyfile'))):
            assert text.count(old) == 1, old
            text = text.replace(old, new)
        self.compose_file = folder / 'docker-compose.yml'
        self.compose_file.write_text(text)
        settings = (HERE / 'tunnel.yml').read_text().replace('@TUNNEL_ID@', '11111111-1111-4111-8111-111111111111').replace('@PUBLIC_DOMAIN@', 'example.org')
        (folder / 'tunnel.yml').write_text(settings)
        (folder / 'credentials.json').write_text(json.dumps(
            {'AccountTag': '0' * 32, 'TunnelSecret': base64.b64encode(b'x' * 32).decode(), 'TunnelID': '11111111-1111-4111-8111-111111111111'}))
        for name in ('tunnel.yml', 'credentials.json'):
            (folder / name).chmod(0o644)
        folder.chmod(0o755)
        self.environment = {k: os.environ[k] for k in ('PATH', 'HOME') if k in os.environ} | {
            'COMPOSE_DISABLE_ENV_FILE': '1', 'PUBLIC_DOMAIN': 'example.org', 'DOOR_SUBNET': self.door_net, 'OUT_SUBNET': self.out_net,
            'PUBLIC_DNS_IPV4': '192.0.2.53', 'TUNNEL_SETTINGS': str(folder / 'tunnel.yml'), 'TUNNEL_CREDENTIALS': str(folder / 'credentials.json')}

    def compose(self, *arguments, environment=None, check=True):
        return run('docker', 'compose', '-f', str(self.compose_file), *arguments, env=environment or self.environment, check=check)

    def python(self, name, networks, *arguments):
        first, *rest = networks
        run('docker', 'create', '--name', name, '--init', '--network', first[0], *(f'--network-alias={a}' for a in first[1]),
            '--memory', '256m', '-v', f'{HERE / "testdata"}:/t:ro', PYTHON, *arguments)
        for network, aliases in rest:
            run('docker', 'network', 'connect', *(f'--alias={a}' for a in aliases), network, name)
        run('docker', 'start', name)

    def up(self):
        isolated = ('--internal', '-o', 'com.docker.network.bridge.gateway_mode_ipv4=isolated')
        run('docker', 'network', 'create', *isolated, '--subnet', self.gate_net, self.stack_net)
        run('docker', 'network', 'create', '--subnet', self.other_net, self.other)
        # As in the stack: more networks than one, and auth-inside on this one only.
        self.python(self.stand_ins['api'], [(self.stack_net, ['api']), (self.other, ['api'])], 'python', '-u', '/t/standin.py', '8095')
        self.python(self.stand_ins['auth'], [(self.stack_net, ['auth-inside', 'auth-server']), (self.other, ['auth-server'])], 'python', '-u', '/t/standin.py', '9000')
        self.python(self.neighbour, [(self.other, ['database']), ], 'python', '-u', '/t/standin.py', '5432')
        self.compose('up', '-d', 'gate')
        self.python(self.client, [(f'{self.project}_door', [])], 'sleep', '3600')
        for _ in range(60):
            if self.ask([(HUB, 'GET', '/healthz')])[0].startswith(b'HTTP/1.1 200'):
                self.seen()
                return
            time.sleep(0.5)
        raise RuntimeError('the gate did not come up: ' + run('docker', 'logs', self.gate, check=False).stderr[-500:])

    def token_address(self, word):
        """The gate anew with this word for the login's token address, or without the setting."""
        self.compose('up', '-d', 'gate', environment=self.environment | ({} if word is None else {'LOGIN_TOKEN_ADDRESS': word}))
        for _ in range(60):
            if self.ask([(HUB, 'GET', '/healthz', [('Connection', 'close')])])[0].startswith(b'HTTP/1.1 200'):
                self.seen()
                return
            time.sleep(0.5)
        raise RuntimeError(f'the gate did not come up with {word!r}')

    def down(self):
        run('docker', 'rm', '-f', self.client, self.neighbour, *self.stand_ins.values(), check=False)
        self.compose('down', '--timeout', '3', check=False)
        run('docker', 'network', 'rm', self.stack_net, self.other, check=False)

    def ask(self, requests, *, sender=None, host='gate', port=8080, limit=15):
        """Each request is raw bytes or (name, method, address[, headers[, body]])."""
        raw = [[host, port, base64.b64encode(r if isinstance(r, bytes) else request(*r)).decode()] for r in requests]
        result = run('docker', 'exec', '-i', sender or self.client, 'python', '/t/visitor.py', str(limit), input=json.dumps(raw), timeout=300)
        return [base64.b64decode(answer) for answer in json.loads(result.stdout)]

    def seen(self):
        """What reached the stand-ins since the last look, by stand-in."""
        result = {}
        for name, container in self.stand_ins.items():
            text = run('docker', 'exec', container, 'sh', '-c', 'cat /tmp/seen 2>/dev/null; rm -f /tmp/seen', check=False).stdout
            result[name] = [json.loads(line) | {'head': base64.b64decode(json.loads(line)['head'])} for line in text.splitlines()]
        return result


def cloudflare(client=VISITOR):
    return [('X-Forwarded-Proto', 'https'), ('Cf-Connecting-IP', client), ('X-Forwarded-For', client), ('Connection', 'keep-alive')]


def request(host, method, address, headers=(), body=b'', *, base=None):
    lines = [f'{method} {address} HTTP/1.1', f'Host: {host}'] if host is not None else [f'{method} {address} HTTP/1.1']
    given = {name.lower() for name, _ in headers}
    lines += [f'{n}: {v}' for n, v in (cloudflare() if base is None else base) if not (n == 'Connection' and 'connection' in given)]
    lines += [f'{n}: {v}' for n, v in headers]
    if body or method in ('POST', 'PUT', 'PATCH'):
        if not given & {'content-length', 'transfer-encoding'}:
            lines.append(f'Content-Length: {len(body)}')
    return '\r\n'.join(lines).encode('utf-8') + b'\r\n\r\n' + body


def answer(raw):
    head, _, body = raw.partition(b'\r\n\r\n')
    first, *lines = head.decode('latin-1').split('\r\n')
    match = re.match(r'HTTP/1\.[01] (\d{3})', first)
    headers = {}
    for line in lines:
        name, _, value = line.partition(':')
        headers.setdefault(name.lower(), []).append(value.strip())
    return int(match[1]) if match else 0, headers, body


def headers_of(entry):
    result = {}
    for line in entry['head'].decode('latin-1').split('\r\n')[1:]:
        name, _, value = line.partition(':')
        result.setdefault(name.lower(), []).append(value.strip())
    return result


def service_of(host):
    return 'api' if host == HUB else 'auth'


def exact_forwarding(check, entry, host, text, client=VISITOR):
    got = headers_of(entry)
    want = {'host': [host], 'x-forwarded-host': [host], 'x-forwarded-proto': ['https'], 'x-forwarded-for': [client]}
    for name, value in want.items():
        check.that(got.get(name) == value, f'{text}: {name} arrives as {got.get(name)}')
    extra = {n for n in got if ('forward' in n or 'original' in n or 'rewrite' in n or 'method' in n or n.startswith(('cf', 'cdn', 'true', 'proxy'))
                                or '_' in n or n in ('via', 'upgrade', 'te', 'trailer') or 'client-ip' in n or 'real-ip' in n)} - set(want)
    check.that(not extra, f'{text}: also arrives: {sorted(extra)}')


def check_open(stage, check, but=None):
    cases = [(host, method, address + query) for host, methods, address, _ in OPEN if (host, address) != but for method in methods
             for query in ('', '?a=1&b=%2Fx%3Dy~z', )]
    expected_cache = {(host, address): cache for host, _, address, cache in OPEN}
    marked = [(h, m, a, [('X-Test', str(i)), ('User-Agent', 'check'), ('Connection', 'close')]) for i, (h, m, a) in enumerate(cases)]
    # Static files take only harmless characters after the "?".
    marked = [(h, m, a.replace('%2Fx%3Dy~z', 'x'), hs) if '/static/' in a or '/assets/' in a else (h, m, a, hs) for h, m, a, hs in marked]
    marked = [case for case in marked if not ('/account/assets/' in case[2] and '?' in case[2])]
    answers = stage.ask(marked)
    seen = {(s, headers_of(e)['x-test'][0]): e for s, entries in stage.seen().items() for e in entries}
    for (host, method, address, headers), raw in zip(marked, answers):
        text, (status, got, _) = f'{method} {host}{address}', answer(raw)
        entry = seen.pop((service_of(host), headers[0][1]), None)
        if not check.that(status == 200 and entry, f'{text}: answer {status}, arrived: {bool(entry)}'):
            continue
        check.that(entry['head'].split(b'\r\n')[0].decode() == f'{method} {address} HTTP/1.1', f'{text}: arrives as {entry["head"][:120]}')
        exact_forwarding(check, entry, host, text)
        check.that(got.get('strict-transport-security') == ['max-age=31536000'], f'{text}: HSTS {got.get("strict-transport-security")}')
        cache = expected_cache[host, address.partition('?')[0]]
        check.that(got.get('cache-control') == [cache], f'{text}: Cache-Control {got.get("cache-control")}')
        leaks = [n for n in ('cdn-cache-control', 'cloudflare-cdn-cache-control', 'server', 'via', 'x-powered-by') if n in got]
        leaks += ['expires'] if 'expires' in got and cache != FILE else []
        check.that(not leaks, f'{text}: answer still has {leaks}')
    check.that(not seen, f'something else arrived: {list(seen)[:5]}')
    # A file that isn't there, or a page in its place, must not be kept.
    failing = [(h, 'GET', f'{a}?standin-status={s}') for h, _, a, c in OPEN if c == FILE and h == AUTH for s in (302, 403, 404, 500)]
    for case, raw in zip(failing, stage.ask(failing)):
        got = answer(raw)[1].get('cache-control')
        check.that(got == [PAGE], f'{case[2]}: Cache-Control {got}')
    status, got, _ = answer(stage.ask([(HUB, 'GET', '/', [('Connection', 'close')])])[0])
    check.that(status == 302 and got['location'] == ['/account'] and got['cache-control'] == [PAGE], f'/ answers {status} {got}')
    stage.seen()
    return check.done(f'{len(OPEN) - bool(but)} open addresses, {len(marked)} requests arrive unchanged')


def closed(check, stage, requests, title, statuses=(403, 404)):
    answers = stage.ask(requests)
    seen = stage.seen()
    for case, raw in zip(requests, answers):
        text = case[:160].decode('latin-1') if isinstance(case, bytes) else ' '.join(str(part) for part in case[:3]) + f' {list(case[3:4])}'[:160]
        status, got, _ = answer(raw)
        # 400 and 505 without our mark are Go's own refusal of what isn't HTTP/1.1.
        ours = status in statuses and got.get('x-animus-gate') == ['closed'] and got.get('strict-transport-security') == ['max-age=31536000'] \
            and got.get('cache-control') == [PAGE]
        refused = status in (400, 505) and got.get('x-animus-gate') in (None, ['error']) or not raw
        check.that(ours or refused, f'{text}: {raw[:200]}')
    for name, entries in seen.items():
        check.that(not entries, f'{len(entries)} reached {name}: {[e["head"][:90] for e in entries[:4]]}')
    return check.done(title)


def check_closed(stage, check):
    end = [('Connection', 'close')]
    cases = [(host, method, address.replace('\\\\', '\\'), end) for host, addresses in ((HUB, CLOSED_HUB), (AUTH, CLOSED_AUTH)) for address in addresses
             for method in ('GET', 'POST') if not (address in ('/?', '/?x=1') and method == 'GET')]
    cases = [c for c in cases if not (c[0] == HUB and c[2] == '/account/tokens' )]
    failed = closed(check, stage, cases, f'{len(CLOSED_HUB) + len(CLOSED_AUTH)} closed or oddly spelled addresses')
    wrong = [(host, method, address, end) for host, methods, address, _ in OPEN for method in METHODS if method not in methods]
    failed |= closed(check, stage, wrong, 'every other method on every open address')
    raw = [f'GET {a}{tail}\r\nHost: {HUB}\r\nX-Forwarded-Proto: https\r\nCf-Connecting-IP: {VISITOR}\r\nConnection: close\r\n\r\n'.encode()
           for a in ('/healthz',) for tail in (' HTTP/1.1 junk', '\tHTTP/1.1', ' HTTP/1.0', ' HTTP/2.0', ' HTTP/0.9', ' http/1.1', '', ' x HTTP/1.1')]
    names = [None, '', 'example.org', 'www.example.org', 'hub.example.org.', 'HUB.example.org', 'hub.example.org:80', 'hub.example.org:443',
             'hub.example.org:8080', 'hub.example.org, x', 'hub.example.com', 'hub', 'gate', 'gate:8080', 'api', 'auth.lan', 'hub.lan',
             'x.hub.example.org', 'hub.example.org@x', '127.0.0.1', '[::1]', 'auth.example.org.', 'AUTH.example.org', 'hub_example.org', 'hub%2eexample.org']
    raw += [request(name, 'GET', a, end) for name in names for a in ('/healthz', '/application/o/authorize/')]
    raw += [request(name, 'POST', a, end, b'grant_type=x') for name in names for a in SIGN_IN]
    raw += [request(HUB, method, a, end + [('Host', other)]) for other in (HUB, AUTH, 'x') for method, a in (('GET', '/healthz'), ('POST', SIGN_IN[0]), ('POST', SIGN_IN[1]))]
    raw += [b'GET /healthz HTTP/1.0\r\n\r\n', b'GET /healthz\r\n\r\n', b'GET http://hub.example.org/healthz HTTP/1.0\r\n\r\n', b'\x16\x03\x01\x02\x00\x01\x00\x01\xfc\x03\x03',
            b'PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n']
    failed |= closed(check, stage, raw, 'odd request lines, wrong, missing and doubled names')
    return failed


def check_sender(stage, check):
    def case(headers, address='/healthz', host=HUB, method='GET'):
        return request(host, method, address, [('Connection', 'close')], base=headers)
    proto, client = ('X-Forwarded-Proto', 'https'), ('Cf-Connecting-IP', VISITOR)
    cases = [case(h, a, HUB, m) for m, a in (('GET', '/healthz'), ('POST', SIGN_IN[0]), ('POST', SIGN_IN[1])) for h in (
        [], [proto], [client], [('X-Forwarded-Proto', 'http'), client], [('X-Forwarded-Proto', 'HTTPS'), client], [proto, proto, client],
        [proto, ('X-Forwarded-Proto', 'http'), client], [('X-Forwarded-Proto', 'http'), proto, client], [('X-Forwarded-Proto', 'https, https'), client],
        [('X-Forwarded-Proto', 'https,http'), client], [('X-Forwarded-Proto', ''), client], [('X_Forwarded_Proto', 'https'), client],
        [proto, client, client], [proto, client, ('Cf-Connecting-IP', '192.0.2.78')], [proto, client, ('CF-CONNECTING-IP', '192.0.2.78')],
        *[[proto, ('Cf-Connecting-IP', value)] for value in (
            '', 'x', '192.0.2.77, 192.0.2.78', '192.0.2.77,', '192.0.2.77 192.0.2.78', '192.0.2.256', '192.0.2', '192.0.2.77:80', '0300.0.2.1', '1.2.3.4.5',
            '[2001:db8::1]', '[2001:db8::1]:443', '2001:db8::1%eth0', '2001:db8:::1', ':', '::', '::1', '127.0.0.1', '10.0.0.1', '192.168.1.1', '172.16.0.1', '169.254.1.1',
            'fe80::1', 'fd00::1', '224.0.0.1', '0.0.0.0', '100.64.0.1', '::ffff:10.0.0.1', '::ffff:a00:1', '::ffff:8.8.8.8', '\u0661.2.3.4')])]
    failed = closed(check, stage, cases, 'no exact word from Cloudflare', (403,))
    good = {'192.0.2.77': '192.0.2.77', '2001:db8::1': '2001:db8::1', '2001:DB8:0:0::1': '2001:db8::1', '2001:db8:1:2:3:4:5:6': '2001:db8:1:2:3:4:5:6'}
    for host in (HUB, AUTH):
        address = '/healthz' if host == HUB else '/if/flow/animus-lan-normal/'
        for sent, wanted in good.items():
            raw = stage.ask([case([proto, ('Cf-Connecting-IP', sent), ('X-Forwarded-For', '198.51.100.9, ' + sent)], address, host)])[0]
            entries = stage.seen()[service_of(host)]
            if check.that(answer(raw)[0] == 200 and len(entries) == 1, f'{sent}: {raw[:100]}'):
                exact_forwarding(check, entries[0], host, sent, wanted)
    failed |= check.done('usable client addresses, IPv4 and IPv6')
    # The server and the login share a network with the gate. They are not Cloudflare.
    for name in stage.stand_ins.values():
        address = json.loads(run('docker', 'inspect', stage.gate).stdout)[0]['NetworkSettings']['Networks'][stage.stack_net]['IPAddress']
        raw = stage.ask([(HUB, 'GET', '/healthz', [('Connection', 'close')])], sender=name, host=address)[0]
        check.that(answer(raw)[0] == 403, f'{name} may speak for Cloudflare: {raw[:100]}')
    check.that(not any(stage.seen().values()), 'a request from the stack arrived')
    return failed | check.done('no other container can speak in Cloudflare\'s place')


def check_forged(stage, check):
    end, cases = [('Connection', 'close')], []
    for host, method, address in ((HUB, 'GET', '/account'), (HUB, 'POST', '/alkion-sync/v1/push'), (HUB, 'POST', SIGN_IN[0]), (HUB, 'POST', SIGN_IN[1]), (HUB, 'GET', '/v1/me'), (HUB, 'GET', ASSET + 'pages.css'),
                                  (AUTH, 'GET', '/if/flow/animus-lan-normal/'), (AUTH, 'POST', '/application/o/token/'), (AUTH, 'GET', '/static/dist/x.js'),
                                  (AUTH, 'POST', '/api/v3/flows/executor/animus-lan-normal/')):
        for name in [*FORBIDDEN, *(REWRITING if host == HUB else [])]:
            for times in (1, 2):
                cases.append((host, method, address, end + [(name, 'forged.example')] * times))
    cases = [(h, m, a, hs + [('X-Test', str(i)), ('Cookie', 'a=1'), ('Authorization', 'Bearer x'), ('X-authentik-CSRF', 'token')]) for i, (h, m, a, hs) in enumerate(cases)]
    # The login's limit on guessing goes by this one.
    cases = [(h, m, a, hs + ([('Sec-Fetch-Site', ('cross-site', 'same-origin')[i % 2])] if h == AUTH else [])) for i, (h, m, a, hs) in enumerate(cases)]
    answers = stage.ask(cases)
    seen = {headers_of(e)['x-test'][0]: e for entries in stage.seen().values() for e in entries}
    for i, (case, raw) in enumerate(zip(cases, answers)):
        text = f'{case[0]}{case[2]} with {case[3][1][0]}'
        entry = seen.get(str(i))
        if check.that(answer(raw)[0] == 200 and entry, f'{text}: {raw[:80]}'):
            exact_forwarding(check, entry, case[0], text)
            got = headers_of(entry)
            check.that(b'forged.example' not in entry['head'], f'{text}: arrives')
            check.that(got.get('cookie') == ['a=1'] and got.get('authorization') == ['Bearer x'] and got.get('x-authentik-csrf') == ['token'], f'{text}: the visitor\'s own headers are gone')
            if case[0] == AUTH:
                check.that(got.get('sec-fetch-site') == [dict(case[3])['Sec-Fetch-Site']], f'{text}: Sec-Fetch-Site arrives as {got.get("sec-fetch-site")}')
    failed = check.done(f'{len(FORBIDDEN)} forged headers, once and doubled, never arrive')
    cases = [(AUTH, m, a, end + [(name, '/if/admin/')] * times) for name in REWRITING for times in (1, 2)
             for m, a in (('GET', '/if/flow/animus-lan-normal/'), ('POST', '/application/o/token/'), ('GET', '/static/dist/x.js'))]
    return failed | closed(check, stage, cases, 'the login refuses headers that rewrite path or method', (403,))


def check_tricks(stage, check):
    push, token = '/alkion-sync/v1/push', '/application/o/token/'
    inner = request(HUB, 'GET', '/v1/system/info')
    cases = []
    for host, address in ((HUB, push), (AUTH, token), (HUB, '/oauth/token'), (HUB, SIGN_IN[0]), (HUB, SIGN_IN[1])):
        cases += [
            request(host, 'POST', address, [('Transfer-Encoding', 'chunked')], b'0\r\n\r\n' + inner),
            request(host, 'POST', address, [('Content-Length', '4'), ('Transfer-Encoding', 'chunked')], b'0\r\n\r\n' + inner),
            request(host, 'POST', address, [('Transfer-Encoding', 'chunked'), ('Content-Length', '4')], b'5\r\nhello\r\n0\r\n\r\n'),
            request(host, 'POST', address, [('Transfer-Encoding', 'chunked'), ('Trailer', 'X-Forwarded-For')], b'1\r\na\r\n0\r\nX-Forwarded-For: 1.2.3.4\r\n\r\n'),
            request(host, 'POST', address, [('Transfer-Encoding', 'xchunked')], b'0\r\n\r\n'),
            request(host, 'POST', address, [('Transfer-Encoding', 'chunked, identity')], b'0\r\n\r\n'),
            request(host, 'POST', address, [('Transfer-Encoding', 'chunked'), ('Transfer-Encoding', 'identity')], b'0\r\n\r\n'),
            request(host, 'POST', address, [('Transfer-Encoding', '\x0bchunked')], b'0\r\n\r\n'),
            request(host, 'POST', address, [('Transfer-Encoding ', 'chunked')], b'0\r\n\r\n'),
            request(host, 'POST', address, [('Content-Length', '3'), ('Content-Length', '4')], b'abcd'),
            request(host, 'POST', address, [('Content-Length', '-1')], b'abcd'),
            request(host, 'POST', address, [('Content-Length', '+4')], b'abcd'),
            request(host, 'POST', address, [('Content-Length', '4, 4')], b'abcd'),
        ]
        for value in ('Upgrade', 'upgrade, keep-alive', 'keep-alive, X-Forwarded-For', 'X-Forwarded-Proto', 'close, Cookie', 'Authorization', 'keep-alive,'):
            cases.append(request(host, 'POST', address, [('Connection', value)], b'abcd'))
        cases += [request(host, 'POST', address, [('Connection', 'Upgrade'), ('Upgrade', u)], b'') for u in ('websocket', 'h2c', 'TLS/1.0')]
        cases += [request(host, 'POST', address, [('Upgrade', 'websocket')], b'')]
    answers = stage.ask(cases, limit=4)
    seen = stage.seen()
    for case, raw in zip(cases, answers):
        statuses = [int(s) for s in re.findall(rb'HTTP/1\.1 (\d{3})', raw)]
        check.that(statuses and set(statuses) <= {400, 403, 404, 501}, f'{case[:60]} … {case[-60:]}: {statuses}')
    for name, entries in seen.items():
        check.that(not entries, f'{len(entries)} reached {name}: {[(e["head"][:300], e["length"]) for e in entries[:3]]}')
    failed = check.done(f'{len(cases)} tricks with length, connection and protocol are refused')
    # Firefox sends "TE: trailers" with every request over HTTP/2 and HTTP/3.
    for host, method, address in ((HUB, 'GET', '/account'), (HUB, 'POST', push), (HUB, 'POST', SIGN_IN[0]), (AUTH, 'GET', '/if/flow/animus-lan-normal/'), (AUTH, 'POST', token)):
        for value in ('trailers', 'trailers, deflate;q=0.5'):
            raw = stage.ask([(host, method, address, [('TE', value), ('Connection', 'close')], b'abcd' if method == 'POST' else b'')])[0]
            entries = stage.seen()[service_of(host)]
            if check.that(answer(raw)[0] == 200 and len(entries) == 1, f'{host}{address} with TE: {value}: {raw[:100]}'):
                exact_forwarding(check, entries[0], host, f'{host}{address} with TE: {value}')
    failed |= check.done('a request with TE arrives without it')
    # Two requests in one: each is looked at on its own.
    double = request(HUB, 'GET', '/healthz') + request(HUB, 'GET', '/v1/system/info') + request(AUTH, 'GET', '/if/admin/') + request(HUB, 'GET', '/healthz?last', [('Connection', 'close')])
    hidden = request(HUB, 'POST', push, [], inner) + request(HUB, 'GET', '/v1/system/info', [('Connection', 'close')])
    fat = request(HUB, 'GET', '/healthz', [('Content-Length', str(len(inner)))], inner) + request(HUB, 'GET', '/docs', [('Connection', 'close')])
    for raw, statuses, lines in ((double, [200, 404, 403, 200], [b'GET /healthz HTTP/1.1', b'GET /healthz?last HTTP/1.1']),
                                 (hidden, [200, 404], [b'POST /alkion-sync/v1/push HTTP/1.1']), (fat, [200, 404], [b'GET /healthz HTTP/1.1'])):
        got = [int(s) for s in re.findall(rb'HTTP/1\.1 (\d{3})', stage.ask([raw], limit=4)[0])]
        entries = [e for es in stage.seen().values() for e in es]
        check.that(got == statuses and [e['head'].split(b'\r\n')[0] for e in entries] == lines, f'{raw[:50]}: {got}, {[e["head"][:60] for e in entries]}')
    return failed | check.done('several requests in one connection, and one hidden in a body')


def check_sizes(stage, check):
    end = [('Connection', 'close')]
    small = [(HUB, '/alkion-sync/v1/push', 1 << 20), (HUB, '/alkion-sync/v1/push', (1 << 20) + 1), (HUB, '/oauth/token', 16 << 10), (HUB, '/account/tokens', 16 << 10),
             (AUTH, '/application/o/token/', 10 ** 6), *[(HUB, address, 8 << 10) for address in SIGN_IN]]
    for host, address, size in small:
        status = answer(stage.ask([(host, 'POST', address, end, b'x' * size)])[0])[0]
        entries = stage.seen()[service_of(host)]
        check.that(status == 200 and [(e['length'], e['complete']) for e in entries] == [(size, True)], f'{address} with {size} bytes: {status}, {entries and entries[0]["length"]}')
    for host, address, size in ((HUB, '/alkion-sync/v1/push', (2 << 20) + 1), (HUB, '/oauth/token', (64 << 10) + 1), (HUB, '/account/tokens', (64 << 10) + 1),
                                (HUB, '/v1/me', (64 << 10) + 1), (AUTH, '/application/o/token/', 10 ** 6 + 1), *[(HUB, address, (8 << 10) + 1) for address in SIGN_IN],
                                (AUTH, '/api/v3/flows/executor/animus-lan-normal/', 3 * 10 ** 6)):
        method = 'GET' if address == '/v1/me' else 'POST'
        status, got, _ = answer(stage.ask([(host, method, address, end, b'x' * size)])[0])
        entries = [e for e in stage.seen()[service_of(host)] if e['complete']]
        check.that(status == 413 and not entries and got.get('cache-control') == [PAGE] and got.get('strict-transport-security') == ['max-age=31536000'],
                   f'{address} with {size} bytes: {status}, complete at the service: {len(entries)}, {got}')
    failed = check.done('bodies up to and above each limit')
    status = answer(stage.ask([(HUB, 'GET', '/healthz', end + [('X-Big', 'x' * 100_000)])])[0])[0]
    check.that(status == 431, f'a header of 100 kB: {status}')
    started = time.monotonic()
    status, _, body = answer(stage.ask([(HUB, 'GET', '/alkion-sync/v1/feed?standin-wait=25', end)], limit=40)[0])
    check.that(status == 200 and body == b'answer of the stand-in' and time.monotonic() - started > 24, f'a slow answer: {status} {body}')
    stage.seen()
    return failed | check.done('a too big header, and an answer that takes 25 seconds')


def check_token_address(stage, check):
    end, token = [('Connection', 'close')], '/application/o/token/'
    form = b'grant_type=authorization_code&code=x'
    asked = [(AUTH, 'POST', token + query, end, form) for query in ('', '?a=1')]
    try:
        stage.token_address('closed')
        failed = check_open(stage, check, but=(AUTH, token))
        failed |= closed(check, stage, asked + [(AUTH, method, token, end) for method in METHODS if method != 'POST'], 'closed by its setting: the login\'s token address', (403,))
        failed |= closed(check, stage, [(AUTH, method, address.replace('\\\\', '\\'), end) for address in CLOSED_AUTH for method in ('GET', 'POST')], 'and everything beside it')
        for word in ('', 'Open', 'open ', 'yes', 'true'):
            stage.token_address(word)
            failed |= closed(check, stage, asked, f'the word {word!r} closes it too', (403,))
    finally:
        for word in ('open', None):
            stage.token_address(word)
            check.that([answer(raw)[0] for raw in stage.ask(asked)] == [200, 200] and len(stage.seen()['auth']) == 2, f'not open again with {word!r}')
    return failed | check.done('and it opens again, with the word and without the setting')


def check_logs(stage, check):
    # Also in the headers, the body and the answer; and once the services are gone.
    marks = [('Cookie', SECRET), ('Authorization', f'Bearer {SECRET}'), ('X-Own', SECRET), ('Referer', f'https://x/?code={SECRET}'), ('User-Agent', SECRET)]
    def requests():
        cases = [(HUB, 'GET', f'/account/callback?code={SECRET}', marks), (HUB, 'GET', f'/oauth/authorize?state={SECRET}', marks),
                 (HUB, 'POST', f'/oauth/token?x={SECRET}', marks, f'code={SECRET}'.encode()), (AUTH, 'GET', f'/application/o/authorize/?state={SECRET}', marks),
                 (AUTH, 'POST', f'/api/v3/flows/executor/animus-lan-normal/?query=next%3D{SECRET}', marks, SECRET.encode()),
                 # The app's sign-in: codes and tokens in the form, and where they don't belong.
                 (HUB, 'POST', f'{SIGN_IN[0]}?code={SECRET}', marks, f'grant_type=authorization_code&code={SECRET}&code_verifier={SECRET}'.encode()),
                 (HUB, 'POST', f'{SIGN_IN[1]}?token={SECRET}', marks, f'token={SECRET}'.encode()),
                 (HUB, 'POST', f'{SIGN_IN[0]}?{SECRET}', marks, SECRET.encode() * 1000), (HUB, 'GET', f'{SIGN_IN[0]}?code={SECRET}', marks),
                 (HUB, 'POST', f'{SIGN_IN[0]}/?code={SECRET}', marks, SECRET.encode()), (HUB, 'POST', f'{SIGN_IN[1]}%3Ftoken={SECRET}', marks, SECRET.encode()),
                 (HUB, 'GET', f'/v1/system/info?{SECRET}', marks),
                 (HUB, 'GET', f'/account/callback%3Fcode={SECRET}', marks), (AUTH, 'GET', f'/if/admin/?{SECRET}', marks), (HUB, 'GET', f'http://hub.example.org/account/callback?code={SECRET}', marks),
                 (HUB, 'GET', f'/healthz?{SECRET}', [('Upgrade', SECRET)]), (HUB, 'POST', f'/oauth/token?{SECRET}', [], b'x' * 70_000)]
        return [(*c[:3], [*c[3], ('Connection', 'close')], *c[4:]) for c in cases] + [request(HUB, 'GET', f'/healthz?{SECRET}\x01'), request(HUB, 'GET', f'/account?{SECRET}=%zz', marks + [('Connection', 'close')])]
    first = [answer(raw)[0] for raw in stage.ask(requests())]
    run('docker', 'stop', '--time', '1', *stage.stand_ins.values())
    down = stage.ask(requests())
    second = [answer(raw)[0] for raw in down]
    check.that(first[:7] == [200] * 7, f'answered: {first}')
    check.that(second[:7] == [502] * 7, f'with the services down: {second}')
    for raw in down[:7]:
        _, got, _ = answer(raw)
        check.that(got.get('cache-control') == [PAGE] and got.get('strict-transport-security') == ['max-age=31536000'] and got.get('x-animus-gate') == ['error'], f'error answer: {got}')
    result = run('docker', 'logs', stage.gate)
    log = result.stdout + result.stderr
    lines = [json.loads(line) for line in log.splitlines() if line.startswith('{')]
    check.that(SECRET not in log and 'ANSWERSECRET' not in log, 'a secret is in the log: ' + next((l for l in log.splitlines() if 'SECRET' in l), '')[:500])
    check.that(not re.search(r'[?]', ''.join(str(l.get('path', '')) for l in lines)), 'a path has a "?"')
    check.that(any(l.get('path') == '/account/callback' and l.get('status') == 200 for l in lines), 'path and result are missing')
    check.that(any(l.get('path') == '/account/callback' and l.get('status') == 502 for l in lines), 'path and result of a failed request are missing')
    for address in SIGN_IN:
        check.that({200, 502} <= {l.get('status') for l in lines if l.get('path') == address}, f'path and result of {address} are missing')
    check.that(any(l['level'] == 'error' for l in lines), 'no error line at all: this test proves nothing')
    kinds = sorted({key for line in lines for key in line})
    failed = check.done(f'{len(lines)} log lines hold no "?", header, cookie or body; their fields: {" ".join(kinds)}')
    # The services come back, one of them under another address.
    run('docker', 'rm', '-f', stage.stand_ins['api'])
    run('docker', 'run', '-d', '--name', f'{stage.prefix}-squatter', '--network', stage.stack_net, PYTHON, 'sleep', '600')
    stage.python(stage.stand_ins['api'], [(stage.stack_net, ['api'])], 'python', '-u', '/t/standin.py', '8095')
    run('docker', 'start', stage.stand_ins['auth'])
    time.sleep(2)
    back = [answer(raw)[0] for raw in stage.ask([(HUB, 'GET', '/healthz', [('Connection', 'close')]), (AUTH, 'GET', '/flows/-/cancel/', [('Connection', 'close')])])]
    check.that(back == [200, 200], f'after a restart of the services: {back}')
    run('docker', 'rm', '-f', f'{stage.prefix}-squatter')
    return failed | check.done('the gate finds the services again, also at a changed address')


def check_reach(stage, check):
    def info(name):
        return json.loads(run('docker', 'inspect', name).stdout)[0]
    def reaches(host, port):
        return run('docker', 'exec', stage.gate, 'nc', '-z', '-w', '2', host, str(port), check=False).returncode == 0
    stand = {k: info(v)['NetworkSettings']['Networks'] for k, v in stage.stand_ins.items()}
    database = info(stage.neighbour)['NetworkSettings']['Networks'][stage.other]['IPAddress']
    host = json.loads(run('docker', 'network', 'inspect', stage.other).stdout)[0]['IPAM']['Config'][0]
    machine = host.get('Gateway') or str(next(ipaddress.ip_network(stage.other_net).hosts()))
    own = run('ip', '-j', '-4', 'address').stdout
    addresses = [a['local'] for d in json.loads(own) for a in d['addr_info'] if a['scope'] == 'global']
    check.that(reaches('api', 8095) and reaches('auth-inside', 9000), 'the gate does not reach its services')
    for target in (('database', 5432), (database, 5432), (machine, 22), ('1.1.1.1', 53), ('1.1.1.1', 443), (stand['auth'].get(stage.other, {}).get('IPAddress', database), 9000)):
        check.that(not reaches(*target), f'the gate reaches {target}')
    for address in addresses[:6]:
        check.that(not reaches(address, 22) and not reaches(address, 8095), 'the gate reaches the machine')
    route = run('docker', 'exec', stage.gate, 'ip', 'route').stdout
    check.that('default' not in route, f'the gate has a way out: {route}')
    check.that(run('docker', 'exec', stage.gate, 'nslookup', '-timeout=2', 'example.com', check=False).returncode != 0, 'the gate asks a name server outside')
    failed = check.done('the gate reaches the server and the login, and no database, machine or internet')
    # From the tunnel program's place, in its network.
    visitor = stage.client
    answers = {}
    targets = [('gate', 8080), ('api', 8095), ('auth-inside', 9000), ('auth-server', 9000), (stand['api'][stage.stack_net]['IPAddress'], 8095), (stand['auth'][stage.stack_net]['IPAddress'], 9000),
               ('gate', 2019), ('gate', 443), ('gate', 80), (database, 5432), *[(a, 22) for a in addresses[:4]]]
    for target in targets:
        answers[target] = stage.ask([b'GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n'], sender=visitor, host=target[0], port=target[1])[0]
    for target, raw in answers.items():
        check.that(raw.startswith(b'HTTP') == (target == ('gate', 8080)), f'from the tunnel\'s place {target}: {raw[:60]}')
    # And from this machine, which stands for the ones at home.
    for name, network in info(stage.gate)['NetworkSettings']['Networks'].items():
        result = run('curl', '-s', '-m', '2', f'http://{network["IPAddress"]}:8080/healthz', check=False)
        check.that(result.returncode != 0, f'the machine reaches the gate through {name}')
    check.that(not info(stage.gate)['HostConfig']['PortBindings'], 'the gate has a published port')
    return failed | check.done('the tunnel program\'s place reaches only the gate, and nobody else reaches the gate')


def check_containers(stage, check):
    # Without a way out the tunnel program can only try; that is enough to see it.
    stage.compose('up', '-d', 'tunnel')
    items = {name: json.loads(run('docker', 'inspect', name).stdout)[0] for name in (stage.gate, stage.tunnel)}
    for name, item in items.items():
        host = item['HostConfig']
        check.that(host['ReadonlyRootfs'] and host['CapDrop'] == ['ALL'] and not host['CapAdd'] and 'no-new-privileges:true' in host['SecurityOpt'], f'{name}: rights')
        check.that(item['Config']['User'] == '65532:65532' and not host['Privileged'] and host['RestartPolicy']['Name'] == 'no', f'{name}: user or restart')
        check.that(host['Memory'] > 0 and host['MemorySwap'] == host['Memory'] and host['PidsLimit'] == 128 and not host['PortBindings'], f'{name}: limits or ports')
        check.that(all(m['Type'] == 'bind' and not m['RW'] for m in item['Mounts']), f'{name}: mounts {[m["Type"] for m in item["Mounts"]]}')
    check.that(items[stage.tunnel]['HostConfig']['LogConfig']['Type'] == 'none', 'the tunnel program\'s output is kept')
    status = run('docker', 'exec', stage.gate, 'cat', '/proc/1/status').stdout
    for line in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'):
        check.that(re.search(line + r':\s+0{16}\n', status), f'the gate has {line}')
    check.that(run('docker', 'exec', stage.gate, 'sh', '-c', 'touch /etc/caddy/x /data/x /config/x /tmp/x /usr/bin/caddy', check=False).returncode != 0
               and run('docker', 'exec', stage.gate, 'sh', '-c', 'for f in /etc/caddy/x /data/x /config/x /tmp/x; do if test -e $f; then exit 1; fi; done', check=False).returncode == 0, 'the gate can write')
    failed = check.done('both containers without rights, writable files or ports')
    # The tunnel program accepts its settings, and sends both names to the gate.
    def tunnel(*arguments):
        return run('docker', 'run', '--rm', '--name', f'{stage.prefix}-rule', '--network', 'none', '-v', f'{stage.folder}/tunnel.yml:/c.yml:ro',
                   'cloudflare/cloudflared:2026.12.2@' + re.search(r'cloudflared:\S+@(\S+)', stage.compose_file.read_text())[1], 'tunnel', '--config', '/c.yml', *arguments, check=False)
    check.that(tunnel('ingress', 'validate').returncode == 0, 'the tunnel\'s settings are not valid')
    for address, service in ((f'https://{HUB}/x', 'http://gate:8080'), (f'https://{AUTH}/x', 'http://gate:8080'), ('https://www.example.org/', 'http_status:404'), ('https://example.org/', 'http_status:404')):
        check.that(service in tunnel('ingress', 'rule', address).stdout, f'{address} does not lead to {service}')
    # A missing domain ends the start.
    for broken in ({'PUBLIC_DOMAIN': ''}, {'DOOR_SUBNET': ''}, {'TUNNEL_CREDENTIALS': ''}):
        check.that(stage.compose('config', environment=stage.environment | broken, check=False).returncode != 0, f'starts without {list(broken)[0]}')
    return failed | check.done('the tunnel\'s settings, and no start without the private ones')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', default='animus-gate-check')
    parser.add_argument('--range', default='10.233.0.0/16', help='a free private range for the test networks')
    parser.add_argument('--only', help='run only checks whose name contains this')
    parser.add_argument('--closed-file', type=Path, help='more addresses of the server that must be closed, one per line; {UUID} stands for an ID')
    options = parser.parse_args()
    if options.closed_file:
        more = [line.strip().replace('{UUID}', UUID) for line in options.closed_file.read_text().splitlines() if line.strip() and not line.startswith('#')]
        if not more or not all(re.fullmatch(r'/\S*', line) for line in more):
            parser.error('--closed-file needs one address per line, beginning with / and without spaces')
        CLOSED_HUB.extend(more)
        print(f'{len(more)} more closed addresses from {options.closed_file.name}')
    with tempfile.TemporaryDirectory(prefix='animus-gate-') as folder:
        stage, check, failed = Stage(options.prefix, options.range, Path(folder)), Check(), False
        try:
            stage.up()
            for step in (check_open, check_closed, check_sender, check_forged, check_tricks, check_sizes, check_reach, check_containers, check_logs,
                         check_token_address):  # Last: it makes the gate anew, and the log check needs everything before.
                if not options.only or options.only in step.__name__:
                    failed |= step(stage, check)
        finally:
            stage.down()
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
