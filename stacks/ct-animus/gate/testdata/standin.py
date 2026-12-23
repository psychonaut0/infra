"""Stands in for the server or the login: writes down exactly what arrives.

Runs in a container of check-gate.py. One JSON line per request in /tmp/seen,
with the raw bytes. The answer carries the headers a gate has to correct.
"""
import base64
import json
import re
import socketserver
import sys
import threading
import time

LOCK = threading.Lock()


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(30)
        rest = b''
        while True:
            while b'\r\n\r\n' not in rest:
                more = self.request.recv(65536)
                if not more:
                    if rest:
                        self.record(rest, b'', False)
                    return
                rest += more
            head, rest = rest.split(b'\r\n\r\n', 1)
            length = re.search(rb'(?im)^content-length: *(\d+)', head)
            chunked = re.search(rb'(?im)^transfer-encoding:', head)
            body, complete = b'', True
            if chunked:
                while b'0\r\n' not in rest[-512:] and len(rest) < 1 << 24:
                    more = self.request.recv(65536)
                    if not more:
                        complete = False
                        break
                    rest += more
                body, rest = rest, b''
            elif length:
                want = int(length[1])
                while len(rest) < want:
                    more = self.request.recv(1 << 20)
                    if not more:
                        complete = False
                        break
                    rest += more
                body, rest = rest[:want], rest[want:]
            self.record(head, body, complete)
            if not complete:
                return
            self.answer(head)

    def record(self, head, body, complete):
        line = {'peer': self.client_address[0], 'head': base64.b64encode(head).decode(), 'length': len(body),
                'body': base64.b64encode(body[:2048]).decode(), 'complete': complete}
        with LOCK, open('/tmp/seen', 'a') as output:
            output.write(json.dumps(line) + '\n')

    def answer(self, head):
        line = head.split(b'\r\n', 1)[0]
        status = re.search(rb'standin-status=(\d+)', line)
        wait = re.search(rb'standin-wait=(\d+)', line)
        body = b'answer of the stand-in' if status is None or status[1] != b'304' else b''
        self.request.sendall(
            b'HTTP/1.1 ' + (status[1] if status else b'200') + b' Whatever\r\n'
            b'Content-Type: text/html\r\nCache-Control: public, max-age=600\r\nCDN-Cache-Control: max-age=600\r\n'
            b'Cloudflare-CDN-Cache-Control: max-age=600\r\nExpires: Thu, 01 Jan 2099 00:00:00 GMT\r\n'
            b'Strict-Transport-Security: max-age=1; includeSubDomains; preload\r\nServer: standin\r\nX-Powered-By: standin\r\n'
            b'Set-Cookie: session=ANSWERSECRET\r\nLocation: /somewhere?code=ANSWERSECRET\r\n'
            + (b'' if status is not None and status[1] == b'304' else b'Content-Length: %d\r\n' % len(body)) + b'\r\n')
        if line.startswith(b'HEAD'):
            return
        if wait:
            # Half of the answer, a long pause, the other half.
            self.request.sendall(body[:5])
            time.sleep(int(wait[1]))
            body = body[5:]
        self.request.sendall(body)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128


Server(('0.0.0.0', int(sys.argv[1])), Handler).serve_forever()
