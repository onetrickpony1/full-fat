import json
import socket
import threading

import pytest

from full_fat import jasp


def serve_once(raw: bytes):
    """A stand-in on JASP's port that reads one request and sends raw bytes back. Returns its port."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def run():
        try:
            srv.settimeout(5)
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                with conn:
                    conn.settimeout(2)
                    data = b""
                    try:
                        while b"\r\n\r\n" not in data:
                            chunk = conn.recv(4096)
                            if not chunk:  # the port check before the request
                                break
                            data += chunk
                        if not data:
                            continue
                        head, _, body = data.partition(b"\r\n\r\n")
                        length = next((int(h.split(b":")[1]) for h in head.split(b"\r\n")
                                       if h.lower().startswith(b"content-length:")), 0)
                        while len(body) < length:
                            body += conn.recv(4096)
                    except OSError:
                        pass
                    conn.sendall(raw)
        finally:
            srv.close()
    threading.Thread(target=run, daemon=True).start()
    return port


def http(body: bytes, length: int | None = None) -> bytes:
    n = len(body) if length is None else length
    return b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" \
        % n + body


def answer(obj) -> bytes:
    return http(json.dumps(obj).encode())


def test_ping_answered_with_a_result():
    assert jasp.ping("127.0.0.1", serve_once(answer({"jsonrpc": "2.0", "id": 1, "result": {}})))


def test_ping_answered_by_a_busy_jasp():
    # JASP answers every call with -32000 while a long analysis runs: it is there and has its connection.
    busy = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "Procedure call already in flight"}}
    assert jasp.ping("127.0.0.1", serve_once(answer(busy)))


@pytest.mark.parametrize("raw", [
    b"SSH-2.0-OpenSSH_9.9\r\n",                                    # not HTTP at all
    http(b'{"jsonrpc": "2.0", "id": 1, "result": {}}', length=200),  # body cut short
    answer(None),
    answer("this has the word result in it"),
    answer([{"jsonrpc": "2.0", "id": 1, "result": {}}]),
    answer({"jsonrpc": "2.0", "id": 2, "result": {}}),              # someone else's answer
    answer({"jsonrpc": "2.0", "id": 1}),                            # neither result nor error
    answer({"id": 1, "error": "no"}),                               # error is not a JSON-RPC error object
    answer({"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}}),  # not JASP
    http(b"not json"),
])
def test_ping_says_no_to_odd_answers(raw):
    assert jasp.ping("127.0.0.1", serve_once(raw), timeout=2) is False


def test_ping_with_nothing_on_the_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert jasp.ping("127.0.0.1", port) is False
