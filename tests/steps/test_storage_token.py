"""Steps for where pubdoc's storage token comes from (storage.token()), run in this
process with pubint's sign-in stood in: no browser and no network."""

from __future__ import annotations

import pytest
from integrations import storage_token
from integrations.clients.sign_in import Tokens
from pytest_bdd import given, parsers, scenarios, then, when

from pubdoc import storage

scenarios("storage_token.feature")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def sign_in(monkeypatch):
    """The stand-in sign-in: what it gives, or the failure it raises, and how often it was asked."""
    state = {"asked": 0, "gives": None, "fails": None}

    def tokens(sign_in, session, start, service=None):
        state["asked"] += 1
        if state["fails"]:
            raise storage_token.SignInFailed(state["fails"])
        return Tokens(state["gives"], "a-refresh-token")

    monkeypatch.setattr(storage_token, "tokens", tokens)
    monkeypatch.setattr(storage, "_signed_in", None)
    return state


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(storage, "time", c)
    return c


@pytest.fixture
def asked():
    return {}


@given(parsers.parse('PUBDOC_STORAGE_TOKEN is "{value}"'))
def token_set(monkeypatch, sign_in, value):
    monkeypatch.setenv("PUBDOC_STORAGE_TOKEN", value)


@given("no storage token is set")
def none_set(monkeypatch, sign_in, clock, tmp_path):
    monkeypatch.delenv("PUBDOC_STORAGE_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


@given(parsers.parse('the sign-in gives "{value}"'))
def gives(sign_in, value):
    sign_in["gives"] = value


@given(parsers.parse('the sign-in fails with "{message}"'))
def fails(sign_in, message):
    sign_in["fails"] = message


@when("pubdoc asks for a storage token")
def ask(asked):
    try:
        asked["token"] = storage.token()
    except storage.StorageError as e:
        asked["error"] = str(e)


@when(parsers.parse("{seconds:d} seconds pass"))
def time_passes(clock, seconds):
    clock.now += seconds


@then(parsers.parse('the token is "{value}"'))
def token_is(asked, value):
    assert asked.get("token") == value, asked


@then(parsers.re(r"the sign-in was asked (?P<times>\d+) times?"))
def asked_times(sign_in, times):
    assert sign_in["asked"] == int(times), sign_in


@then(parsers.parse('it fails with a storage error that mentions "{text}"'))
def fails_with(asked, text):
    assert text in asked.get("error", ""), asked
