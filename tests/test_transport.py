"""Credentials mode against a loopback HTTP server. No external network."""

import datetime
import gzip
import json
import logging
import shutil
import socket
import ssl
import subprocess
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials

import gsc_api_handler as gsc
from gsc_api_handler import _transport

TOKEN = "SYNTHETIC-access-0001"
REFRESH = "SYNTHETIC-refresh-0002"
SECRET = "SYNTHETIC-client-0003"
LEAK = "SYNTHETIC-body-0004"
NEW_TOKEN = "SYNTHETIC-access-0005"
SECRETS = (TOKEN, REFRESH, SECRET, LEAK, NEW_TOKEN)
OK_ROW = {"keys": ["p"], "clicks": 1, "impressions": 2, "ctr": 0.5, "position": 1}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.script = []
        self.seen = []
        self.url = f"http://127.0.0.1:{self.server_port}"

    def paths(self):
        return [path for path, _, _ in self.seen]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.do_POST()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        self.server.seen.append((self.path, dict(self.headers), body))
        try:
            self.server.script.pop(0)(self)
        except OSError:
            self.close_connection = True


def reply(status=200, body=None, headers=()):
    data = body if isinstance(body, bytes) else json.dumps({} if body is None else body).encode()

    def send(handler):
        handler.send_response(status)
        for name, value in headers:
            handler.send_header(name, value)
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
    return send


def drop(handler):
    handler.connection.shutdown(socket.SHUT_RDWR)
    handler.close_connection = True


def silent(handler):
    time.sleep(1.5)
    handler.close_connection = True


def trickle(handler):
    data = json.dumps({"rows": [OK_ROW]}).encode()
    handler.send_response(200)
    handler.send_header("content-length", str(len(data)))
    handler.end_headers()
    for byte in data[:20]:
        handler.wfile.write(bytes([byte]))
        handler.wfile.flush()
        time.sleep(0.1)
    handler.close_connection = True


def stall_in_body(handler):
    handler.send_response(200)
    handler.send_header("content-length", "500")
    handler.end_headers()
    handler.wfile.flush()
    time.sleep(0.5)
    handler.wfile.write(b"{")
    handler.wfile.flush()
    time.sleep(1.5)
    handler.close_connection = True


def slow_headers(handler):
    handler.wfile.write(b"HTTP/1.1 200 OK\r\n")
    for index in range(8):
        handler.wfile.write(b"X-%d: a\r\n" % index)
        handler.wfile.flush()
        time.sleep(0.1)
    handler.wfile.write(b"Content-Length: 2\r\n\r\n{}")


def truncated(handler):
    handler.send_response(200)
    handler.send_header("content-length", "500")
    handler.end_headers()
    handler.wfile.write(b'{"rows": []}')
    handler.close_connection = True


def chunked(handler):
    handler.send_response(200)
    handler.send_header("transfer-encoding", "chunked")
    handler.end_headers()
    for part in (b'{"rows"', b": []}"):
        handler.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
    handler.wfile.write(b"0\r\n\r\n")


@pytest.fixture
def server(monkeypatch):
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    instance = Server()
    threading.Thread(
        target=instance.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    monkeypatch.setattr(_transport, "API_ROOT", f"{instance.url}/api")
    monkeypatch.setattr(_transport, "ALLOWED_SCHEMES", frozenset({"http", "https"}))
    yield instance
    instance.shutdown()
    instance.server_close()


def user(server=None, expired=False, **kwargs):
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    delta = datetime.timedelta(hours=-1 if expired else 1)
    args = {"refresh_token": REFRESH, "client_id": "id", "client_secret": SECRET,
            "token_uri": f"{server.url}/token" if server else "https://127.0.0.1:1/token",
            "expiry": now + delta, **kwargs}
    return Credentials(TOKEN, **args)


def fetch(credentials, **kwargs):
    args = {"start_date": "2026-06-01", "end_date": "2026-06-01", "scope": "overall",
            "search_type": "web", "dimensions": ["page"], "request_timeout": 1.0,
            "deadline": 20.0, **kwargs}
    return gsc.fetch_search_analytics_result(
        "sc-domain:example.com", credentials=credentials, **args)


def fails(error, credentials, **kwargs):
    with pytest.raises(error) as info:
        fetch(credentials, **kwargs)
    exc = info.value
    assert type(exc) is error
    assert exc.__cause__ is None and exc.__context__ is None
    exposed = "".join((str(exc), repr(exc), repr(vars(exc)), json.dumps(exc.to_dict()),
                       *traceback.format_exception(exc)))
    assert not [secret for secret in SECRETS if secret in exposed]
    return exc


# --- requests ---------------------------------------------------------------

def test_request_and_pagination(server):
    server.script = [reply(body={"rows": [OK_ROW]}), reply(body={"rows": []})]
    result = fetch(user(server), row_limit=1)
    assert (result.row_count, result.page_count, result.request_count) == (1, 2, 2)
    path, headers, body = server.seen[0]
    assert path == "/api/sites/sc-domain%3Aexample.com/searchAnalytics/query"
    assert headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(body)["scope"] == "overall"
    assert [json.loads(b)["startRow"] for _, _, b in server.seen] == [0, 1]


def test_endpoint_matches_the_bundled_google_client():
    from googleapiclient.discovery import build
    service = build("webmasters", "v3", developerKey="k", cache_discovery=False)
    uri = service.searchanalytics().query(siteUrl="https://e.com/a b", body={}).uri
    client = _transport.CredentialsClient(
        None, "https://e.com/a b", _transport.TimeBudget(1, 1, time.monotonic))
    assert uri.split("?")[0] == client._url


@pytest.mark.parametrize("responder", [
    chunked, reply(body=gzip.compress(b'{"rows": []}'), headers=[("content-encoding", "gzip")])])
def test_transfer_formats(server, responder):
    server.script = [responder]
    assert fetch(user(server)).completion_reason == "empty_page"


@pytest.mark.parametrize("responder,expected", [
    (truncated, gsc.TransportError),
    (drop, gsc.TransportError),
    (reply(body=gzip.compress(b"{}")[:-4], headers=[("content-encoding", "gzip")]),
     gsc.TransportError),
    (reply(body=b"<html>"), gsc.MalformedResponseError),
    (reply(body=b""), gsc.MalformedResponseError),
    (reply(body=b"\xff\xfe\xfa"), gsc.MalformedResponseError),
    (reply(body={"error": {"message": LEAK}}), gsc.MalformedResponseError),
    (reply(204, b""), gsc.UnknownApiError),
    (reply(308, b"moved", [("location", "/landed")]), gsc.UnknownApiError),
    (reply(302, b"", [("location", "/landed")]), gsc.UnknownApiError),
    (reply(401, {"error": {"message": LEAK, "errors": [{"reason": LEAK}]}}),
     gsc.AuthenticationError),
    (reply(403, {"error": {"errors": [{"reason": "forbidden"}]}}), gsc.AuthorizationError),
    (reply(429, {}), gsc.RateLimitError),
    (reply(503, LEAK.encode()), gsc.GoogleServerError),
])
def test_each_failure_is_sent_once(server, responder, expected):
    server.script = [responder, reply(), reply()]
    error = fails(expected, user(server))
    assert len(server.seen) == 1
    assert (error.request_count, error.page_count) == (1, 0)


def test_refused_connection(server, monkeypatch):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        monkeypatch.setattr(
            _transport, "API_ROOT", f"http://127.0.0.1:{unused.getsockname()[1]}")
        fails(gsc.TransportError, user(server))


def test_netrc_does_not_replace_the_token(server, monkeypatch, tmp_path):
    netrc = tmp_path / "netrc"
    netrc.write_text("machine 127.0.0.1 login a password b\n")
    monkeypatch.setenv("NETRC", str(netrc))
    server.script = [reply()]
    fetch(user(server))
    assert server.seen[0][1]["authorization"] == f"Bearer {TOKEN}"


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl is required")
def test_untrusted_certificate_is_rejected(server, monkeypatch, tmp_path):
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
         "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    url = server.url.replace("http:", "https:")
    monkeypatch.setattr(_transport, "API_ROOT", url)
    server.script = [reply()]
    fails(gsc.TransportError, user(server))
    assert server.seen == []
    # The same server works once its certificate is trusted.
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(cert))
    assert fetch(user(server)).row_count == 0


# --- time limits ------------------------------------------------------------

@pytest.mark.parametrize("responder", [silent, trickle])
@pytest.mark.parametrize("limits,expected", [
    ({"request_timeout": 0.4}, gsc.RequestTimeoutError),
    ({"request_timeout": 5.0, "deadline": 0.4}, gsc.DeadlineExceededError)])
def test_time_limits(server, responder, limits, expected):
    server.script = [responder]
    started = time.monotonic()
    fails(expected, user(server), **limits)
    assert time.monotonic() - started < 1.2
    assert len(server.seen) == 1


def test_stalled_body_gets_only_the_remaining_time(server):
    server.script = [stall_in_body]
    started = time.monotonic()
    fails(gsc.RequestTimeoutError, user(server), request_timeout=0.8)
    assert time.monotonic() - started < 1.1


def test_transport_has_no_retry_policy():
    session = _transport.SingleSendSession(_transport.TimeBudget(1, 1, time.monotonic))
    for prefix in ("http://", "https://"):
        assert session._session.get_adapter(prefix).max_retries.total == 0


def test_slow_headers_overrun_but_never_succeed(server):
    """Documents the known limitation: headers are bounded only per read."""
    server.script = [slow_headers]
    started = time.monotonic()
    fails(gsc.RequestTimeoutError, user(server), request_timeout=0.4)
    assert time.monotonic() - started > 0.4


def test_very_large_timeouts_are_accepted(server):
    server.script = [reply()]
    assert fetch(user(server), request_timeout=1e300, deadline=1e300).row_count == 0


# --- authentication ---------------------------------------------------------

@pytest.fixture
def no_interaction(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("interactive or credential-file access")
    for target in ("builtins.input", "getpass.getpass", "webbrowser.open", "pickle.load",
                   "pickle.dump", "gsc_api_handler.auth.authorize_creds",
                   "google_auth_oauthlib.flow.InstalledAppFlow.run_local_server"):
        monkeypatch.setattr(target, forbidden)
    monkeypatch.chdir(tmp_path)
    yield
    assert list(tmp_path.iterdir()) == []


def test_refresh_is_non_interactive_and_not_counted(server, no_interaction):
    server.script = [reply(body={"access_token": NEW_TOKEN, "expires_in": 3600}), reply()]
    credentials = user(server, expired=True)
    threads = threading.active_count()
    result = fetch(credentials)
    assert server.paths()[0] == "/token" and len(server.seen) == 2
    assert server.seen[1][1]["authorization"] == f"Bearer {NEW_TOKEN}"
    assert result.request_count == 1
    assert credentials.token == NEW_TOKEN  # refreshed in memory only
    assert threading.active_count() <= threads + 2  # only server handler threads


@pytest.mark.parametrize("error", [
    "invalid_grant", "invalid_rapt"])
def test_rejected_refresh(server, no_interaction, error):
    body = {"error": error, "error_description": LEAK}
    if error == "invalid_rapt":
        body.update(error="invalid_grant", error_subtype="rapt_required")
    server.script = [reply(400, body)]
    failure = fails(gsc.AuthenticationError, user(server, expired=True))
    assert server.paths() == ["/token"]
    assert (failure.request_count, failure.start_row, failure.http_status) == (0, 0, 400)


@pytest.mark.parametrize("secret", ["SECRETACCESSKEY123", "token-with-punctuation",
                                     "sëcret值", "X" * 200])
def test_unknown_refresh_reason_is_not_exposed(server, no_interaction, caplog, secret):
    caplog.set_level(logging.DEBUG)
    server.script = [reply(400, {"error": secret})]
    failure = fails(gsc.AuthenticationError, user(server, expired=True))
    exposed = " ".join((str(failure), repr(failure), repr(vars(failure)),
                        json.dumps(failure.to_dict()),
                        "".join(traceback.format_exception(failure)), caplog.text))
    assert failure.reason is None
    assert failure.request_count == 0
    assert secret not in exposed


def test_unusable_credentials(no_interaction):
    fails(gsc.AuthenticationError, Credentials(None))


def test_token_endpoint_outage_is_a_server_error(server):
    """google-auth itself makes 3 or 4 attempts here; queries are never sent."""
    server.script = [reply(503, {"error": "internal_failure"})] * 4
    failure = fails(gsc.GoogleServerError, user(server, expired=True))
    assert set(server.paths()) == {"/token"} and len(server.seen) in (3, 4)
    assert (failure.request_count, failure.http_status) == (0, 503)


def test_deadline_ends_token_attempts(server):
    server.script = [reply(503, {"error": "internal_failure"})] * 3
    fails(gsc.DeadlineExceededError, user(server, expired=True), deadline=0.5)
    assert server.paths() == ["/token"]


def test_silent_token_endpoint(server):
    server.script = [silent]
    failure = fails(gsc.RequestTimeoutError, user(server, expired=True), request_timeout=0.3)
    assert failure.request_count == 0


def test_refresh_failure_between_pages(server):
    credentials = user(server)

    def expire(handler):
        credentials.expiry = datetime.datetime(2020, 1, 1)
        reply(body={"rows": [OK_ROW]})(handler)

    server.script = [expire, reply(400, {"error": "invalid_grant"})]
    failure = fails(gsc.AuthenticationError, credentials, row_limit=1)
    assert (failure.request_count, failure.page_count, failure.rows_retrieved,
            failure.start_row) == (1, 1, 1, 1)


class SubclassedCredentials(Credentials):
    pass


@pytest.mark.parametrize("make", [
    lambda: "token", lambda: SubclassedCredentials(TOKEN),
    lambda: user(enable_reauth_refresh=True),
    lambda: user(refresh_handler=lambda request, scopes: None)])
def test_unsupported_credentials(make):
    assert fails(gsc.InvalidRequestError, make()).request_count == 0


def test_plain_http_token_uri_is_rejected(server, monkeypatch):
    monkeypatch.setattr(_transport, "ALLOWED_SCHEMES", frozenset({"https"}))
    fails(gsc.InvalidRequestError, user(server, expired=True))
    assert server.seen == []


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl is required")
def test_service_account(server, no_interaction):
    key = subprocess.run(["openssl", "genrsa", "-traditional", "2048"], check=True,
                         capture_output=True, text=True).stdout
    credentials = service_account.Credentials.from_service_account_info({
        "client_email": "x@example.com", "private_key": key,
        "token_uri": f"{server.url}/token"})
    server.script = [reply(body={"access_token": NEW_TOKEN, "expires_in": 3600}), reply()]
    assert fetch(credentials).row_count == 0
    assert server.paths()[0] == "/token"
    assert server.seen[1][1]["authorization"] == f"Bearer {NEW_TOKEN}"


def test_invalid_token_value_is_not_exposed(server):
    credentials = Credentials(f"{TOKEN}\nbad")
    fails(gsc.UnknownApiError, credentials)


def test_logs_do_not_contain_secrets(server, caplog):
    caplog.set_level(logging.DEBUG)
    server.script = [reply(400, {"error": "invalid_grant", "error_description": LEAK})]
    fails(gsc.AuthenticationError, user(server, expired=True))
    server.script = [reply(403, LEAK.encode())]
    fails(gsc.UnknownApiError, user(server))
    assert not [secret for secret in SECRETS if secret in caplog.text]
