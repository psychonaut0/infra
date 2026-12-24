#!/usr/bin/env python3
"""The door between the internet and this machine: open, close, status.

open and close hold across restarts. run and stop belong to animus-door.service.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
STACK = Path('/opt/stacks/ct-animus')
RUNTIME = Path('/run/animus-door')
UNIT = 'animus-door.service'
PROJECT = 'ct-animus-gate'
TABLE = 'animus_tunnel'
# What the tunnel program may reach outside: Cloudflare's published range that
# holds the tunnel servers, on the tunnel port, and one public name server.
CLOUDFLARE = '198.41.128.0/17'
CLOUDFLARE_PORT = 7844
HOME = [ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')]
NETWORKS = {'gate': {'ct-animus_gate', f'{PROJECT}_door'}, 'tunnel': {f'{PROJECT}_door', f'{PROJECT}_out'}}
BRIDGES = {f'{PROJECT}_door': 'br-animus-door', f'{PROJECT}_out': 'br-animus-out'}
CONTAINER_USER = 65532


class Refused(Exception):
    """A reason in plain words. It never holds a setting's value."""


ERRORS = (Refused, OSError, ValueError, subprocess.SubprocessError)


def need(ok, reason):
    if not ok:
        raise Refused(reason)


def private_file(path, owner):
    need(path.is_file() and not path.is_symlink(), f'{path.name} is missing or no plain file')
    status = path.stat()
    need(status.st_mode & 0o177 == 0, f'{path.name} must have mode 0600')
    need(owner is None or status.st_uid == owner, f'{path.name} must belong to user {owner}')


def pairs(path):
    result = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith('#'):
            key, separator, value = line.partition('=')
            need(separator and key not in result, f'{path.name} has a broken or doubled line')
            result[key] = value
    return result


def settings(stack=STACK, *, owners=True):
    """The private settings, or a refusal. owners=False is for the tests."""
    path = stack / 'secrets' / 'gate.env'
    private_file(path, 0 if owners else None)
    values = pairs(path)
    values.setdefault('LOGIN_TOKEN_ADDRESS', 'open')  # The only one that may be missing.
    need(set(values) == {'PUBLIC_DOMAIN', 'DOOR_SUBNET', 'OUT_SUBNET', 'PUBLIC_DNS_IPV4', 'LOGIN_TOKEN_ADDRESS'},
         'gate.env must have exactly the settings of gate.env.example')
    need(values['LOGIN_TOKEN_ADDRESS'] in ('open', 'closed'), 'LOGIN_TOKEN_ADDRESS must be open or closed')
    domain = values['PUBLIC_DOMAIN']
    need(len(domain) <= 200 and re.fullmatch(r'([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', domain)
         and not domain.startswith(('hub.', 'auth.')) and not domain.endswith(('.lan', '.local', '.internal')),
         'PUBLIC_DOMAIN must be the public domain, without hub. or auth.')
    ranges = []
    for key in ('DOOR_SUBNET', 'OUT_SUBNET'):
        try:
            network = ipaddress.IPv4Network(values[key])
        except ValueError:
            raise Refused(f'{key} must be an IPv4 range') from None
        need(str(network) == values[key] and 24 <= network.prefixlen <= 29
             and any(network.subnet_of(home) for home in HOME), f'{key} must be a private range of /24 to /29')
        ranges.append(network)
    need(not ranges[0].overlaps(ranges[1]), 'DOOR_SUBNET and OUT_SUBNET must differ')
    try:
        resolver = ipaddress.IPv4Address(values['PUBLIC_DNS_IPV4'])
    except ValueError:
        raise Refused('PUBLIC_DNS_IPV4 must be an IPv4 address') from None
    need(resolver.is_global and not resolver.is_multicast, 'PUBLIC_DNS_IPV4 must be a public address')
    # The stack may already know the public name. Two different ones are a mistake.
    stack_env = stack / '.env'
    known = pairs(stack_env) if stack_env.is_file() else {}
    for key, expected in (('HUB_PUBLIC_ORIGIN', f'https://hub.{domain}'),
                          ('ACCOUNT_RETURN_ADDRESS', f'https://hub.{domain}/account/callback')):
        need(known.get(key, expected) == expected, f'PUBLIC_DOMAIN and {key} of the stack disagree')
    credentials = stack / 'secrets' / 'tunnel-credentials.json'
    private_file(credentials, CONTAINER_USER if owners else None)
    try:
        document = json.loads(credentials.read_text())
        tunnel = document['TunnelID']
        good = str(uuid.UUID(tunnel)) == tunnel and document['AccountTag'] and document['TunnelSecret']
    except (ValueError, KeyError, TypeError, AttributeError):
        good = False
    need(good, 'tunnel-credentials.json is not the credentials file of a tunnel')
    return {**values, 'TUNNEL_ID': tunnel, 'TUNNEL_CREDENTIALS': str(credentials)}


def command(arguments, *, check=True, timeout=60, **options):
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=timeout, **options)
    if check and result.returncode != 0:
        last = (result.stderr.strip().splitlines() or ['no reason given'])[-1]
        raise Refused(f'{" ".join(arguments[:2])} failed: {last[:300]}')
    return result


# --- the firewall rule -------------------------------------------------------

def rule(values):
    """A table of its own. Priority -160: before the machine's guard (-150) and
    before Docker's address translation (-100), so a published port of this
    machine is still seen under the address the program asked for."""
    return f'''table inet {TABLE} {{
  chain prerouting {{
    type filter hook prerouting priority -160; policy accept;
    iifname "br-animus-out" jump out
    iifname "br-animus-door" jump door
  }}
  chain out {{
    ip saddr {values['OUT_SUBNET']} ip daddr {values['PUBLIC_DNS_IPV4']} udp dport 53 counter accept
    ip saddr {values['OUT_SUBNET']} ip daddr {values['PUBLIC_DNS_IPV4']} tcp dport 53 counter accept
    ip saddr {values['OUT_SUBNET']} ip daddr {CLOUDFLARE} udp dport {CLOUDFLARE_PORT} counter accept
    ip saddr {values['OUT_SUBNET']} ip daddr {CLOUDFLARE} tcp dport {CLOUDFLARE_PORT} counter accept
    counter drop
  }}
  chain door {{
    ip saddr {values['DOOR_SUBNET']} ip daddr {values['DOOR_SUBNET']} counter accept
    counter drop
  }}
}}
'''


def live_rule():
    """The table as the kernel has it, without counters and handles."""
    def clean(value):
        if isinstance(value, dict):
            return {k: ({} if k == 'counter' else clean(v)) for k, v in value.items() if k != 'handle'}
        return [clean(v) for v in value] if isinstance(value, list) else value
    result = command(['nft', '-j', 'list', 'table', 'inet', TABLE], check=False)
    if result.returncode != 0:
        return None
    return [clean(item) for item in json.loads(result.stdout)['nftables'] if 'metainfo' not in item]


def replace_table(text):
    # One transaction: the old table, if there is one, goes only if the new one
    # is accepted.
    command(['nft', '-f', '-'], input=f'add table inet {TABLE}\ndelete table inet {TABLE}\n' + text, timeout=20)
    table = live_rule()
    need(table, 'the firewall rule is not in place')
    return table


def load_rule(values):
    need(not is_shut(live_rule()), 'the door was closed by hand; door.py open opens it')
    return replace_table(rule(values))


def shut_rule():
    """In place of the rule: nothing goes to or from the tunnel program any more.
    Needs no settings and no Docker, and also cuts connections that exist. While
    it is there, run() starts nothing; only open_door() takes it away."""
    return replace_table(f'''table inet {TABLE} {{
  chain shut_from {{
    type filter hook prerouting priority -160; policy accept;
    iifname {{ "br-animus-out", "br-animus-door" }} counter drop
  }}
  chain shut_to {{
    type filter hook postrouting priority -160; policy accept;
    oifname {{ "br-animus-out", "br-animus-door" }} counter drop
  }}
}}
''')


def is_shut(table):
    return any(item.get('chain', {}).get('name') == 'shut_from' for item in table or [])


# --- the containers ----------------------------------------------------------

def container_ids(*, running=False):
    """What `docker ps` lists. Whether something is there or runs is asked here:
    a failing `docker inspect` must not look like "none"."""
    return command(['docker', 'ps', '-q' if running else '-aq', '--no-trunc', '--filter',
                    f'label=com.docker.compose.project={PROJECT}'], timeout=20).stdout.split()


def containers():
    ids = container_ids()
    if not ids:
        return {}
    # One of them may vanish in between; what is left still counts.
    found = json.loads(command(['docker', 'inspect', *ids], check=False, timeout=20).stdout or '[]')
    return {item['Id']: item for item in found}


def start(values):
    template = (HERE / 'tunnel.yml').read_text()
    RUNTIME.mkdir(mode=0o711, parents=True, exist_ok=True)
    RUNTIME.chmod(0o711)
    file = RUNTIME / 'tunnel.yml'
    file.unlink(missing_ok=True)
    descriptor = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
    with os.fdopen(descriptor, 'w') as output:
        output.write(template.replace('@TUNNEL_ID@', values['TUNNEL_ID']).replace('@PUBLIC_DOMAIN@', values['PUBLIC_DOMAIN']))
        if os.geteuid() == 0:
            os.fchown(output.fileno(), CONTAINER_USER, CONTAINER_USER)
    environment = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG') if key in os.environ}
    environment |= {**values, 'TUNNEL_SETTINGS': str(file), 'COMPOSE_DISABLE_ENV_FILE': '1'}
    command(['docker', 'compose', '--project-directory', str(HERE), '-f', str(HERE / 'docker-compose.yml'),
             'up', '-d', '--force-recreate', '--remove-orphans'], env=environment, timeout=150)


def stop():
    """By label, so it also works with broken settings. Removed containers can't
    be started by accident."""
    ids = container_ids()
    if ids:
        try:
            command(['docker', 'stop', '--time', '5', *ids], check=False, timeout=20)
        except subprocess.TimeoutExpired:
            pass  # Removing by force comes next.
        command(['docker', 'rm', '--force', *ids], check=False, timeout=30)
    need(not container_ids(), 'the containers are still there')


def wrong_containers():
    """What is wrong with the running containers, or None."""
    services = {}
    for item in containers().values():
        services.setdefault(item['Config']['Labels'].get('com.docker.compose.service'), []).append(item)
    if set(services) != set(NETWORKS) or any(len(items) != 1 for items in services.values()):
        return 'not exactly one gate and one tunnel program'
    for name, (item,) in services.items():
        if not item['State']['Running']:
            return f'{name} does not run'
        if set(item['NetworkSettings']['Networks']) != NETWORKS[name]:
            return f'{name} is in other networks than planned'
    return None


def wrong_bridges():
    """The rule hangs on these names."""
    for network, bridge in BRIDGES.items():
        options = json.loads(command(['docker', 'network', 'inspect', network]).stdout)[0]['Options'] or {}
        if options.get('com.docker.network.bridge.name') != bridge:
            return f'network {network} has no bridge {bridge}'
    return None


def connected():
    """Whether the tunnel program has a connection to Cloudflare."""
    for identifier, item in containers().items():
        if item['Config']['Labels'].get('com.docker.compose.service') == 'tunnel':
            return command(['docker', 'exec', identifier, 'cloudflared', 'tunnel', '--metrics', '127.0.0.1:20241', 'ready'],
                           check=False, timeout=15).returncode == 0
    return False


# --- what the unit does ------------------------------------------------------

def ready():
    address = os.environ.get('NOTIFY_SOCKET')
    if address:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            notify.connect('\0' + address[1:] if address[0] == '@' else address)
            notify.sendall(b'READY=1')


def run():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    values = settings()
    stop()
    table = load_rule(values)
    start(values)
    need(wrong_bridges() is None, wrong_bridges())
    time.sleep(3)  # A program that can't start is gone by now.
    announced = False
    while True:
        if live_rule() != table:
            load_rule(values)  # At once; taking everything down takes seconds.
            raise Refused('the firewall rule was changed or removed')
        reason = wrong_containers()
        need(reason is None, reason)
        if not announced:
            ready()
            print('The door is open.', flush=True)
            announced = True
        time.sleep(10)


# --- what the owner does -----------------------------------------------------

def unit(question):
    return command(['systemctl', question, UNIT], check=False, timeout=20).stdout.strip()


def status():
    """One line, and an exit code: 0 open, 3 closed, 1 neither."""
    enabled = unit('is-enabled') == 'enabled'
    state = unit('is-active')
    if state == 'activating':
        return 1, 'NOT OPEN YET: starting, or trying again after a failure. See: journalctl -u ' + UNIT
    active = state == 'active'
    try:
        running = container_ids(running=True)
        unknown = set(running) - set(containers()) if running else None
    except ERRORS as error:
        return 1, f'NOT KNOWN whether the door is open: Docker does not answer ({reason_of(error)}).'
    if unknown:
        return 1, 'NOT KNOWN whether the door is as planned: containers run, but Docker cannot describe them.'
    if not running and not active:
        if not enabled:
            return 3, 'CLOSED. It stays closed after a restart.'
        return 1, 'CLOSED at the moment, but not for good: the unit is on and keeps trying.'
    table = live_rule()
    reason = ('the firewall rule is missing' if table is None else 'the firewall blocks everything' if is_shut(table) else None) \
        or wrong_containers()
    if reason or not active:
        return 1, f'WRONG: {reason or "the containers run without the unit"}. Close the door.'
    if not connected():
        return 1, 'OPEN here, but the tunnel program has no connection to Cloudflare.'
    after = 'It opens again after a restart.' if enabled else 'It will be closed after a restart.'
    return 0, f'OPEN, connected to Cloudflare. {after}'


def open_door():
    values = settings()
    if is_shut(live_rule()):
        replace_table(rule(values))
    command(['systemctl', 'enable', UNIT])
    try:
        # restart, not start: an open door takes changed settings along.
        command(['systemctl', 'restart', UNIT], check=False, timeout=240)
    except subprocess.TimeoutExpired:
        pass
    # A failed first start isn't the end: the unit is on and tries again.
    for _ in range(30):  # The first connection takes some seconds.
        code, line = status()
        if code == 0:
            break
        time.sleep(2)
    print(line)
    if code != 0:
        print('The unit is on and keeps trying. To stop it: door.py close')
    return code


def reason_of(error):
    return str(error) if isinstance(error, Refused) else type(error).__name__


def left_processes():
    """Gate or tunnel programs of any container, found without Docker."""
    names = set()
    for file in Path('/proc').glob('[0-9]*/comm'):
        try:
            names.add(file.read_text().strip())
        except OSError:
            pass  # Gone in the meantime.
    return names & {'caddy', 'cloudflared'}


def not_closed():
    """Everything that speaks against "closed, also after a restart"."""
    reasons = []

    def ask(question, good, text):
        try:
            state = unit(question)
        except (OSError, subprocess.SubprocessError) as error:
            state = reason_of(error)
        if state not in good:
            reasons.append(f'{text} ({state or "no answer"})')
    ask('is-enabled', ('disabled', 'masked', 'not-found'), 'the unit may start after a restart')
    ask('is-active', ('inactive', 'failed', 'unknown'), 'the unit may still run')
    try:
        if container_ids():
            reasons.append('a container is still there')
    except ERRORS as error:
        left = left_processes()
        reasons.append(f'Docker does not answer ({reason_of(error)}), and '
                       + (f'still running: {", ".join(sorted(left))}' if left else 'no gate or tunnel program was seen running'))
    return reasons


def close_door():
    """Every step on its own: whatever fails or hangs, the next one is done."""
    failed = []
    for name, step in (('blocking the tunnel in the firewall', shut_rule),
                       ('switching the unit off', lambda: command(['systemctl', 'disable', UNIT], timeout=30)),
                       ('stopping the unit', lambda: command(['systemctl', 'stop', UNIT], timeout=90)),
                       ('removing the containers', stop)):
        try:
            step()
        except ERRORS as error:
            failed.append(f'{name}: {reason_of(error)}')
    try:
        # Once more: the unit may have been in the middle of a start.
        shut = is_shut(live_rule()) or is_shut(shut_rule())
    except ERRORS:
        shut = False
    reasons = not_closed()
    if reasons:
        print('NOT CONFIRMED CLOSED: ' + '; '.join(reasons) + '.')
        if shut:
            print('But the firewall blocks the tunnel program completely, until the next restart.')
    else:
        print('CLOSED. It stays closed after a restart.')
    for line in failed:
        print(f'Failed on the way: {line}')
    return 1 if reasons else 0


def check():
    print(f"The settings are complete. The login's token address: {settings()['LOGIN_TOKEN_ADDRESS']}.")


def show_status():
    code, line = status()
    print(line)
    return code


ACTIONS = {
    'open': (open_door, 'open the door, also after restarts'),
    'close': (close_door, 'close it, also after restarts'),
    'status': (show_status, 'one line: open or closed'),
    'check': (check, 'look at the settings, change nothing'),
    'run': (run, 'for the unit'),
    'stop': (stop, 'for the unit'),
}

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    for name, (_, text) in ACTIONS.items():
        actions.add_parser(name, help=text)
    chosen = parser.parse_args().action
    try:
        if os.geteuid() != 0:
            raise Refused('only root can do this')
        raise SystemExit(ACTIONS[chosen][0]())
    except ERRORS as error:
        print(f'REFUSED: {reason_of(error)}', file=sys.stderr)
        raise SystemExit(1)
