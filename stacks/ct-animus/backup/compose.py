#!/usr/bin/env python3
"""Supported operator launcher: refuse durable holds and validate external control."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True

from bundle import external_control, need
import lifecycle

STACK = Path('/opt/stacks/ct-animus')
CONTROL = Path('/etc/animus-control/recovery.env')
HOLD = Path('/var/lib/animus-backup/capture-hold.json')
# After a power cut everything in the house starts at once. The databases' health check
# gives up after 180 s and the login's after 390 s; an earlier end here would write
# stop-intent for a start that was only slow. TimeoutStartSec of animus-stack.service
# must stay above both limits and the cleaning up together.
DATABASES_WAIT = 180
DATABASES_LIMIT = 200
OWNERS_LIMIT = 420
OPERATOR = ['--profile', 'operator', 'run', '--rm', 'migrate']


def launch(arguments, *, stack=STACK, control=CONTROL, hold=HOLD):
    hold.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (hold.parent / 'capture.lock').open('a') as lock:
        if arguments == ['stop-response-owners']:
            persistence_error = None
            try:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    # Persist BEFORE waiting; a capture owning this lock must
                    # see the stop request before it resumes response owners.
                    try:
                        lifecycle.persist_stop()
                    except (OSError, ValueError) as error:
                        persistence_error = error
                    fcntl.flock(lock, fcntl.LOCK_EX)
                lifecycle.stop_owners()
                if persistence_error is not None:
                    raise persistence_error
            except BaseException:
                if persistence_error is None:
                    lifecycle.persist_stop()
                raise
            return 0
        fcntl.flock(lock, fcntl.LOCK_EX)
        if arguments in (['boot'], ['operator-resume']):
            return boot(stack, control, hold, resume=arguments == ['operator-resume'])
        return locked_launch(arguments, stack=stack, control=control, hold=hold)


def locked_launch(arguments, *, stack, control, hold):
    # Includes setup/run/start/up/restart: no supported operator path can start
    # an extra response owner or bypass a failed capture. Raw admin Docker stays
    # administrative authority, not a claimed security sandbox.
    need(not lifecycle.held(hold), 'durable capture hold requires private operator review')
    external_control(control)
    need(arguments and not any(item in ('config', 'logs') for item in arguments), 'secret-exporting commands excluded')
    # Long-lived response owners start only through the gate. Operator migration
    # commands remain available; initial provider bootstrap has a separate review.
    database_only = arguments == ['up', '-d', 'app-postgres', 'auth-postgres']
    operator = arguments[:5] == OPERATOR
    if not (database_only or operator):
        print('Only these exact forms work: up -d app-postgres auth-postgres; ' + ' '.join(OPERATOR) + ' ...', file=sys.stderr)
    need(database_only or operator, 'only database startup and fixed operator migration service are supported')
    if operator:
        # Without a terminal: on one, the program's errors would go to the output unread.
        return compose([*OPERATOR[:4], '-T', *arguments[4:]], stack, explain=True)
    return compose(arguments, stack)


def reason(errors):
    """The last error of our own program in its log lines. Nothing else is ever shown."""
    found = None
    for line in errors.decode(errors='replace').splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get('level') == 'ERROR' and isinstance(entry.get('error'), str):
            found = entry['error']
    return found


def compose(arguments, stack, *, quiet=False, limit=120, explain=False):
    environment = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG', 'TMPDIR') if key in os.environ}
    environment['COMPOSE_DISABLE_ENV_FILE'] = '1'
    result = subprocess.run(['docker', 'compose', '--project-directory', str(stack), '--env-file', str(stack / '.env'),
                             '-f', str(stack / 'docker-compose.yml'), *arguments], env=environment,
                            stdout=subprocess.DEVNULL if quiet else None,
                            stderr=subprocess.PIPE if explain else subprocess.DEVNULL, timeout=limit)
    if explain and result.returncode != 0:
        # These commands answer in fixed words. A migration passes on what the database
        # driver says, with user and address, so its text stays hidden.
        words = reason(result.stderr) if arguments[6:7] == ['db'] and arguments[7:8] != ['migrate'] else None
        print('REFUSED: ' + (words or 'without a reason that can be shown; look at docker ps and check-config.py'), file=sys.stderr)
    return result.returncode


def boot(stack, control, hold, *, resume=False):
    # Remove any preexisting response owner BEFORE checking potentially missing
    # authority. Failure must not leave a previously started stale owner running.
    starting = False
    try:
        lifecycle.stop_owners()
        need(not lifecycle.held(hold), 'durable capture hold requires private operator review')
        generation = external_control(control)
        need(not lifecycle.held(lifecycle.STARTUP_HOLD), 'independent startup hold')
        need(resume or not lifecycle.held(lifecycle.STOP_INTENT), 'durable stop requested')
        need(compose(['up', '-d', '--wait', '--wait-timeout', str(DATABASES_WAIT), 'app-postgres', 'auth-postgres'],
                     stack, quiet=True, limit=DATABASES_LIMIT) == 0, 'database startup failed')
        items = lifecycle.inventory()
        query = lambda generation: lifecycle.database_status(items, generation)
        lifecycle.gate(control, query, expected_generation=generation, allow_stop_intent=resume)
        if resume and lifecycle.held(lifecycle.STOP_INTENT):
            lifecycle.STOP_INTENT.unlink()
            lifecycle.sync_directory(lifecycle.STOP_INTENT.parent)
        lifecycle.gate(control, query, expected_generation=generation)
        if resume:
            # The operator then starts the systemd unit, which repeats all gates
            # and owns the lifecycle. Clearing intent does not itself start API.
            return 0
        starting = True
        need(compose(['--profile', 'commissioning', 'up', '-d', '--force-recreate', *lifecycle.WRITERS], stack,
                     quiet=True, limit=OWNERS_LIMIT) == 0,
             'response owner startup failed')
        items = lifecycle.inventory()
        lifecycle.snapshot(items)
        need(all(items[name]['State']['Running'] for name in lifecycle.WRITERS), 'response owner exited during startup')
        lifecycle.gate(control, lambda generation: lifecycle.database_status(items, generation),
                       api=items['api'], expected_generation=generation)
        return 0
    except BaseException:
        try:
            lifecycle.persist_stop()
        finally:
            if starting:
                lifecycle.stop_owners()
        raise


if __name__ == '__main__':
    try:
        raise SystemExit(launch(sys.argv[1:]))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        print('FAIL: operator launcher blocked; inspect hold/external control privately', file=sys.stderr)
        raise SystemExit(1)
