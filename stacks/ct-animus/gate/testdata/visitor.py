"""Sends raw bytes and returns raw bytes. Runs in a container of check-gate.py,
in the place of the tunnel program. stdin: a list of [address, port, bytes]."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import sys

LIMIT = float(sys.argv[1]) if len(sys.argv) > 1 else 15


def ask(task):
    host, port, raw = task
    received = b''
    try:
        with socket.create_connection((host, port), timeout=3) as connection:
            connection.settimeout(LIMIT)
            try:
                connection.sendall(base64.b64decode(raw))
            except OSError:
                pass  # The gate may answer and hang up before a big body is through.
            while True:
                more = connection.recv(65536)
                if not more:
                    break
                received += more
    except TimeoutError:
        received += b'' if received else b'TIMEOUT'
    except OSError as error:
        received += b'' if received else b'NO CONNECTION ' + type(error).__name__.encode()
    return base64.b64encode(received).decode()


with ThreadPoolExecutor(24) as pool:
    print(json.dumps(list(pool.map(ask, json.load(sys.stdin)))))
