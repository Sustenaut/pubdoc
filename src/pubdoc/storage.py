"""storage.sustenaut.eu's file routes, as pubdoc uses them: upload a render
to a tenant, where it is named by its SHA-256, and fetch it back.

A token is $PUBDOC_STORAGE_TOKEN, else $GITHUB_TOKEN, else the signed-in
storage token of the person at this machine: the one `integrations
storage-token` keeps, from pubint in this process. The first time, and a day
after signing in, that opens the team sign-in in a browser, where one may open
(`browser`); then it only refreshes. Its access token lasts five minutes, so pubdoc keeps it four and
then asks again. $PUBDOC_STORAGE_TOKEN takes any token storage accepts, such
as a workflow's OpenID Connect token. $GITHUB_TOKEN stays until storage stops
taking GitHub tokens for its tenants, and goes with that step.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from importlib import metadata
from pathlib import Path

from pubcli import BadData, Denied, Failure, No, Unavailable

from .errors import Stopped


class StorageError(Stopped):
    kind = Unavailable


# The signed-in access token lasts 300 s; one older than this is asked for again.
KEEP = 240.0
_signed_in: tuple[str, float] | None = None
# Whether a sign-in may open a browser here. The command line says so: only where a person is at the
# terminal, or asked for it (approve --sign-in), so a program never opens a page on someone's screen.
browser = False


def token() -> str:
    for name in ("PUBDOC_STORAGE_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(name):
            return os.environ[name]
    return person()


def person() -> str:
    """The signed-in person's own token, asked for again once it is four minutes old."""
    global _signed_in
    now = time.monotonic()
    if _signed_in is None or now - _signed_in[1] >= KEEP:
        _signed_in = (signed_in(), now)
    return _signed_in[0]


def signed_in() -> str:
    """The person's storage access token, through the team sign-in: refreshed from
    the session `integrations storage-token` keeps, or after a sign-in in a browser.
    pubint is imported here, only where no token is set."""
    from integrations import storage_token as st
    from integrations.calls import Caller, IntegrationError
    from integrations.clients.sign_in import SignIn

    def say(line: str) -> None:
        print(line, file=sys.stderr, flush=True)

    sign_in = SignIn(Caller("pubdoc", "storage"), st.CLIENT, st.ISSUER)
    try:
        found = st.tokens(sign_in, st.Session(st.state_file(), sign_in),
                          (lambda: st.in_browser(sign_in, say)) if browser else None)
    except (st.NotSignedIn, st.UnsafeFile, st.SignInFailed, IntegrationError) as e:
        raise StorageError(*no_sign_in("storage", "storage-token", e)) from None
    if not found.claims.get("access"):
        say(f"pubdoc: {found.claims.get('email', 'you')} holds no storage role: a controller gives one on "
            f"{st.ISSUER}/access")
    return found.access_token


def no_sign_in(service: str, command: str, e: Exception) -> tuple[str, type[Failure]]:
    """What to say, and the kind of failure, when the sign-in for `service` gave no token."""
    from integrations.calls import IntegrationError
    from integrations.storage_token import NotSignedIn

    if isinstance(e, NotSignedIn):
        return f"{service} sign-in: you are not signed in: run `integrations {command}` at a terminal", Denied
    return f"{service} sign-in: {e}", Unavailable if isinstance(e, IntegrationError) else Denied


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token to wherever it points: refuse it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirected to {newurl}, not followed", headers, fp)


def _agent() -> str:
    try:
        return f"pubdoc/{metadata.version('pubdocrules')}"
    except metadata.PackageNotFoundError:  # a checkout run without installing
        return "pubdoc"


_OPENER = urllib.request.build_opener(_NoRedirect)
# Every request names pubdoc: storage's edge (Cloudflare) refuses urllib's
# own Python-urllib/<version> with a 403 (error code 1010).
_OPENER.addheaders = [("User-Agent", _agent())]


def _request(request: urllib.request.Request, auth: str | None) -> bytes:
    if auth:
        request.add_header("Authorization", f"Bearer {auth}")
    try:
        with _OPENER.open(request, timeout=120) as answer:
            return answer.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise StorageError(f"{request.get_method()} {request.full_url}: {e.code} {detail}") from None
    except urllib.error.URLError as e:
        raise StorageError(f"{request.get_method()} {request.full_url}: {e.reason}") from None


def upload(base: str, tenant: str, name: str, data: bytes, label: str, *, kept: bool = True,
           auth: str | None = None) -> str:
    """Store `data` in `tenant`, kept for good unless `kept` is False (a draft,
    which the tenant's expiry removes), and return its address. `auth` is the
    token, else token()'s. Refuses an answer naming any other content than
    `data`'s."""
    boundary = uuid.uuid4().hex
    parts = []
    for field, value in (("name", name), ("label", label[:200]), ("kept", "true" if kept else "false")):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                 "Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    request = urllib.request.Request(f"{base}/{tenant}/files", data=b"".join(parts), method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    answer = json.loads(_request(request, auth or token()))
    if answer.get("id") != sha256(data):
        raise StorageError(f"storage stored {name} as {answer.get('id')}, not as its sha256 {sha256(data)}")
    return f"{base}{answer['url']}"


def within(url: str, base: str) -> bool:
    """Whether `url` is under `base` (a tenant's address, such as
    https://storage.sustenaut.eu/documents/): the same scheme, host and port,
    no user or password, and a path that stays under base's once . and ..
    are resolved. Only then does a request carry the token."""
    u, b = urllib.parse.urlsplit(url), urllib.parse.urlsplit(base)
    if u.username or u.password or u.query or u.fragment or "%" in u.path:
        return False
    if (u.scheme, u.hostname, u.port) != (b.scheme, b.hostname, b.port):
        return False
    path, prefix = posixpath.normpath(u.path), posixpath.normpath(b.path)
    if path != u.path:  # a . or .. segment, or a doubled /
        return False
    return path.startswith(prefix.rstrip("/") + "/")


def download(url: str, expected: str, base: str, auth: str | None = None) -> bytes:
    """The file at `url`, refused unless it is under `base`, the tenant the
    project names (so the token goes nowhere else), and unless its SHA-256
    is `expected`. `auth` is the token, else token()'s."""
    if not within(url, base):
        raise StorageError(f"{url} is not in the project's storage tenant, {base}: not fetched", BadData)
    data = _request(urllib.request.Request(url), auth or token())
    if sha256(data) != expected:
        raise StorageError(f"{url} is not the file recorded: its sha256 is {sha256(data)}, not {expected}", No)
    return data


def delete(url: str, base: str, auth: str) -> None:
    """Remove the file at `url` (a draft, once its version is signed), refused unless it is
    under `base`, so the token goes nowhere else."""
    if not within(url, base):
        raise StorageError(f"{url} is not in {base}: not deleted", BadData)
    _request(urllib.request.Request(url, method="DELETE"), auth)


def save(url: str, expected: str, base: str, target: Path) -> Path:
    target.write_bytes(download(url, expected, base))
    return target
