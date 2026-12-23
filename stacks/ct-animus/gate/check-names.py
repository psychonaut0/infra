#!/usr/bin/env python3
"""A container's name is answered by Docker or not at all, never from outside.

Takes the name settings of the real Compose files, and puts a name server that
answers everything where the containers would ask. Needs Docker, no root.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
PYTHON = 'python@sha256:9bbb8720ae0a24a6ca8dd678bfdf57818fe70caf54c52a53ec01d8db43405056'
FAKE = '198.51.100.66'

SERVER = r'''
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("0.0.0.0", 53))
while True:
    q, who = s.recvfrom(999); labels = []; i = 12
    while q[i]: labels.append(q[i+1:i+1+q[i]].decode()); i += q[i] + 1
    print(".".join(labels), flush=True)
    a = b"\xc0\x0c\0\1\0\1\0\0\0\1\0\4" + socket.inet_aton("198.51.100.66") if q[i+1:i+3] == b"\0\1" else b""
    s.sendto(q[:2] + b"\x81\x80\0\1" + (b"\0\1" if a else b"\0\0") + b"\0\0\0\0" + q[12:i+5] + a, who)
'''
# Asks as programs do (with the search list) and as one raw question to Docker.
CLIENT = r'''
import json, socket, sys
def system(name):
    try: return sorted({a[4][0] for a in socket.getaddrinfo(name, 80, socket.AF_INET)})
    except OSError: return []
def raw(name):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(6)
    q = b"\x12\x34\1\0\0\1\0\0\0\0\0\0" + b"".join(bytes([len(l)]) + l.encode() for l in name.rstrip(".").split(".")) + b"\0\0\1\0\1"
    s.sendto(q, ("127.0.0.11", 53))
    try: d = s.recv(999)
    except OSError: return []
    return [socket.inet_ntoa(d[-4:])] if d[6:8] != b"\0\0" else []
print(json.dumps({n: [system(n), system(n + "."), raw(n)] for n in sys.argv[1:]}))
'''


def run(*arguments, check=True, **options):
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=120, **options)
    if check and result.returncode:
        raise RuntimeError(f'{" ".join(arguments[:4])}: {result.stderr.strip()[-400:]}')
    return result.stdout


def service_settings(file, service):
    """dns_search and dns_opt as Compose reads them, with a value for every setting."""
    text = file.read_text()
    environment = {k: os.environ[k] for k in ('PATH', 'HOME') if k in os.environ} | {'COMPOSE_DISABLE_ENV_FILE': '1'}
    for name in re.findall(r'\$\{([A-Z_0-9]+)', text):
        environment[name] = '10.99.0.0/28' if 'SUBNET' in name else '192.0.2.1' if 'IPV4' in name else 'x'
    config = json.loads(run('docker', 'compose', '-f', '-', '--profile', '*', '--project-directory', str(file.parent), 'config', '--format', 'json',
                            '--no-env-resolution', env=environment, input=text))
    found = config['services'][service]
    return {'dns': found.get('dns'), 'dns_search': found.get('dns_search'), 'dns_opt': found.get('dns_opt')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', default='animus-names-check')
    parser.add_argument('--range', default='10.233.128.0/17', help='a free private range for the test networks')
    options = parser.parse_args()
    p, bad, good = options.prefix, [], 0
    nets = [str(next(iter(n.subnets(new_prefix=28)))) for n, _ in zip(ipaddress.ip_network(options.range).subnets(new_prefix=24), range(4))]
    names = {'database': f'{p}-database', 'gate': f'{p}-gate', 'door': f'{p}-door', 'routed': f'{p}-routed'}
    stack, door = HERE.parent / 'docker-compose.yml', HERE / 'docker-compose.yml'
    # Who asks, from which networks, for which stopped name, and which names must keep working.
    askers = [('api', stack, ['routed', 'database', 'gate'], 'auth-inside', ['app-postgres']),
              ('migrate', stack, ['routed', 'database', 'gate'], 'auth-inside', ['app-postgres']),
              ('gate', door, ['gate', 'door'], 'auth-inside', ['api']),
              ('gate', door, ['gate', 'door'], 'api', ['auth-inside']),
              ('tunnel', door, ['routed', 'door'], 'gate', [])]
    targets = {'app-postgres': 'database', 'auth-inside': 'gate', 'api': 'gate', 'gate': 'door'}
    settings = [service_settings(file, service) for service, file, *_ in askers]
    made = []

    def container(name, networks, *arguments, alias=None, more=()):
        made.append(name)
        run('docker', 'create', '--name', name, '--network', names[networks[0]], *(['--network-alias', alias] if alias else []), *more, PYTHON, *arguments)
        for network in networks[1:]:
            run('docker', 'network', 'connect', names[network], name)
        run('docker', 'start', name)

    def ask(asker, setting, name_server, names_asked):
        """Answers, and what the name server outside was asked."""
        flags = [f'--dns={name_server}'] + [f'--dns-search={s}' for s in setting['dns_search'] or []] + [f'--dns-opt={o}' for o in setting['dns_opt'] or []]
        before = len(run('docker', 'logs', f'{p}-outside').splitlines())
        name = f'{p}-asker'
        container(name, asker[2], 'sleep', '300', more=flags)
        answers = json.loads(run('docker', 'exec', name, 'python', '-c', CLIENT, *names_asked))
        run('docker', 'rm', '-f', name)
        return answers, run('docker', 'logs', f'{p}-outside').splitlines()[before:]

    def that(ok, text):
        nonlocal good
        good += bool(ok)
        if not ok:
            bad.append(text)

    try:
        for (key, name), net in zip(names.items(), nets):
            run('docker', 'network', 'create', '--subnet', net, *(['--internal'] if key != 'routed' else []), name)
        container(f'{p}-outside', ['routed', 'gate', 'door'], 'python', '-c', SERVER)
        outside = json.loads(run('docker', 'inspect', f'{p}-outside'))[0]['NetworkSettings']['Networks']
        for target, network in targets.items():
            container(f'{p}-{target}', [network], 'sleep', '600', alias=target)
        address = {t: json.loads(run('docker', 'inspect', f'{p}-{t}'))[0]['NetworkSettings']['Networks'][names[n]]['IPAddress'] for t, n in targets.items()}
        for asker, setting in zip(askers, settings):
            service, _, networks, target, others = asker
            server = outside[names[networks[0]]]['IPAddress']
            that(setting['dns_search'] == ['.'] and setting['dns_opt'] == ['ndots:1'], f'{service}: {setting}')
            for state in ('present', 'missing'):
                if state == 'missing':
                    run('docker', 'stop', '--time', '1', f'{p}-{target}')
                answers, asked = ask(asker, setting, server, [target, *others])
                wanted = [address[target]] if state == 'present' else []
                that(answers[target] == [wanted] * 3, f'{service} asks for the {state} {target}: {answers[target]}')
                for other in others:
                    that(answers[other] == [[address[other]]] * 3, f'{service} asks for {other} while {target} is {state}: {answers[other]}')
                that(not asked, f'{service}: outside was asked for {asked}')
            if service in ('api', 'tunnel'):
                # Each line alone, or none: the test must see the leak, or it proves nothing.
                for weaker in ({**setting, 'dns_opt': None}, {**setting, 'dns_search': ['main.example']}, {**setting, 'dns_search': None, 'dns_opt': None}):
                    answers, asked = ask(asker, weaker, server, [target])
                    that(asked and [FAKE] in answers[target], f'{service}: no leak seen with {weaker}')
            run('docker', 'start', f'{p}-{target}')
        # The gate has no name server at all. As configured, nothing leaves.
        gate_setting = settings[2]
        that(gate_setting['dns'] == ['127.0.0.1'], f'the gate has a name server: {gate_setting}')
        answers, asked = ask(askers[2], gate_setting, gate_setting['dns'][0], ['api', 'auth-inside', 'www.example.com'])
        that(answers['www.example.com'] == [[]] * 3 and answers['api'] == [[address['api']]] * 3 and not asked, f'the gate: {answers}, {asked}')
    finally:
        for name in reversed(made):
            run('docker', 'rm', '-f', name, check=False)
        for name in names.values():
            run('docker', 'network', 'rm', name, check=False)
    print(f'{"FAIL" if bad else "PASS"}: container names are answered by Docker or not at all: {good} hold, {len(bad)} do not')
    for text in bad:
        print('   ', text)
    raise SystemExit(1 if bad else 0)


if __name__ == '__main__':
    main()
