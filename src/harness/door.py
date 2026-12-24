"""The only way out for a sandbox with internet: a proxy that refuses every address that is not public.

It limits where a program connects, not what it sends."""
import ipaddress
import socket
import sys
import threading
from urllib.parse import urlsplit

PORT = 3128
# sandbox.py looks for these three in a command's output
REFUSED = "Private address refused"
UNKNOWN = "Unknown website name"
NO_ANSWER = "Could not connect"
LONGEST_HEAD = 65_536  # bytes
CONNECT_SECONDS = 10
IDLE_SECONDS = 600  # as long as the longest sandbox may run


class Refused(Exception):
    """The name is unknown, or leads somewhere that is not public. The message says which."""


class BadRequest(Exception):
    pass


def public_address(host: str, port: int) -> str:
    """The IPv4 address to connect to. Connect to this one: looking the name up again could give another."""
    try:
        found = [entry[4][0] for entry in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)]
    except (OSError, UnicodeError):  # UnicodeError: a name that cannot exist
        raise Refused(UNKNOWN) from None
    for address in map(ipaddress.ip_address, found):
        if not address.is_global or address.is_multicast:  # is_global is true for multicast
            raise Refused(REFUSED)
    return found[0]


def _read_head(client: socket.socket) -> tuple[bytes, bytes]:
    """The request up to its blank line, and whatever arrived after it."""
    data = b""
    while b"\r\n\r\n" not in data:
        more = client.recv(65_536)
        if not more and not data:
            return b"", b""
        data += more
        if not more or len(data) > LONGEST_HEAD:
            raise BadRequest
    head, _, rest = data.partition(b"\r\n\r\n")
    return head, rest


def _understand(head: bytes) -> tuple[str, int, bytes | None]:
    """Host, port, and the request to send on. None for CONNECT, where the program speaks to the website itself."""
    first, *headers = head.decode("latin-1").split("\r\n")
    try:
        method, target, version = first.split()
        url = urlsplit(f"//{target}" if method == "CONNECT" else target)
        host, port = url.hostname, url.port
    except ValueError:
        raise BadRequest from None
    if method == "CONNECT":
        if not host or not port:
            raise BadRequest
        return host, port, None
    if url.scheme != "http" or not host:
        raise BadRequest
    # one request for each connection, or a second one could be for another website
    kept = [line for line in headers if not line.lower().startswith(("proxy-", "connection:"))]
    path = (url.path or "/") + (f"?{url.query}" if url.query else "")
    lines = [f"{method} {path} {version}", *kept, "Connection: close", "", ""]
    return host, port or 80, "\r\n".join(lines).encode("latin-1")


def _copy(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(65_536):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)  # the other direction may still be busy
    except OSError:
        for end in (source, target):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _reply(client: socket.socket, status: str) -> None:
    body = status.partition(" ")[2] + "\n"  # some programs show only the body
    client.sendall(f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                   f"Connection: close\r\n\r\n{body}".encode())
    client.shutdown(socket.SHUT_WR)
    client.settimeout(1)
    for _ in range(16):  # closing with unread data would lose the reply
        if not client.recv(65_536):
            break


def _log(text: str) -> None:
    sys.stdout.write(text + "\n")  # in one piece: print writes the line end separately, so threads mix their lines
    sys.stdout.flush()


def _serve(client: socket.socket) -> None:
    client.settimeout(IDLE_SECONDS)
    try:
        head, rest = _read_head(client)
        if not head:
            return
        host, port, request = _understand(head)
    except BadRequest:
        return _reply(client, "400 Bad request")
    name = f"{ascii(host)[1:-1]}:{port}"  # ascii: a program chooses the name, and could forge log lines with it
    try:
        address = public_address(host, port)
    except Refused as refused:
        _log(f"refused {name}")
        return _reply(client, f"403 {refused}")
    try:
        website = socket.create_connection((address, port), timeout=CONNECT_SECONDS)
    except OSError:
        return _reply(client, f"502 {NO_ANSWER}")
    _log(f"opened {name} ({address})")
    with website:
        website.settimeout(IDLE_SECONDS)
        if request is None:
            client.sendall(b"HTTP/1.1 200 Connected\r\n\r\n")
        website.sendall((request or b"") + rest)
        back = threading.Thread(target=_copy, args=(website, client), daemon=True)
        back.start()
        _copy(client, website)
        back.join()


def handle(client: socket.socket) -> None:
    """Serve one connection, then close it."""
    with client:
        try:
            _serve(client)
        except OSError:
            pass  # either side went away


def main() -> None:
    with socket.create_server(("0.0.0.0", PORT)) as server:
        while True:
            client, _ = server.accept()
            threading.Thread(target=handle, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
