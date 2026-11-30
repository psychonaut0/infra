"""Wire evidence for the Dart probe: a byte relay in front of the Auth server.

Runs inside the harness network only (python -I wire.py, in the pinned Auth image). It
listens on 0.0.0.0:9100 (network alias wire-relay), opens one upstream connection to
auth-server:9000 per client connection and forwards every byte unchanged both ways. For
each request it reads from the client it prints one line, `T4WIRE <json>`: the request
kind (from the path), the method, the header names exactly as received and whether a
Cookie header was present. It never prints a header value, a path, a query or a body,
so no code, verifier, cookie or token can reach its output. The probe's own trace reads
header names from its request object; this is what the server actually received.
"""
import json
import socket
import sys
import threading

UPSTREAM = ("auth-server", 9000)
LISTEN = ("0.0.0.0", 9100)
HEAD_LIMIT = 64 * 1024
LOCK = threading.Lock()


def emit(record):
    with LOCK:
        sys.stdout.write("T4WIRE " + json.dumps(record, sort_keys=True) + "\n")
        sys.stdout.flush()


def kind_of(target):
    path = target.split("?", 1)[0]
    if path.endswith("/.well-known/openid-configuration"):
        return "discovery"
    if path == "/application/o/authorize/":
        return "authorize"
    if path.startswith("/api/v3/flows/executor/"):
        return "executor"
    if path == "/application/o/token/":
        return "token"
    if path.endswith("/jwks/"):
        return "jwks"
    return "other"


def pump(source, sink):
    try:
        while True:
            chunk = source.recv(65536)
            if not chunk:
                break
            sink.sendall(chunk)
    except OSError:
        pass
    finally:
        for sock in (sink, source):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def read_more(sock, buffer):
    chunk = sock.recv(65536)
    if not chunk:
        raise EOFError
    return buffer + chunk


def handle(client, number):
    upstream = socket.create_connection(UPSTREAM, timeout=60)
    threading.Thread(target=pump, args=(upstream, client), daemon=True).start()
    buffer = b""
    try:
        while True:
            while b"\r\n\r\n" not in buffer:
                if len(buffer) > HEAD_LIMIT:
                    raise EOFError
                buffer = read_more(client, buffer)
            head, buffer = buffer.split(b"\r\n\r\n", 1)
            lines = head.decode("latin-1").split("\r\n")
            method, target = lines[0].split(" ", 2)[:2]
            fields = [line.split(":", 1) for line in lines[1:] if ":" in line]
            names = [name.strip() for name, _ in fields]
            values = {name.strip().lower(): value.strip() for name, value in fields}
            body = b""
            if values.get("transfer-encoding", "").lower() == "chunked":
                while b"\r\n0\r\n\r\n" not in b"\r\n" + buffer:
                    buffer = read_more(client, buffer)
                end = (b"\r\n" + buffer).index(b"\r\n0\r\n\r\n") + len(b"0\r\n\r\n")
                body, buffer = buffer[:end], buffer[end:]
            else:
                length = int(values.get("content-length", "0") or 0)
                while len(buffer) < length:
                    buffer = read_more(client, buffer)
                body, buffer = buffer[:length], buffer[length:]
            upstream.sendall(head + b"\r\n\r\n" + body)
            emit({"conn": number, "kind": kind_of(target), "method": method, "header_names": names,
                  "cookie": "cookie" in values, "chunked": values.get("transfer-encoding", "").lower() == "chunked"})
            values.clear()
            body = b""
    except (EOFError, OSError, ValueError):
        pass
    finally:
        for sock in (client, upstream):
            try:
                sock.close()
            except OSError:
                pass


def main():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(LISTEN)
    server.listen(16)
    emit({"ready": True})
    number = 0
    while True:
        client, _ = server.accept()
        number += 1
        threading.Thread(target=handle, args=(client, number), daemon=True).start()


if __name__ == "__main__":
    main()
