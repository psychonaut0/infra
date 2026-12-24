#!/usr/bin/env python3
"""The closed old addresses in the real home proxy: what hub.lan and auth.lan answer to
proxmoxmain and to everybody else, and that every other .lan name is untouched.

Runs the Caddyfile of this folder unchanged in Caddy, in a network of its own. The home
addresses exist only inside it: a second container carries the callers' and the upstreams'
addresses, and the proxy has a route to them through it. So the proxy sees a caller's real
address and sends to the real upstream addresses, and nothing can leave the computer.

Needs Docker, openssl and git, no root; under a minute. Creates containers and a network
named after --prefix and removes exactly those again.

    ./check_old_addresses.py [--before FILE] [--prefix name] [--subnet 10.233.202.0/28]

--before names an earlier Caddyfile (say `git show REV:stacks/ct-mgmt/Caddyfile > FILE`):
every answer of every other name must then be the same with both, and hub.lan and auth.lan
are shown as they were.
"""
import argparse
import http.client
import http.server
import json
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

HERE = Path(__file__).resolve().parent
CADDY = 'caddy:2.11.9-alpine'
PYTHON = 'python@sha256:9bbb8720ae0a24a6ca8dd678bfdf57818fe70caf54c52a53ec01d8db43405056'
PROXMOX = '192.168.3.2'
# The other node, a workstation, everything behind the Tailscale router, the server itself.
ELSEWHERE = ('192.168.3.3', '192.168.3.99', '192.168.3.1', '192.168.3.20')
HUB, LOGIN = ('192.168.3.20', 8095), ('192.168.3.20', 9000)


def sites(caddyfile):
    """{(scheme, name): the block's text}"""
    found = {}
    for match in re.finditer(r'^(http://)?([a-z0-9.-]+\.lan) \{\n(.*?)^\}', caddyfile, re.M | re.S):
        found['http' if match[1] else 'https', match[2]] = match[3]
    return found


def upstreams(caddyfile):
    """{(host, port): spoken with TLS}"""
    return {(host, int(port)): scheme == 'https' for scheme, host, port in
            re.findall(r'reverse_proxy (?:(https?)://)?([A-Za-z0-9.-]+):(\d+)', caddyfile)}


# --- Inside the second container: the upstreams and the callers --------------------------

def inside():
    """Reads one question per line: what to ask; answers with what came back and arrived."""
    plan = json.loads(Path('/check/plan.json').read_text())
    arrived = []

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def handle_one_request(self):
            self.raw_requestline = self.rfile.readline(65537)
            if not self.raw_requestline or not self.parse_request():
                self.close_connection = True
                return
            self.rfile.read(int(self.headers.get('Content-Length') or 0))
            address, port = self.connection.getsockname()[:2]
            path = self.raw_requestline.decode().split()[1]
            arrived.append([address, port, self.command, path, self.headers.get('Host'),
                            self.headers.get('CF-Connecting-IP')])
            self.send_response(200)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, *args):
            pass

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain('/check/upstream.pem', '/check/upstream.key')
    for port, tls in plan['ports']:
        server = http.server.ThreadingHTTPServer(('0.0.0.0', port), Handler)
        if tls:
            server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    unverified = ssl._create_unverified_context()

    def ask(scheme, host, source, method, path, headers):
        before = len(arrived)
        port = 443 if scheme == 'https' else 80
        connection = http.client.HTTPConnection(plan['edge'], port, timeout=10)
        sock = socket.create_connection((plan['edge'], port), timeout=10, source_address=(source, 0))
        if scheme == 'https':
            sock = unverified.wrap_socket(sock, server_hostname=host.lower().split(':')[0])
        connection.sock = sock
        connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in [('Host', host), *headers, ('Connection', 'close')]:
            connection.putheader(name, value)
        if method == 'POST':
            connection.putheader('Content-Length', '0')
        connection.endheaders()
        reply = connection.getresponse()
        reply.read()
        marks = {n.lower(): v for n, v in reply.getheaders() if n.lower().startswith('x-animus')}
        connection.close()
        return {'status': reply.status, 'marks': marks, 'arrived': arrived[before:]}

    for line in sys.stdin:
        try:
            answer = ask(*json.loads(line))
        except (OSError, http.client.HTTPException) as error:
            answer = {'error': type(error).__name__}
        print(json.dumps(answer), flush=True)


# --- The check ------------------------------------------------------------------------

def run(*command, check=True):
    result = subprocess.run(command, capture_output=True, text=True, timeout=180)
    if check and result.returncode != 0:
        raise SystemExit(f'{" ".join(command[:3])} failed: {result.stderr.strip()[-800:]}')
    return result.stdout.strip()


class Proxy:
    def __init__(self, prefix, subnet, folder, caddyfiles):
        self.folder = folder
        self.edge, self.home, self.other = f'{prefix}-edge', f'{prefix}-home', f'{prefix}-peers'
        self.network = prefix
        ports, names, addresses = {}, set(), {PROXMOX, *ELSEWHERE}
        for name, text in caddyfiles.items():
            (folder / name).write_text(text)
            for (host, port), tls in upstreams(text).items():
                ports[port] = tls
                (addresses if host[0].isdigit() else names).add(host)
        run('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=upstream',
            '-keyout', str(folder / 'upstream.key'), '-out', str(folder / 'upstream.pem'))
        (folder / 'binary').mkdir()
        (folder / 'binary' / 'a-file').write_text('a file')
        shutil.copy(__file__, folder / 'inside.py')
        for path in folder.iterdir():
            path.chmod(0o755 if path.is_dir() else 0o644)
        run('docker', 'network', 'create', '--internal', '--subnet', subnet, self.network)
        run('docker', 'run', '-d', '--name', self.home, '--network', self.network, '--cap-add', 'NET_ADMIN',
            CADDY, 'sleep', '3600')
        home = self.address(self.home)
        for address in sorted(addresses):
            run('docker', 'exec', self.home, 'ip', 'address', 'add', f'{address}/32', 'dev', 'eth0')
        hosts = [part for name in sorted(names) for part in ('--add-host', f'{name}:{home}')]
        run('docker', 'run', '-d', '--name', self.edge, '--network', self.network, '--cap-add', 'NET_ADMIN', *hosts,
            '-v', f'{folder}:/check:ro', '-v', f'{folder / "binary"}:/srv/infra-bin:ro', CADDY, 'sleep', '3600')
        run('docker', 'exec', self.edge, 'ip', 'route', 'add', '192.168.0.0/16', 'via', home)
        (folder / 'plan.json').write_text(json.dumps({'edge': self.address(self.edge), 'ports': sorted(ports.items())}))
        (folder / 'plan.json').chmod(0o644)
        self.asker = subprocess.Popen(
            ['docker', 'run', '-i', '--rm', '--name', self.other, '--network', f'container:{self.home}',
             '-v', f'{folder}:/check:ro', PYTHON, 'python', '-I', '/check/inside.py', '--inside'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.running = False

    def address(self, container):
        return run('docker', 'inspect', '-f', '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}', container)

    def load(self, name):
        adapt = ('--config', f'/check/{name}', '--adapter', 'caddyfile')
        if not self.running:
            run('docker', 'exec', '-d', self.edge, 'caddy', 'run', *adapt)
            self.running = True
        else:
            run('docker', 'exec', self.edge, 'caddy', 'reload', *adapt)
        for attempt in range(100):
            reply = self.ask('http', 'no-such-name', PROXMOX, 'GET', '/')
            if 'error' not in reply:
                return time.sleep(1)  # the certificates of the https names
            time.sleep(0.2)
        raise SystemExit('the proxy did not start')

    def ask(self, scheme, host, source, method, path, headers=()):
        self.asker.stdin.write(json.dumps([scheme, host, source, method, path, list(headers)]) + '\n')
        self.asker.stdin.flush()
        answer = self.asker.stdout.readline()
        if not answer:
            raise SystemExit('the asking container ended')
        return json.loads(answer)


def other_names(proxy, caddyfile):
    """Every answer of every name but hub.lan and auth.lan."""
    answers = {}
    forged = [('CF-Connecting-IP', '203.0.113.5'), ('X-Forwarded-For', PROXMOX)]
    for scheme, name in sorted(sites(caddyfile)):
        if name in ('hub.lan', 'auth.lan'):
            continue
        for source in (PROXMOX, ELSEWHERE[1]):
            for method, path, headers in (('GET', '/', ()), ('GET', '/healthz', ()), ('GET', '/a-file', forged),
                                          ('POST', '/api/x%2Fy?q=1&r=%20', ()), ('DELETE', '/v1/me', ())):
                answers[f'{scheme}://{name} {source} {method} {path}'] = \
                    proxy.ask(scheme, name, source, method, path, headers)
    return answers


HUB_CLOSED = [(m, p) for m, p in (
    ('GET', '/'), ('GET', '/v1/me'), ('GET', '/v1/system/info'), ('GET', '/v1/data-spaces/x'), ('GET', '/account'),
    ('GET', '/.well-known/alkion-sync'), ('GET', '/alkion-sync/v1/feed'), ('POST', '/alkion-sync/v1/push'),
    ('POST', '/oauth/token'), ('GET', '/oauth/authorize'), ('GET', '/openapi.json'), ('GET', '/healthz/'),
    ('GET', '/healthz?x=1'), ('GET', '/HEALTHZ'), ('GET', '//healthz'), ('GET', '/./healthz'), ('GET', '/%68ealthz'),
    ('GET', '/healthz/../v1/me'), ('GET', '/healthz/..%2fv1/me'), ('POST', '/healthz'), ('PUT', '/healthz'),
    ('DELETE', '/healthz'), ('OPTIONS', '/healthz'))]
EXECUTOR = '/api/v3/flows/executor/animus-lan-normal/'
SIGN_IN = [('GET', '/application/o/authorize/?client_id=alkion-lan&state=x'), ('POST', '/application/o/token/'),
           ('POST', '/application/o/revoke/'), ('GET', '/application/o/userinfo/'),
           ('GET', '/application/o/alkion-lan/.well-known/openid-configuration'),
           ('GET', '/application/o/alkion-lan/jwks/'), ('GET', '/if/flow/animus-lan-normal/?next=%2F'),
           ('GET', '/if/flow/animus-lan-authorization/'), ('GET', EXECUTOR + '?query='), ('POST', EXECUTOR),
           ('GET', '/api/v3/flows/executor/animus-lan-authorization/'), ('GET', '/flows/-/cancel/'),
           ('GET', '/static/dist/flow/FlowInterface.js')]
ADMIN = [('GET', '/if/admin/'), ('GET', '/api/v3/root/config/'), ('PATCH', '/api/v3/core/users/1/'),
         ('GET', '/if/flow/default-authentication-flow/'), ('GET', '/flows/-/default/invalidation/'),
         ('GET', '/ws/client/'), ('GET', '/static/dist/admin/x.css'), ('GET', '/media/x.png')]
NEVER = [('GET', '/if/user/'), ('GET', '/api/v3/core/tokens/'), ('POST', '/api/v3/core/users/1/set_password/'),
         ('GET', '/setup'), ('GET', '/if/flow/some-other-flow/'), ('GET', '/application/o/alkion-lan/end-session/x')]


def compare(proxy, before_text, after_text, check):
    before, before_hub = None, None
    if before_text:
        proxy.load('before')
        before = other_names(proxy, before_text)
        for source in (PROXMOX, ELSEWHERE[1]):
            reply = proxy.ask('http', 'auth.lan', source, *SIGN_IN[0])
            check(f'before: the sign-in from {source} reaches the login', reply['arrived'][0][:2] == list(LOGIN))
            reply = proxy.ask('http', 'auth.lan', source, *ADMIN[0])
            check(f'before: the admin page from {source}: {reply["status"]}',
                  reply['status'] == (200 if source == PROXMOX else 403))
        before_hub = proxy.ask('http', 'hub.lan', ELSEWHERE[1], 'GET', '/v1/me')
        check('before: hub.lan passes everything on', before_hub['arrived'][0][:2] == list(HUB))

    proxy.load('after')
    after = other_names(proxy, after_text)
    if before is not None:
        changed = sorted(key for key in before if before[key] != after.get(key))
        check(f'{len(after)} answers of the other names are the same as before', before == after, str(changed[:5]))
    names = sites(after_text)
    reached = 0
    for (scheme, name), block in sorted(names.items()):
        if name in ('hub.lan', 'auth.lan'):
            continue
        wanted = upstreams(block)
        for source in (PROXMOX, ELSEWHERE[1]):
            reply = after[f'{scheme}://{name} {source} GET /healthz']
            if wanted:
                (host, port), = wanted
                arrived = reply.get('arrived') or [[None, None]]
                assert reply.get('status') == 200 and arrived[0][1] == port \
                    and (not host[0].isdigit() or arrived[0][0] == host), f'{name}: {reply}'
                reached += 1
    check(f'every other name reaches its upstream ({reached} questions)', reached > 0)

    def closed(reply, mark):
        return reply.get('status') == 403 and reply['arrived'] == [] and mark in reply['marks']

    def through(reply, upstream, method, path, host):
        return reply.get('status') == 200 and reply['arrived'] == [[*upstream, method, path, host, None]]

    for source in (PROXMOX, *ELSEWHERE):
        for method in ('GET', 'HEAD'):
            reply = proxy.ask('http', 'hub.lan', source, method, '/healthz')
            check(f'hub.lan {method} /healthz from {source} reaches the server',
                  through(reply, HUB, method, '/healthz', 'hub.lan'), str(reply))
        wrong = [(m, p, r) for m, p in HUB_CLOSED for r in [proxy.ask('http', 'hub.lan', source, m, p)]
                 if not closed(r, 'x-animus-hub-edge')]
        check(f'hub.lan: {len(HUB_CLOSED)} other requests from {source} are refused by the proxy', not wrong,
              str(wrong[:3]))

    wrong = [(m, p, r) for m, p in SIGN_IN + ADMIN for r in [proxy.ask('http', 'auth.lan', PROXMOX, m, p)]
             if not through(r, LOGIN, m, p, 'auth.lan')]
    check(f'auth.lan: sign-in and admin part ({len(SIGN_IN + ADMIN)} requests) work from proxmoxmain', not wrong,
          str(wrong[:3]))
    wrong = [(m, p, r) for m, p in NEVER for r in [proxy.ask('http', 'auth.lan', PROXMOX, m, p)]
             if not closed(r, 'x-animus-auth-edge')]
    check('auth.lan: what was refused to proxmoxmain still is', not wrong, str(wrong[:3]))
    everything = SIGN_IN + ADMIN + NEVER + [('GET', '/'), ('HEAD', '/healthz')]
    claim = [('X-Forwarded-For', PROXMOX)]
    for source in ELSEWHERE:
        for headers, how in (((), ''), (claim, ', claiming to be proxmoxmain')):
            wrong = [(m, p, r) for m, p in everything
                     for r in [proxy.ask('http', 'auth.lan', source, m, p, headers)]
                     if not closed(r, 'x-animus-auth-edge')]
            check(f'auth.lan: all {len(everything)} requests from {source}{how} are refused', not wrong,
                  str(wrong[:3]))
    for scheme, host in (('http', 'AUTH.LAN'), ('http', 'auth.lan:80'), ('http', 'auth.lan.'), ('http', 'HUB.lan'),
                         ('http', 'hub.lan.')):
        for source in (PROXMOX, ELSEWHERE[1]):
            path = '/application/o/token/' if 'auth' in host.lower() else '/v1/me'
            reply = proxy.ask(scheme, host, source, 'POST', path)
            check(f'Host {host} from {source} reaches nothing', reply.get('arrived') == [], str(reply))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--before', type=Path, help='an earlier Caddyfile to compare with')
    parser.add_argument('--prefix', default='animus-proxy-check')
    parser.add_argument('--subnet', default='10.233.202.0/28')
    args = parser.parse_args()
    if args.inside:
        return inside()
    after = (HERE / 'Caddyfile').read_text()
    before = args.before.read_text() if args.before else None
    passed = 0

    def check(name, condition, detail=''):
        nonlocal passed
        if not condition:
            raise SystemExit(f'FAILED: {name} {detail}')
        passed += 1
        print(f'ok: {name}', flush=True)

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        folder.chmod(0o755)
        proxy = None
        try:
            proxy = Proxy(args.prefix, args.subnet, folder,
                          {'after': after} | ({'before': before} if before else {}))
            compare(proxy, before, after, check)
            print(f'passed: {passed} checks')
        finally:
            if proxy:
                proxy.asker.stdin.close()
            run('docker', 'rm', '-f', '-v', f'{args.prefix}-peers', f'{args.prefix}-edge', f'{args.prefix}-home',
                check=False)
            run('docker', 'network', 'rm', args.prefix, check=False)


if __name__ == '__main__':
    sys.exit(main())
