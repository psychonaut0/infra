#!/usr/bin/env python3
"""Compare the receipts of a campaign with what this repository expects of it.

  check-receipts.py redesign RESULTS     # redesign/run.sh campaign: $T4_STATE/results
  check-receipts.py native RESULTS       # native/run.sh campaign: $T4_STATE/native-results

expected/<campaign>.json names every receipt and its whole content. In it "*" stands for any
value that is there (hashes, image ids, counters that vary), "@name" for an entry of
"shared". A missing, empty, unreadable or additional receipt is a difference like any other
one, and so is a commit or a file that changed between the first and the last receipt.
There is on purpose no way to write that file from a run: change it by hand and have it
reviewed. Exit status: 0 no difference, 1 differences, 2 could not compare.
"""
import json
import sys
from pathlib import Path

# The records of the native campaign: only what its steps don't repeat; the rest is a trace of
# the requests, which redact.py compares with its own file.
RECORD_KEYS = ("harness_checks", "query_dropped", "second_authorize_mutated", "authorize_extra", "waits")


def differences(wanted, seen, shared, where=""):
    if isinstance(wanted, str) and wanted.startswith("@"):
        wanted = shared[wanted[1:]]
    if wanted == "*":
        return [] if seen is not None else [f"{where or '/'}: nothing there"]
    if isinstance(wanted, dict) and isinstance(seen, dict):
        found = [f"{where}/{key}: missing" for key in sorted(set(wanted) - set(seen))]
        found += [f"{where}/{key}: not expected" for key in sorted(set(seen) - set(wanted))]
        for key in sorted(set(wanted) & set(seen)):
            found += differences(wanted[key], seen[key], shared, f"{where}/{key}")
        return found
    if isinstance(wanted, list) and isinstance(seen, list) and len(wanted) == len(seen):
        return [line for i, pair in enumerate(zip(wanted, seen)) for line in differences(*pair, shared, f"{where}/{i}")]
    if type(wanted) is type(seen) and wanted == seen:
        return []
    return [f"{where or '/'}: {json.dumps(seen)[:120]} instead of {json.dumps(wanted)[:120]}"]


def receipts(campaign, results):
    """Name and content of every file of the run that counts as a receipt."""
    parts = ("steps", "records") if campaign == "native" else (".",)
    found = {}
    for part in parts:
        for path in sorted((results / part).glob("*.json")):
            name = path.relative_to(results).as_posix()
            try:
                content = json.loads(path.read_text())
                found[name] = {key: content[key] for key in RECORD_KEYS} if part == "records" else content
            except (OSError, ValueError, KeyError, TypeError):
                found[name] = ValueError
    return found


def compare(expected, found):
    """One line per difference."""
    lines = [f"{name}: no such receipt" for name in expected["receipts"] if name not in found]
    lines += [f"{name}: not expected" for name in found if name not in expected["receipts"]]
    for name, wanted in expected["receipts"].items():
        if found.get(name) is ValueError:
            lines.append(f"{name}: empty or unreadable")
        elif name in found:
            lines += [f"{name}: {line}" for line in differences(wanted, found[name], expected["shared"])]
    # Which code ran: the same at the end as at the start.
    first, last = (found.get(name) for name in expected["same_code"])
    if isinstance(first, dict) and isinstance(last, dict):
        keys = [key for key in first if key.endswith("commit") or key.endswith("_sha256")]
        lines += [f"{expected['same_code'][1]}: {key} changed during the run"
                  for key in keys if first[key] != last.get(key)]
    return lines


def main(argv, out=sys.stdout):
    try:
        campaign, results = argv
        if campaign not in ("redesign", "native"):
            raise ValueError
        expected = json.loads((Path(__file__).resolve().parent / "expected" / f"{campaign}.json").read_text())
        found = receipts(campaign, Path(results))
        lines = compare(expected, found)
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"receipts": "could not compare: " + type(error).__name__}), file=out)
        return 2
    for line in lines:
        print(line, file=out)
    print(json.dumps({"receipts": "different" if lines else "as expected", "expected": len(expected["receipts"]),
                      "found": len(found), "differences": len(lines)}), file=out)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
