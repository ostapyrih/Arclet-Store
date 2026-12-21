"""Test the actual HTTPS/OIDC client against ephemeral loopback services."""

from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from archived_source import ArchivedSource, GIT_SOURCE_MAX, NETWORK_ORIGIN, SourceError, oidc_url


ISSUER_HOST = "pipelinesghubeus1.actions.githubusercontent.com"
NETWORK_HOST = "arclet.ostapyrih.com"
RUNNER_TOKEN = "test-runner-identity"
WORKLOAD_TOKEN = "fake.header.signature"
WORKFLOW_REF = "ostapyrih/Arclet-Store/.github/workflows/publish.yml@refs/heads/main"


@contextmanager
def mock_workload(root, package, record, *, status=None, headers=None, provider_body=None):
    """Both TLS peers use real host checks with a local test-only certificate."""
    key, cert = root/"test-https.key", root/"test-https.cert"
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048",
                    "-keyout", str(key), "-out", str(cert), "-days", "1",
                    "-subj", f"/CN={NETWORK_HOST}",
                    "-addext", f"subjectAltName=DNS:{ISSUER_HOST},DNS:{NETWORK_HOST}"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    actual_size = package.stat().st_size
    exact = f"/api/v1/internal/store-builds/{record['id']}/{record['game']}/{record['sha512']}"
    calls = []

    class Service(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            host = self.headers["Host"]
            path = urlsplit(self.path)
            auth = self.headers["Authorization"]
            calls.append((host, path.path, auth))
            if host == ISSUER_HOST:
                if auth != f"Bearer {RUNNER_TOKEN}" or parse_qs(path.query) != {
                    "api-version": ["2.0"], "audience": ["arclet-store-builds"],
                }:
                    self.send_error(403)
                    return
                body = provider_body if provider_body is not None else json.dumps(
                    {"value": WORKLOAD_TOKEN}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if host != NETWORK_HOST or path.path != exact or path.query or auth != f"Bearer {WORKLOAD_TOKEN}":
                self.send_error(403)
                return
            code = status.pop(0) if status else 200
            self.send_response(code)
            if code in {301, 302, 307}:
                self.send_header("Location", f"https://{ISSUER_HOST}/redirect-was-followed")
            if code == 200:
                for name, value in (headers if headers is not None else [
                    ("Content-Length", str(actual_size)), ("Cache-Control", "private, no-store"),
                ]):
                    self.send_header(name, value)
            self.end_headers()
            if code == 200:
                try:
                    with package.open("rb") as source:
                        while chunk := source.read(256 << 10):
                            self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
                    pass  # the client rejects an incorrect-length response before downloading it

    server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    getaddrinfo = socket.getaddrinfo

    def local_dns(host, port, *args, **kw):
        if host not in {ISSUER_HOST, NETWORK_HOST} or port != 443:
            raise OSError("off-fixture test network disabled")
        return getaddrinfo("127.0.0.1", server.server_port, *args, **kw)

    try:
        # Keep production URL and TLS hostname validation intact; substitute
        # only address resolution and the fresh local trust certificate.
        with patch.object(socket, "getaddrinfo", side_effect=local_dns), patch.dict(os.environ, {
            "ACTIONS_ID_TOKEN_REQUEST_URL": f"https://{ISSUER_HOST}/oidc?api-version=2.0",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": RUNNER_TOKEN,
            "ARCLET_STORE_SOURCE_ORIGIN": NETWORK_ORIGIN,
            "ARCLET_STORE_ARCHIVED_SOURCE_BYTES": str(actual_size),
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REF_PROTECTED": "true",
            "GITHUB_REPOSITORY": "ostapyrih/Arclet-Store",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_WORKFLOW_REF": WORKFLOW_REF,
            "HTTPS_PROXY": "https://must-not-forward-credentials.invalid:443",
            "SSL_CERT_FILE": str(cert),
        }):
            yield calls
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


class ArchiveClient(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.package = self.root/"input"
        self.package.write_bytes(b"fixture")
        self.record = {"id": 4, "game": "fixture", "sha512": "a"*128}
        self.size = str(GIT_SOURCE_MAX+1)

    def test_origin_audience_and_byte_count_are_pinned(self):
        for origin in ("", "http://arclet.ostapyrih.com", NETWORK_ORIGIN+":443",
                       NETWORK_ORIGIN+"/path", NETWORK_ORIGIN+".invalid", NETWORK_ORIGIN+"@other.test"):
            with self.subTest(origin=origin), self.assertRaisesRegex(SourceError, "origin"):
                ArchivedSource(self.size, origin)
        self.assertEqual(ArchivedSource("134217729", NETWORK_ORIGIN).size, 134217729)
        for size in ("104857600", "4294967296", "0110000000", "12600e4", " 126000000"):
            with self.subTest(size=size), self.assertRaises(SourceError):
                ArchivedSource(size, NETWORK_ORIGIN)
        for target in ("https://actions.githubusercontent.com.evil.example/token",
                       "https://user@fake.actions.githubusercontent.com/oidc",
                       "https://fake.actions.githubusercontent.com:443/oidc",
                       "http://fake.actions.githubusercontent.com/oidc",
                       "https://fake.actions.githubusercontent.com/oidc?audience=other",
                       "https://fake.actions.githubusercontent.com/oidc?%61udience=other"):
            with self.subTest(target=target), self.assertRaises(SourceError):
                oidc_url(target)
        self.assertIn("audience=arclet-store-builds", oidc_url(f"https://{ISSUER_HOST}/oidc?a=b"))

    def test_rejects_bad_reference_before_issuing_token(self):
        source = ArchivedSource(self.size, NETWORK_ORIGIN)
        with patch.object(source, "_identity") as identity:
            for field, value in [("id", True), ("id", 1<<63), ("game", "../anything"), ("sha512", "A"*128)]:
                with self.subTest(field=field), self.assertRaisesRegex(SourceError, "reference"):
                    with source.stage(dict(self.record, **{field:value}), self.root):
                        self.fail("source staged for invalid reference")
            identity.assert_not_called()

    def test_http_retry_boundary_and_redirect_does_not_forward_bearer(self):
        for code in (302, 401, 403, 404):
            with self.subTest(code=code), mock_workload(self.root,self.package,self.record,status=[code]) as calls:
                with self.assertRaisesRegex(SourceError, f"HTTP {code}"):
                    with ArchivedSource(self.size, NETWORK_ORIGIN).stage(self.record, self.root):
                        self.fail("unauthorized source staged")
                self.assertEqual(len(calls),2)
                self.assertEqual([x[-1] for x in calls], [f"Bearer {RUNNER_TOKEN}", f"Bearer {WORKLOAD_TOKEN}"])
                self.assertFalse(any("redirect-was-followed" in route for _,route,_ in calls))
        with mock_workload(self.root,self.package,self.record,status=[409, 429, 502, 503, 504]) as calls:
            with patch("archived_source.time.sleep") as wait, self.assertRaisesRegex(SourceError, "HTTP 504"):
                with ArchivedSource(self.size, NETWORK_ORIGIN).stage(self.record, self.root):
                    self.fail("unavailable source eventually staged")
            self.assertEqual([call.args for call in wait.call_args_list], [(1,), (2,), (4,), (8,)])
            self.assertEqual(len(calls),6)

    def test_rejects_invalid_length_encoding_truncated_and_wrong_sha(self):
        cases = [
            ([("Content-Length", "7")], "length or transfer encoding"),
            ([("Content-Length", self.size), ("Content-Length", self.size)], "length or transfer encoding"),
            ([("Content-Length", self.size), ("Content-Encoding","gzip")], "length or transfer encoding"),
            ([("Content-Length", self.size), ("Transfer-Encoding", "chunked")], "length or transfer encoding"),
            ([("Content-Length", self.size)], "before the approved byte count"),
        ]
        for headers, problem in cases:
            with self.subTest(headers=headers), mock_workload(self.root,self.package,self.record,headers=headers) as calls:
                with self.assertRaisesRegex(SourceError,problem):
                    with ArchivedSource(self.size,NETWORK_ORIGIN).stage(self.record,self.root):
                        self.fail("unvalidated source staged")
                self.assertEqual(len(calls),2)
                self.assertFalse(list(self.root.glob("archived-source-*")))
        with mock_workload(self.root,self.package,self.record):
            # A small real TLS fixture reaches the digest path; the default
            # 100 MiB lower limit is separately exercised by exact-size CLI.
            with patch("archived_source.GIT_SOURCE_MAX", 0), self.assertRaisesRegex(SourceError, "SHA-512"):
                with ArchivedSource("7",NETWORK_ORIGIN).stage(self.record,self.root):
                    self.fail("wrong digest staged")
            self.assertFalse(list(self.root.glob("archived-source-*")))

    def test_bad_oidc_payload_never_reaches_network(self):
        with mock_workload(self.root,self.package,self.record,provider_body=b'{"value":"not a jwt"}') as calls:
            with self.assertRaisesRegex(SourceError,"identity response"):
                with ArchivedSource(self.size,NETWORK_ORIGIN).stage(self.record,self.root):
                    self.fail("bad workload identity accepted")
        self.assertEqual(len(calls),1)


if __name__ == "__main__":
    unittest.main()
