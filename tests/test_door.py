"""The proxy between a sandbox and the internet. Real sockets on this computer, but no real names or websites."""
import socket
import threading

import pytest

import harness.door as door

PUBLIC = "93.184.215.14"


class Names(dict):
    """Stands in for the name lookup: name -> addresses."""
    calls = 0

    def __call__(self, host, port, family=0, *args, **options):
        self.calls += 1
        assert family == socket.AF_INET
        if host not in self:
            raise socket.gaierror("unknown name")
        return [(family, socket.SOCK_STREAM, 6, "", (address, port)) for address in self[host]]


@pytest.fixture
def lookup(monkeypatch):
    names = Names()
    monkeypatch.setattr(door.socket, "getaddrinfo", names)
    return names


@pytest.fixture
def local_server(monkeypatch):
    """A server that sends back everything it gets. Every name leads to it."""
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        with server.accept()[0] as caller:
            while data := caller.recv(65536):
                caller.sendall(data)

    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(door, "public_address", lambda host, port: "127.0.0.1")
    yield server.getsockname()[1]
    server.close()


def through(request: bytes) -> bytes:
    """What a program gets back for this request."""
    program, other_end = socket.socketpair()
    thread = threading.Thread(target=door.handle, args=(other_end,), daemon=True)
    thread.start()
    with program:
        program.settimeout(10)
        program.sendall(request)
        program.shutdown(socket.SHUT_WR)
        reply = b""
        while data := program.recv(65536):
            reply += data
    thread.join(10)
    assert not thread.is_alive()
    return reply


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "172.17.0.1", "192.168.1.1", "192.168.65.254", "169.254.169.254", "100.64.0.1",
    "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255"])
def test_addresses_that_are_not_public_are_refused(lookup, address):
    lookup["x.test"] = [address]
    with pytest.raises(door.Refused):
        door.public_address("x.test", 443)


def test_public_address_is_returned(lookup):
    lookup["x.test"] = [PUBLIC]
    assert door.public_address("x.test", 443) == PUBLIC


def test_name_with_one_private_address_is_refused(lookup):
    lookup["x.test"] = [PUBLIC, "192.168.1.1"]
    with pytest.raises(door.Refused):
        door.public_address("x.test", 443)


def test_unknown_name_is_refused(lookup):
    with pytest.raises(door.Refused):
        door.public_address("nowhere.test", 443)


def test_connects_to_the_address_it_checked(lookup, monkeypatch):
    """A name can answer differently the second time, so there must be no second time."""
    connected = []

    def connect(address, timeout=None):
        connected.append(address)
        lookup["x.test"] = ["127.0.0.1"]
        raise OSError("not in this test")

    lookup["x.test"] = [PUBLIC]
    monkeypatch.setattr(door.socket, "create_connection", connect)
    assert through(b"CONNECT x.test:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 502 ")
    assert connected == [(PUBLIC, 443)] and lookup.calls == 1


def test_https_is_passed_on(local_server):
    reply = through(b"CONNECT x.test:%d HTTP/1.1\r\nHost: x.test\r\n\r\nhello" % local_server)
    assert reply.startswith(b"HTTP/1.1 200 ") and reply.endswith(b"\r\n\r\nhello")


def test_http_is_passed_on_as_the_server_expects(local_server):
    host = b"x.test:%d" % local_server
    received = through(b"POST http://" + host + b"/a?b=1 HTTP/1.1\r\nHost: " + host + b"\r\n"
                       b"Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\nContent-Length: 4\r\n\r\nbody")
    head, _, body = received.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    assert lines[0] == b"POST /a?b=1 HTTP/1.1" and body == b"body"
    assert sorted(lines[1:]) == [b"Connection: close", b"Content-Length: 4", b"Host: " + host]


def test_refusal_says_why(lookup):
    lookup["x.test"] = ["127.0.0.1"]
    for request in (b"CONNECT x.test:80 HTTP/1.1\r\n\r\n", b"GET http://x.test/ HTTP/1.1\r\n\r\n"):
        reply = through(request)
        assert reply.startswith(b"HTTP/1.1 403 Private address refused\r\n")
        assert reply.endswith(b"\r\n\r\nPrivate address refused\n")  # curl shows only this part


def test_unknown_name_is_not_called_private(lookup):
    """A typing mistake, or no internet at all, must not look like a private address."""
    assert through(b"CONNECT nowhere.test:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403 Unknown website name\r\n")


@pytest.mark.parametrize("request_", [
    b"nonsense\r\n\r\n", b"CONNECT x.test HTTP/1.1\r\n\r\n", b"CONNECT x.test:abc HTTP/1.1\r\n\r\n",
    b"CONNECT x.test:99999 HTTP/1.1\r\n\r\n", b"GET /a HTTP/1.1\r\n\r\n", b"GET ftp://x.test/ HTTP/1.1\r\n\r\n",
    b"GET http://[bad/ HTTP/1.1\r\n\r\n", b"x" * 70_000])
def test_bad_requests_get_400(lookup, request_):
    lookup["x.test"] = [PUBLIC]
    assert through(request_).startswith(b"HTTP/1.1 400 ")


def test_a_program_that_says_nothing_is_let_go(lookup):
    assert through(b"") == b""


def test_log_lines_of_two_connections_do_not_mix(local_server, monkeypatch):
    written = []
    monkeypatch.setattr(door.sys, "stdout", type("Out", (), {"write": written.append, "flush": lambda self: None})())
    through(b"CONNECT x.test:%d HTTP/1.1\r\n\r\n" % local_server)
    assert written == [f"opened x.test:{local_server} (127.0.0.1)\n"]  # one write for each line


def test_each_address_is_logged(local_server, monkeypatch, capsys):
    through(b"CONNECT x.test:%d HTTP/1.1\r\n\r\n" % local_server)

    def refuse(host, port):
        raise door.Refused(door.REFUSED)

    monkeypatch.setattr(door, "public_address", refuse)
    through(b"CONNECT y\x07.test:80 HTTP/1.1\r\n\r\n")
    assert capsys.readouterr().out.splitlines() == [
        f"opened x.test:{local_server} (127.0.0.1)", r"refused y\x07.test:80"]


SECRET = "sk-secret-value"
NOT_LISTED = b"HTTP/1.1 403 Website not saved with this key\r\n"


@pytest.fixture
def listed(monkeypatch, tmp_path):
    """The door for commands with a key, which opens api.x.test only."""
    path = tmp_path / "websites"
    path.write_text("api.x.test\nwww.x.test\n")
    monkeypatch.setattr(door, "ALLOWED", str(path))
    return path


def test_listed_website_opens(listed, lookup, monkeypatch):
    lookup["api.x.test"] = [PUBLIC]
    connected = []

    def connect(address, timeout=None):
        connected.append(address)
        raise OSError("not in this test")

    monkeypatch.setattr(door.socket, "create_connection", connect)
    assert through(b"CONNECT API.x.test:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 502 ")
    assert connected == [(PUBLIC, 443)]


@pytest.mark.parametrize("request_", [
    b"CONNECT other.test:443", b"CONNECT sub.api.x.test:443", b"CONNECT api.x.test.evil.test:443",
    b"CONNECT x.test:443", b"CONNECT api.x.test:80", b"GET http://api.x.test/", b"GET http://api.x.test:443/"])
def test_everything_else_is_refused_without_looking_it_up(listed, lookup, request_):
    assert through(request_ + b" HTTP/1.1\r\n\r\n").startswith(NOT_LISTED)
    assert lookup.calls == 0  # a name can carry the key to whoever answers for that name


def test_without_a_list_nothing_opens(listed, lookup):
    listed.write_text("")
    assert through(b"CONNECT api.x.test:443 HTTP/1.1\r\n\r\n").startswith(NOT_LISTED)
    listed.unlink()
    assert through(b"CONNECT api.x.test:443 HTTP/1.1\r\n\r\n").startswith(NOT_LISTED)


def test_the_list_is_read_for_each_connection(listed, lookup):
    listed.write_text("new.test\n")
    assert through(b"CONNECT api.x.test:443 HTTP/1.1\r\n\r\n").startswith(NOT_LISTED)
    assert through(b"CONNECT new.test:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403 Unknown website name")


def test_listed_website_with_a_private_address_is_refused(listed, lookup):
    lookup["api.x.test"] = ["192.168.1.1"]
    assert through(b"CONNECT api.x.test:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403 Private address refused")


def test_refused_names_are_not_logged(listed, capsys):
    through(f"CONNECT {SECRET}.evil.test:443 HTTP/1.1\r\n\r\n".encode())
    assert capsys.readouterr().out == "refused a website not saved with the key\n"


def test_an_empty_setting_does_not_open_everything(lookup, monkeypatch):
    monkeypatch.setattr(door, "ALLOWED", "")
    assert through(b"CONNECT api.x.test:443 HTTP/1.1\r\n\r\n").startswith(NOT_LISTED)
