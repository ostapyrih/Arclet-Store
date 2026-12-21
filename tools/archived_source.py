"""Read one Network-approved private build using the Actions workload identity."""

from contextlib import contextmanager
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from package_limits import GITHUB_BLOB_BYTES, MAX_ARC_BYTES, git_source_limit

GIT_SOURCE_MAX = GITHUB_BLOB_BYTES


AUDIENCE = "arclet-store-builds"
NETWORK_ORIGIN = "https://arclet.ostapyrih.com"
GITHUB_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+actions\.githubusercontent\.com")
GAME_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,26}")
SHA512 = re.compile(r"[a-f0-9]{128}")
JWT = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
BYTE_COUNT = re.compile(r"[1-9][0-9]{0,9}")
RETRYABLE = frozenset({409, 429, 502, 503, 504})
OIDC_ENV = ("ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_ID_TOKEN_REQUEST_TOKEN")
TOKEN_LIMIT = 16 << 10
WORKLOAD_TOKEN_LIMIT = (8 << 10) - len("Bearer ")  # Network authorization header ceiling
CHUNK = 256 << 10


class SourceError(ValueError):
    """Fixed messages only; do not print URL, bearer values or remote content."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def source_bytes(value):
    if not isinstance(value, str) or not BYTE_COUNT.fullmatch(value):
        raise SourceError("invalid archived build byte count")
    result = int(value)
    if not git_source_limit(GIT_SOURCE_MAX) < result <= MAX_ARC_BYTES:
        raise SourceError("archived build byte count is outside its allowed range")
    return result


def source_reference(record):
    if not isinstance(record, dict):
        raise SourceError("invalid archived review source reference")
    number, game, digest = record.get("id"), record.get("game"), record.get("sha512")
    if (type(number) is not int or not 1 <= number <= 9_223_372_036_854_775_807
            or not isinstance(game, str) or not GAME_ID.fullmatch(game)
            or not isinstance(digest, str) or not SHA512.fullmatch(digest)):
        raise SourceError("invalid archived review source reference")
    return number, game, digest


def oidc_url(value):
    if not isinstance(value, str) or not value.isascii() or any(ord(c) < 33 for c in value):
        raise SourceError("invalid GitHub Actions identity URL")
    url = urlsplit(value)
    if (url.scheme != "https" or not GITHUB_HOST.fullmatch(url.netloc)
            or not url.path.startswith("/") or url.path.startswith("//") or url.fragment):
        raise SourceError("invalid GitHub Actions identity URL")
    try:
        if any(name.lower() == "audience" for name, _ in parse_qsl(url.query, max_num_fields=16)):
            raise SourceError("identity URL already specifies an audience")
    except ValueError:
        raise SourceError("invalid GitHub Actions identity query") from None
    query = url.query + ("&" if url.query else "") + urlencode({"audience": AUDIENCE})
    return urlunsplit(url._replace(query=query))


class ArchivedSource:
    """A fresh GET, never a shared checkout, public URL or ambient credential."""

    def __init__(self, value, origin, environment=None):
        self.size = source_bytes(value)
        if origin != NETWORK_ORIGIN:
            raise SourceError("archived build fetch origin is not configured for Arclet Network")
        self.origin = origin
        self.environment = os.environ if environment is None else environment
        # Both endpoints are HTTPS with default certificate/host checks. Never
        # forward a bearer through redirects or environment proxy configuration.
        self.open = build_opener(ProxyHandler({}), NoRedirect()).open

    def _identity(self):
        try:
            url = oidc_url(self.environment.get(OIDC_ENV[0]))
            runner_token = self.environment.get(OIDC_ENV[1], "")
            if not isinstance(runner_token, str) or not 1 <= len(runner_token) <= TOKEN_LIMIT \
                    or not runner_token.isascii() or any(not 33 <= ord(c) <= 126 for c in runner_token):
                raise SourceError("GitHub Actions workload identity is unavailable")
            request = Request(url, headers={
                "Authorization": "Bearer " + runner_token,
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            })
            with self.open(request, timeout=15) as result:
                if result.status != 200:
                    raise SourceError("GitHub Actions identity request failed")
                body = result.read(TOKEN_LIMIT + 1)
            if len(body) > TOKEN_LIMIT:
                raise SourceError("invalid GitHub Actions identity response")
            reply = json.loads(body)
            jwt = reply.get("value") if isinstance(reply, dict) else None
            if not isinstance(jwt, str) or len(jwt) > WORKLOAD_TOKEN_LIMIT or not JWT.fullmatch(jwt):
                raise SourceError("invalid GitHub Actions identity response")
            return jwt
        except HTTPError as exc:
            code = exc.code
            exc.close()
            raise SourceError(f"GitHub Actions identity request: HTTP {code}") from None
        except SourceError:
            raise
        except (URLError, OSError, HTTPException, ValueError):
            raise SourceError("GitHub Actions identity request failed") from None

    def _fetch(self, target, request, digest):
        remaining = self.size
        checksum = hashlib.sha512()
        deadline = time.monotonic() + 8 * 60  # as at source
        with self.open(request, timeout=45) as response:
            if response.status != 200:
                raise SourceError("archived build request failed")
            lengths = response.headers.get_all("Content-Length", [])
            if (lengths != [str(self.size)] or response.headers.get_all("Transfer-Encoding")
                    or response.headers.get_all("Content-Encoding", []) not in ([], ["identity"])):
                raise SourceError("archived build length or transfer encoding differs from the review")
            with target.open("wb") as file:
                while remaining:
                    if time.monotonic() > deadline:
                        raise SourceError("archived build transfer exceeded its time budget")
                    chunk = response.read1(min(CHUNK, remaining))
                    if not chunk:
                        raise SourceError("archived build transfer ended before the approved byte count")
                    checksum.update(chunk)
                    file.write(chunk)
                    remaining -= len(chunk)
        if checksum.hexdigest() != digest:
            raise SourceError("archived build SHA-512 does not match the reviewed build")

    @contextmanager
    def stage(self, record, work):
        number, game, digest = source_reference(record)
        jwt = self._identity()
        request = Request(f"{self.origin}/api/v1/internal/store-builds/{number}/{game}/{digest}", headers={
            "Authorization": "Bearer " + jwt, "Accept": "application/octet-stream", "Accept-Encoding": "identity",
        })
        del jwt
        with tempfile.TemporaryDirectory(prefix="archived-source-", dir=work) as directory:
            target = Path(directory, "approved.arc")
            for attempt in range(5):
                try:
                    self._fetch(target, request, digest)
                    break
                except HTTPError as exc:
                    code = exc.code
                    exc.close()
                    if code in RETRYABLE and attempt < 4:
                        time.sleep(2**attempt)
                        continue
                    raise SourceError(f"archived build request: HTTP {code}") from None
                except (URLError, OSError, HTTPException):
                    raise SourceError("archived build transfer failed") from None
            yield target
