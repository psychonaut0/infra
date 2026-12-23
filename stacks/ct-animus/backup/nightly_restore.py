#!/usr/bin/env python3
"""Steps 5, 7 and 8 of "Restore from the nightly copy" (README.md), as root on ct-animus.

    python3 backup/nightly_restore.py prepare --copy DIR --old-machine "HOW IT IS KEPT OFF"
    python3 backup/nightly_restore.py open
    python3 backup/nightly_restore.py rights --owner-token FILE

Writes the files that the server's commands ask for into a folder of this restore and runs
the commands through the launcher. Each part can be run again: files that are there are
used, and the server answers a finished command with its first receipt.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

LAUNCHER = '/usr/local/lib/animus-backup/compose.py'
CONTROL = Path('/etc/animus-control')
INSIDE = Path('/run/animus-operations')  # CONTROL/operations, as the commands see it
USER = 65532
FILES = ('animus.dump', 'authentik.dump', 'private-config.tar.gz', 'machine-config.tar.gz')
NOT_DONE = 'operation_recovery_required'
NOT_ALLOWED = 'identity or grant does not authorize this operation'
HINTS = {
    'recovery_unavailable': 'Are both databases healthy, and is the dump loaded (step 4)?',
    'operation_id_reuse': "The database doesn't have the copy's old recovery number. Are the dumps and the settings from the same night? "
                          'If step 3 was done again after step 5, put the first new number back (step 3 says how).',
    'reauthentication_required': 'Sign in anew: these commands take a sign-in only for five minutes after the code.',
    'invalid OAuth access token': 'The token has run out, or is not from a sign-in at home. Get a new one.',
    'identity provider unavailable': "The login doesn't answer. Is the stack started (step 6)?",
    NOT_ALLOWED: 'Did somebody else than the owner sign in?'}


class Stop(Exception):
    """One sentence for the person; nothing more is done."""


class Refused(Stop):
    def __init__(self, command, reason):
        self.reason = reason
        super().__init__(f'{command} was refused: {reason}. {HINTS.get(reason, "")}'.strip())


def server(command, *arguments):
    """One of the server's own commands, through the launcher; its answer."""
    result = subprocess.run([LAUNCHER, '--profile', 'operator', 'run', '--rm', 'migrate', 'db', command, *map(str, arguments)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines() or ['no reason given']
        raise Refused(command, lines[-1].removeprefix('REFUSED: '))
    return json.loads(result.stdout.strip().splitlines()[-1])


def number(path):
    """The recovery number in a recovery.env."""
    try:
        values = dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)
        value = values['HUB_RECOVERY_GENERATION']
        if str(uuid.UUID(value)) == value and uuid.UUID(value).int:
            return value
    except (OSError, KeyError, ValueError):
        pass
    raise Stop(f'{path} has no recovery number (HUB_RECOVERY_GENERATION).')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def put(path, text):
    """Write a private file for the commands, whole or not at all; one that is there stays."""
    if not path.exists():
        part = path.with_name(path.name + '.part')
        part.unlink(missing_ok=True)
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(part, USER, USER)
        part.rename(path)
    return path


def put_json(path, value):
    return json.loads(put(path, json.dumps(value) + '\n').read_text())


def inside(path):
    return INSIDE / path.relative_to(CONTROL / 'operations')


def folder(new):
    return CONTROL / 'operations' / f'restore-{new}'


def make_folder(path):
    path.mkdir(mode=0o700, exist_ok=True)
    os.chown(path, USER, USER)
    return path


def readable(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def seal(command, operation, *arguments):
    """Let the command write its operation file. Half a file from a broken try is worth nothing."""
    if readable(operation) is None:
        operation.unlink(missing_ok=True)
        server(command, *arguments, '--prepare-operation', inside(operation))
    return operation


def installation(control, old):
    records = [record for path in control.rglob('preparation-record.json') if (record := readable(path))]
    for found in (records, [record for record in records if record.get('generation') == old]):
        names = {record.get('installation_id') for record in found}
        if len(names) == 1 and names != {None}:
            return names.pop()
    raise Stop(f"No single installation ID in the preparation-record.json files under {control / 'operations'}.")


def prepare(copy, old_machine):
    control = copy / 'etc/animus-control'
    missing = [name for name in FILES if not (copy / name).is_file()]
    if missing:
        raise Stop(f'Not in {copy}: {", ".join(missing)}.')
    if not old_machine.strip():
        raise Stop('Say in --old-machine how the old machine is kept off.')
    old, new = number(control / 'recovery.env'), number(CONTROL / 'recovery.env')
    if old == new:
        raise Stop('The recovery number is still the one of the copy. Write a new one first (step 3).')
    name = installation(control, old)
    manifest_text = ''.join(f'{sha(copy / file)}  {file}\n' for file in FILES)
    here = make_folder(folder(new))
    manifest = put(here / 'backup-manifest.txt', manifest_text)
    if manifest.read_text() != manifest_text:
        raise Stop('This restore was begun with other files. Use the same copy.')
    evidence = put(here / 'evidence.txt', f'Restore from the nightly copy. The old machine: {old_machine.strip()}\n')
    common = {'generation': new, 'kind': 'restore', 'previous_generation': old, 'evidence_sha256': sha(evidence),
              'backup_manifest_sha256': sha(manifest), 'allowances': []}
    path = here / 'preparation-record.json'
    record = put_json(path, {'version': 1, 'installation_id': name, 'never_opened': False,
                             'preparation_operation_id': str(uuid.uuid4()), **common})
    declared = here / 'recovery-prepare.input.json'
    put_json(declared, {'operation_id': record['preparation_operation_id'], **common, 'record_sha256': sha(path)})
    # The rights that were given on this server, for step 8, and the names of the apps.
    earlier, names = make_folder(here / 'earlier'), {}
    for file in control.rglob('app-names.json'):  # of an earlier restore
        names.update(readable(file) or {})
    for file in sorted(control.rglob('*.operation.json')):
        document = readable(file) or {}
        if file.name.startswith('grant-app') and isinstance(document.get('intent'), dict):
            put(earlier / f'grant-app.{uuid.UUID(document["intent"]["operation_id"])}.operation.json', file.read_text())
        elif document.get('command') == 'register-app':
            payload = document['admin']['payload']
            names[payload['app_id']] = payload['app']['name']
    put_json(here / 'app-names.json', names)
    operation = seal('recovery-prepare', here / 'recovery-prepare.operation.json', '--generation', new, '--input', inside(declared))
    receipt = server('recovery-prepare', '--generation', new, '--operation-file', inside(operation), '--record', inside(path),
                     '--backup-manifest', inside(manifest))
    kept = here / 'prepare.receipt.json'
    if readable(kept) not in (None, receipt):  # the dumps were loaded again: the database is closed anew
        (here / 'open.receipt.json').unlink(missing_ok=True)
        kept.unlink()
    put_json(kept, receipt)
    if readable(here / 'open.receipt.json'):
        print('This was done before, and `open` too. Nothing changed. Next: step 8.')
        return
    print(f"PREPARED. The database is {receipt['state']}, revision {receipt['revision']}. All earlier rights, tokens and connections have ended.")
    print('Next: step 6, start while it is closed.')


def begun(receipt, first):
    """The folder of the restore with today's number, when the step before is done."""
    new = number(CONTROL / 'recovery.env')
    before = readable(folder(new) / receipt)
    if before is None:
        raise Stop(f'`{first}` has not finished for this recovery number. Run it first.')
    return new, folder(new), before


def open_again():
    new, here, prepared = begun('prepare.receipt.json', 'prepare')
    record = here / 'preparation-record.json'
    evidence = sha(here / 'evidence.txt')
    path = here / 'repair-record.json'
    repair = put_json(path, {
        'version': 1, 'generation': new, 'preparation_operation_id': json.loads(record.read_text())['preparation_operation_id'],
        'prepared_record_sha256': sha(record), 'provider_repair_sha256': evidence, 'grant_review_sha256': evidence,
        'client_disposition_sha256': evidence, 'restrictions_sha256': evidence, 'old_host_fence_sha256': evidence,
        'expected_closed_revision': prepared['revision']})
    del repair['version']
    declared = here / 'recovery-open.input.json'
    put_json(declared, {'operation_id': str(uuid.uuid4()), 'operation_origin': new, **repair, 'repair_record_sha256': sha(path)})
    operation = seal('recovery-open', here / 'recovery-open.operation.json', '--generation', new, '--input', inside(declared))
    receipt = put_json(here / 'open.receipt.json', server(
        'recovery-open', '--generation', new, '--operation-file', inside(operation), '--repair-record', inside(path)))
    print(f"OPEN, revision {receipt['revision']}. Nobody has any rights yet.")
    print('Next: step 8, sign in at home and give the rights back.')


def earlier_rights(here, new, token):
    """The last rights that were really given, per space and app.

    The files alone don't say whether and when they were carried out. The server does: asked
    again, it answers with the first receipt, or refuses one of another recovery number that
    was never carried out. Either way it changes nothing."""
    last, refused = {}, 0
    for path in sorted((here / 'earlier').iterdir()):
        intent = json.loads(path.read_text())['intent']
        extra = () if intent['mode'] == 'normal' else ('--preparation-file', inside(here / 'recovery-prepare.operation.json'))
        try:
            receipt = server('grant-app', '--operation-file', inside(path), '--recovery-generation', new,
                             '--owner-access-token-file', inside(token), *extra)
        except Refused as refusal:
            if refusal.reason not in (NOT_DONE, NOT_ALLOWED):
                raise
            refused += refusal.reason == NOT_ALLOWED
            continue
        when, key = datetime.datetime.fromisoformat(receipt['committed_at']), (intent['space_id'], intent['app_id'])
        if key not in last or when > last[key][0]:
            last[key] = when, intent['grant']
    if not last:
        raise Refused('grant-app', NOT_ALLOWED) if refused else Stop('The copy names no rights that were given. Give them by hand: db grant-app.')
    return last


def rights(token):
    new, here, _ = begun('open.receipt.json', 'open')
    token = token.absolute()
    if not token.is_file() or not token.is_relative_to(CONTROL / 'operations'):
        raise Stop(f"The token's file must be there, and under {CONTROL / 'operations'}.")
    names = readable(here / 'app-names.json') or {}
    last = earlier_rights(here, new, token)
    print('These rights ended with the restore:')
    for (space, app), (when, grant) in last.items():
        print(f"  {names.get(app, 'app')} ({app}), given on {when:%Y-%m-%d}, space {space}:\n    {', '.join(grant['capabilities'])}")
    print('An app that you took the rights from later is in the list too. Say no to that one.')
    for (space, app), (_, grant) in last.items():
        try:
            answer = input(f'Give back to {names.get(app, app)}? yes or no: ').strip()
        except EOFError:
            answer = 'no'
        if answer != 'yes':
            print('Not given.')
            continue
        sources = grant.get('source_ids') or []
        if len(sources) > 1:
            raise Stop(f'{app} had rights on several sources; give them by hand.')
        path = seal('grant-app', here / f'grant-app.{space}.{app}.operation.json', '--recovery-generation', new, '--space', space,
                    '--app', app, '--capabilities', ','.join(grant['capabilities']), *(('--source', sources[0]) if sources else ()),
                    '--owner-access-token-file', inside(token))
        server('grant-app', '--operation-file', inside(path), '--recovery-generation', new, '--owner-access-token-file', inside(token))
        print(f"GIVEN BACK: {names.get(app, app)}")
    print('Next: end the token (ops/owner-token.py end), then step 9.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parts = parser.add_subparsers(dest='part', required=True)
    first = parts.add_parser('prepare')
    first.add_argument('--copy', type=Path, required=True, help='the four files, and etc/animus-control unpacked from them')
    first.add_argument('--old-machine', required=True, help='your own words: how the old machine is kept off')
    parts.add_parser('open')
    parts.add_parser('rights').add_argument('--owner-token', type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        if os.geteuid() != 0:
            raise Stop('Run this as root on the machine.')
        if arguments.part == 'prepare':
            prepare(arguments.copy.absolute(), arguments.old_machine)
        elif arguments.part == 'open':
            open_again()
        else:
            rights(arguments.owner_token)
    except Stop as stop:
        print(f'STOPPED: {stop}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
