#!/usr/bin/env python3
"""The tunnel program's firewall rule with real packets. Run ONLY as
unshare --user --map-root-user --net python3 gate/check-tunnel-rule.py

Builds this machine, the tunnel program, the gate, another container, the home
network and the internet out of network namespaces. No packet leaves them.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('door', HERE / 'door.py')
door = importlib.util.module_from_spec(spec)
spec.loader.exec_module(door)

VALUES = {'OUT_SUBNET': '10.99.2.0/28', 'DOOR_SUBNET': '10.99.1.0/28', 'PUBLIC_DNS_IPV4': '9.9.9.9'}
MACHINE, HOME = '192.168.100.20', '192.168.100.1'
CLOUDFLARE, CLOUDFLARE_2 = '198.41.192.7', '198.41.200.13'
WORLD = [HOME, '192.168.100.12', '10.0.0.5', '172.16.0.9', '100.64.0.5', '169.254.169.254', '9.9.9.9', '8.8.8.8', '1.1.1.1', '104.16.1.1',
         '198.42.0.1', '198.41.127.9', CLOUDFLARE, CLOUDFLARE_2]
OWN = [MACHINE, '10.99.2.1', '172.30.0.1', 'fd00:1::20', 'fd00:2::1']
WORLD6 = ['fd00:1::1', '2606:4700:a0::1', '2620:fe::fe']
PORTS = (22, 53, 80, 443, 853, 7844, 8095, 9000)

LISTEN = r'''
import select, socket, sys
addresses, ports = sys.argv[1].split(","), [int(p) for p in sys.argv[2:]]
socks = []
for address in addresses:
    # One socket per address, so that a UDP answer comes from the one asked.
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    for port in ports:
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            s = socket.socket(family, kind); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((address, port))
            if kind == socket.SOCK_STREAM: s.listen(64)
            socks.append(s)
while True:
    for s in select.select(socks, [], [])[0]:
        if s.type == socket.SOCK_STREAM: s.accept()[0].close()
        else: d, a = s.recvfrom(99); s.sendto(d, a)
'''
PROBE = r'''
import json, socket, sys
from concurrent.futures import ThreadPoolExecutor
def reach(t):
    host, port, kind = t
    try:
        for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM if kind == "tcp" else socket.SOCK_DGRAM):
            with socket.socket(a[0], a[1]) as s:
                s.settimeout(0.4); s.connect(a[4])
                if kind == "udp": s.send(b"x"); s.recv(9)
                return True
    except OSError: return False
with ThreadPoolExecutor(96) as pool: print(json.dumps(list(pool.map(reach, json.load(sys.stdin)))))
'''

TALK = r'''
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(1); s.connect((sys.argv[1], 7844))
for line in sys.stdin:
    try: s.send(b"x"); s.recv(9); print("answered", flush=True)
    except OSError: print("silent", flush=True)
'''

def run(*args, check=True, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, **kwargs)
    if check and result.returncode:
        raise RuntimeError(f'{" ".join(args)}: {result.stderr.strip()}')
    return result


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def main():
    mapping = [line.split() for line in Path('/proc/self/uid_map').read_text().splitlines()]
    check(os.geteuid() == 0 and len(mapping) == 1 and mapping[0][0] == '0' and int(mapping[0][1]) > 0 and mapping[0][2] == '1',
          'requires disposable unprivileged user/network namespace, never host root')
    check([i['ifname'] for i in json.loads(run('ip', '-j', 'link').stdout)] == ['lo'], 'namespace is not empty')
    children = []

    def namespace():
        child = subprocess.Popen(['unshare', '--net', 'sleep', '300'])
        children.append(child)
        while os.readlink(f'/proc/{child.pid}/ns/net') == os.readlink('/proc/self/ns/net'):
            time.sleep(0.01)
        inside = ['nsenter', '-t', str(child.pid), '-n']
        run(*inside, 'ip', 'link', 'set', 'lo', 'up')
        return child.pid, inside

    def listen(inside, addresses, ports):
        children.append(subprocess.Popen([*inside, sys.executable, '-c', LISTEN, ','.join(addresses), *map(str, ports)]))

    def cable(number, bridge, other, name, addresses):
        """A container's network card on a bridge of this machine."""
        pid, inside = other
        run('ip', 'link', 'add', f'veth{number}', 'type', 'veth', 'peer', 'name', name, 'netns', str(pid))
        run('ip', 'link', 'set', f'veth{number}', 'master', bridge, 'up')
        for address in addresses:
            run(*inside, 'ip', 'address', 'add', address, 'dev', name, *(['nodad'] if ':' in address else []))
        run(*inside, 'ip', 'link', 'set', name, 'up')

    try:
        run('ip', 'link', 'set', 'lo', 'up')
        world, tunnel, gate, other = (namespace() for _ in range(4))
        run('ip', 'link', 'add', 'eth0', 'type', 'veth', 'peer', 'name', 'world', 'netns', str(world[0]))
        run('ip', 'address', 'add', MACHINE + '/24', 'dev', 'eth0')
        run('ip', 'address', 'add', 'fd00:1::20/64', 'dev', 'eth0', 'nodad')
        run('ip', 'link', 'set', 'eth0', 'up')
        run(*world[1], 'ip', 'link', 'set', 'world', 'up')
        for address in WORLD:
            run(*world[1], 'ip', 'address', 'add', address + ('/24' if address.startswith('192.168.100.') else '/32'), 'dev', 'world')
        for address in WORLD6:
            run(*world[1], 'ip', 'address', 'add', address + ('/64' if address.startswith('fd00') else '/128'), 'dev', 'world', 'nodad')
        run('ip', 'route', 'add', 'default', 'via', HOME)
        run('ip', '-6', 'route', 'add', 'default', 'via', 'fd00:1::1')
        # Names and rights as Docker makes them. br-animus-door has no address here.
        for bridge, address in (('br-animus-out', ['10.99.2.1/28', 'fd00:2::1/64']), ('br-animus-door', []), ('br-other', ['172.30.0.1/24'])):
            run('ip', 'link', 'add', bridge, 'type', 'bridge')
            run('ip', 'link', 'set', bridge, 'up')
            for a in address:
                run('ip', 'address', 'add', a, 'dev', bridge, *(['nodad'] if ':' in a else []))
        cable(1, 'br-animus-out', tunnel, 'eth1', ['10.99.2.2/28', 'fd00:2::2/64'])
        cable(2, 'br-animus-door', tunnel, 'eth0', ['10.99.1.3/28'])
        cable(3, 'br-animus-door', gate, 'eth0', ['10.99.1.2/28'])
        cable(4, 'br-other', other, 'eth0', ['172.30.0.2/24'])
        run(*tunnel[1], 'ip', 'route', 'add', 'default', 'via', '10.99.2.1')
        run(*tunnel[1], 'ip', '-6', 'route', 'add', 'default', 'via', 'fd00:2::1')
        run(*other[1], 'ip', 'route', 'add', 'default', 'via', '172.30.0.1')
        run(*world[1], 'ip', '-6', 'route', 'add', 'fd00:2::/64', 'via', 'fd00:1::20')
        Path('/proc/sys/net/ipv4/ip_forward').write_text('1')
        Path('/proc/sys/net/ipv6/conf/all/forwarding').write_text('1')
        # What Docker does with iptables: a published port, and a way out.
        def docker():
            run('iptables', '-t', 'nat', '-F')
            run('iptables', '-t', 'nat', '-A', 'PREROUTING', '-d', MACHINE, '-p', 'tcp', '--dport', '9000', '-j', 'DNAT', '--to-destination', '172.30.0.2:9000')
            run('iptables', '-t', 'nat', '-A', 'POSTROUTING', '-s', '10.99.2.0/28', '!', '-o', 'br-animus-out', '-j', 'MASQUERADE')
        docker()
        listen(world[1], WORLD + WORLD6, PORTS)
        listen(gate[1], ['10.99.1.2'], (22, 8080, 2019))
        listen(other[1], ['172.30.0.2'], (9000, 5432))
        listen([], OWN, (22, 53, 443, 7844, 8095))

        def reach(targets):
            result = run(*tunnel[1], sys.executable, '-c', PROBE, input=json.dumps(targets))
            return {tuple(t): ok for t, ok in zip(targets, json.loads(result.stdout))}

        allowed = [('9.9.9.9', 53, 'udp'), ('9.9.9.9', 53, 'tcp'), *[(c, 7844, k) for c in (CLOUDFLARE, CLOUDFLARE_2) for k in ('tcp', 'udp')],
                   ('10.99.1.2', 8080, 'tcp')]
        own = [(a, p, k) for a in OWN for p in (22, 53, 443, 7844, 8095) for k in ('tcp', 'udp')]
        containers = [(MACHINE, 9000, 'tcp'), ('172.30.0.2', 9000, 'tcp'), ('172.30.0.2', 5432, 'tcp')]
        outside = [(a, p, k) for a in WORLD + WORLD6 for p in PORTS for k in ('tcp', 'udp')]
        blocked = [t for t in own + containers + outside if t not in allowed]
        for _ in range(100):
            before = reach(allowed + blocked)
            if all(before.values()):
                break
            time.sleep(0.1)
        missing = [t for t, ok in before.items() if not ok]
        check(not missing, f'without the rule everything must be reachable, or blocking it proves nothing: {missing[:5]}')

        with tempfile.TemporaryDirectory(prefix='animus-tunnel-rule-') as directory:
            # The machine's own guard, as it runs there. It drops every IPv6 on eth0.
            guard_config = Path(directory) / 'config.json'
            guard_config.write_text(json.dumps(dict(interface='eth0', ct_ipv4=MACHINE, proxy_ipv4='192.168.100.12', backup_ipv4='192.168.100.13',
                                                    admin_cidr='192.168.100.10/32')))
            guard_config.chmod(0o600)
            def guard(action):
                return run(sys.executable, str(HERE.parent / 'network' / 'ingress-guard.py'), action, '--config', str(guard_config),
                           '--receipt', str(Path(directory) / 'receipt.json'), check=False).returncode == 0
            check(door.live_rule() is None, 'the rule is there before it was loaded')
            table = door.load_rule(VALUES)

            def holds(when):
                after = reach(allowed + blocked)
                wrong = [t for t, ok in after.items() if ok != (t in allowed)]
                check(not wrong, f'{when}: wrong for {len(wrong)}: {wrong[:6]}')
            holds('with the rule')
            check(guard('apply') and guard('verify'), 'the guard refuses the new bridges or the foreign table')
            check(door.live_rule() == table, 'the guard changed the rule')
            holds('with the guard as well')
            # Docker writes its own tables anew; the guard is loaded again; so is the rule.
            docker()
            check(door.live_rule() == table and guard('verify'), 'a new Docker table changed the rule or the guard')
            check(guard('apply') and door.live_rule() == table, 'loading the guard changed the rule')
            check(door.load_rule(VALUES) == table and guard('verify'), 'loading the rule again changed it or the guard')
            holds('after everything was loaded again')
            # close: also a connection that exists goes silent, in both directions.
            old = subprocess.Popen([*tunnel[1], sys.executable, '-c', TALK, CLOUDFLARE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            children.append(old)
            def talk():
                old.stdin.write('x\n')
                old.stdin.flush()
                return old.stdout.readline().strip()
            check(talk() == 'answered', 'no connection before closing')
            check(door.is_shut(door.shut_rule()) and guard('verify'), 'closing failed or changed the guard')
            check(talk() == 'silent', 'an existing connection survives closing')
            after = reach(allowed + blocked)
            left = [t for t, ok in after.items() if ok and t != ('10.99.1.2', 8080, 'tcp')]
            check(not left, f'after closing still reachable: {left[:6]}')
            run('ping', '-c', '1', '-W', '1', '10.99.2.2', check=False)
            check('packets 0 ' not in run('nft', 'list', 'chain', 'inet', door.TABLE, 'shut_to').stdout, 'something still goes to the tunnel program after closing')
            try:
                door.load_rule(VALUES)
                check(False, 'a closed door was opened by the unit')
            except door.Refused:
                pass
            check(door.replace_table(door.rule(VALUES)) == table, 'opening again gives another rule')
            holds('opened again')
            # A rule the kernel refuses must leave the old one in place.
            try:
                door.load_rule({**VALUES, 'PUBLIC_DNS_IPV4': 'nonsense'})
            except door.Refused:
                pass
            else:
                raise RuntimeError('a broken rule was accepted')
            check(door.live_rule() == table, 'a broken rule took the old one away')
            # Any change is seen.
            run('nft', 'insert', 'rule', 'inet', door.TABLE, 'out', 'ip', 'daddr', '10.0.0.5', 'accept')
            check(door.live_rule() != table, 'a changed rule was not seen')
            check(door.load_rule(VALUES) == table, 'the rule did not come back')
            # The other container and the machine are not touched by the rule.
            check(run(*other[1], sys.executable, '-c', PROBE, input=json.dumps([[MACHINE, 22, 'tcp']])).stdout.strip() == '[true]',
                  'the rule hits another container')
            run('nft', 'flush', 'ruleset')
            check(door.live_rule() is None, 'a removed rule was not seen')
        print(f'PASS: {len(allowed)} ways open, {len(blocked)} blocked (home, this machine, containers, other internet, IPv6); '
              'next to the guard, across new Docker tables, unchanged by a refused one, any change seen; '
              'closing cuts existing connections too')
        print('LIMIT: simulated Docker; the real container, its real bridges and systemd are checked on the machine')
    finally:
        for child in reversed(children):
            child.terminate()
        for child in children:
            child.wait(timeout=5)


if __name__ == '__main__':
    main()
