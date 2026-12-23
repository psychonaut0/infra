#!/usr/bin/env python3
"""The owner's sign-in for the owner's commands, as root on ct-animus (backup/README.md, restore, step 8).

    python3 ops/owner-token.py sign-in --out /etc/animus-control/operations/owner.token
    python3 ops/owner-token.py end /etc/animus-control/operations/owner.token

`sign-in` prints an address for the owner's browser and waits for its answer. It fetches the
token from the login on this machine and writes only that. It never shows a token or code.
"""
import argparse
import base64
import hashlib
import hmac
import http.client
import http.server
import json
import os
from pathlib import Path
import secrets
import sys
import time
import urllib.parse

ENV = Path(__file__).resolve().parent.parent / '.env'
CLIENT = 'alkion-lan'
PORT = 43819  # registered at the login together with the path
BACK = f'http://127.0.0.1:{PORT}/callback'
WAIT = 300
USER = 65532
LOGIN_PORT = 9000


class Stop(Exception):
    """One sentence, never with a token or code in it."""


def settings():
    try:
        values = dict(line.split('=', 1) for line in ENV.read_text().splitlines() if '=' in line and not line.startswith('#'))
        return values['CT_IPV4'], values['LOGIN_FQDN']
    except (OSError, KeyError):
        raise Stop(f'{ENV} is missing or lacks CT_IPV4 or LOGIN_FQDN.') from None


def ask(path, form):
    """A form to the login on this machine, by the name it has at home."""
    address, name = settings()
    connection = http.client.HTTPConnection(address, LOGIN_PORT, timeout=20)
    try:
        connection.request('POST', path, urllib.parse.urlencode(form), {
            'Host': name, 'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
        response = connection.getresponse()
        return response.status, response.read(1 << 18)
    except (OSError, http.client.HTTPException):
        raise Stop("The login on this machine doesn't answer.") from None
    finally:
        connection.close()


def claims(token):
    """What a token says. The server checks its signature later; this one came from the login itself."""
    part = token.split('.')[1]
    return json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))


def wait_for_code(state, ready):
    """The code that the browser brings back with our state. Anything else is not for us."""
    found = {}

    class Answer(http.server.BaseHTTPRequestHandler):
        timeout = 5

        def do_GET(self):
            address = urllib.parse.urlsplit(self.path)
            values = urllib.parse.parse_qs(address.query)
            ours = address.path == '/callback' and hmac.compare_digest(values.get('state', [''])[0].encode(), state.encode())
            if ours:
                found.update(code=values.get('code', [''])[0])
            body = (b'Not for this program.' if not ours else b'Done. You can close this window.' if found['code']
                    else b'The sign-in was not finished.')
            self.send_response(200 if ours else 404)
            for name, value in (('Content-Type', 'text/plain'), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
                                ('Referrer-Policy', 'no-referrer'), ('Connection', 'close')):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            """The address holds the code, so nothing is logged."""

    class Server(http.server.HTTPServer):
        def handle_error(self, request, client_address):
            """A connection that broke; its details stay out of the output."""

    try:
        server = Server(('127.0.0.1', PORT), Answer)
    except OSError:
        raise Stop(f'Port {PORT} on this machine is in use. Is this program running twice?') from None
    with server:
        ready()
        end = time.monotonic() + WAIT
        while not found:
            server.timeout = end - time.monotonic()
            if server.timeout <= 0:
                raise Stop('Nobody signed in within five minutes. Start again.')
            server.handle_request()
    if not found['code']:
        raise Stop('The login refused the sign-in.')
    return found['code']


def sign_in(out):
    name = settings()[1]
    try:
        descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise Stop(f'{out} is there already. End it first: owner-token.py end {out}') from None
    except OSError:
        raise Stop(f"{out} can't be written.") from None
    done = False
    try:
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        address = f'http://{name}/application/o/authorize/?' + urllib.parse.urlencode({
            'response_type': 'code', 'client_id': CLIENT, 'redirect_uri': BACK, 'scope': 'openid profile', 'prompt': 'login',
            'state': state, 'nonce': nonce, 'code_challenge': challenge, 'code_challenge_method': 'S256'})
        code = wait_for_code(state, lambda: print(f'Open this in the prepared browser, within five minutes:\n\n{address}\n', flush=True))
        status, body = ask('/application/o/token/', {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': BACK,
                                                     'client_id': CLIENT, 'code_verifier': verifier})
        if status != 200:
            raise Stop(f"The login didn't give a token (HTTP {status}). Start again.")
        try:
            answer = json.loads(body)
            token, seconds = answer['access_token'], int(answer['expires_in'])
            access, person = claims(token), claims(answer['id_token'])
            fits = (hmac.compare_digest(str(person['nonce']), nonce) and access['sub'] == person['sub']
                    and all(given['iss'] == f'http://{name}/application/o/{CLIENT}/' and given['aud'] in (CLIENT, [CLIENT])
                            for given in (access, person)))
        except (ValueError, KeyError, IndexError, TypeError):
            fits = False
        if not fits:
            raise Stop("The login's answer doesn't belong to this sign-in. Start again.")
        os.write(descriptor, token.encode() + b'\n')
        os.fsync(descriptor)
        os.fchown(descriptor, USER, USER)
        done = True
        print(f'SIGNED IN. The token is in {out}, good for {seconds // 60} minutes. A command that gives rights takes it'
              ' only in the first five minutes after the code.')
    finally:
        os.close(descriptor)
        if not done:
            os.unlink(out)


def end(path):
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW)) as stream:
            token = stream.read(1 << 15).strip()
    except OSError:
        raise Stop(f'{path} is not there.') from None
    if token and len(token.split('.')) != 3:
        raise Stop(f'{path} holds no token. It was left alone.')
    try:
        status, _ = ask('/application/o/revoke/', {'token': token, 'token_type_hint': 'access_token', 'client_id': CLIENT})
    except Stop:
        status = None
    os.unlink(path)
    if status != 200:
        raise Stop("The file is deleted, but the login didn't end the token. It runs out by itself within ten minutes.")
    print('ENDED. The token is worth nothing now, and its file is deleted.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parts = parser.add_subparsers(dest='part', required=True)
    parts.add_parser('sign-in').add_argument('--out', type=Path, required=True, help='a new file')
    parts.add_parser('end').add_argument('file', type=Path)
    arguments = parser.parse_args(argv)
    try:
        if os.geteuid() != 0:
            raise Stop('Run this as root on the machine.')
        if arguments.part == 'sign-in':
            sign_in(arguments.out)
        else:
            end(arguments.file)
    except Stop as stop:
        print(f'STOPPED: {stop}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('STOPPED.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
