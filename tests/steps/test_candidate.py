"""pubdoc candidate, against stand-ins of storage's file routes and the engine's
requests route (standins.py)."""

from __future__ import annotations

import json
import subprocess

import pytest
from pytest_bdd import given, parsers, scenarios, then
from standins import Engine, Storage

scenarios("candidate.feature")

GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org"]


@pytest.fixture
def storage():
    server = Storage()
    yield server
    server.close()


@given("everything is committed")
def committed(repo):
    subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", "change"], check=True, capture_output=True)


@pytest.fixture
def engine():
    server = Engine()
    yield server
    server.close()


@given(parsers.parse('storage takes the drafts tenant "{tenant}" for the repository'))
def drafts_tenant(repo, env, storage, tenant):
    (repo / "pubdoc.yml").write_text(f"storage: {{tenant: documents, drafts: {tenant}, url: \"{storage.url}\"}}\n")
    env["PUBDOC_DRAFTS_TOKEN"] = Storage.TOKEN


@given("the engine takes gates for the repository")
def engine_takes(repo, env, engine):
    with (repo / "pubdoc.yml").open("a") as f:
        f.write(f"engine: {{url: \"{engine.url}\"}}\n")
    env["PUBDOC_ENGINE_TOKEN"] = Engine.TOKEN


@given("the repository's pubdoc.yml names no drafts tenant")
def no_drafts(repo, storage):
    text = (repo / "pubdoc.yml").read_text().replace(", drafts: documents-drafts", "")
    (repo / "pubdoc.yml").write_text(text)


@given("no drafts token is given")
def no_token(env):
    env.pop("PUBDOC_DRAFTS_TOKEN", None)
    env.pop("ACTIONS_ID_TOKEN_REQUEST_URL", None)


@then(parsers.parse("storage holds {count:d} drafts, none kept"))
def drafts_held(storage, count):
    assert len(storage.files) == count, list(storage.files)
    assert storage.kept == [False] * count, storage.kept


@then(parsers.parse('the engine holds {count:d} gates for "{group}", each for {hours:d} hours'))
def gates_held(engine, count, group, hours):
    assert len(engine.gates) == count, engine.gates
    assert all(g["kind"] == "gate" and g["group"] == group and g["hours"] == hours for g in engine.gates), engine.gates


@then("each gate's plan names its renders by the sha256 storage holds them under")
def plans_name_renders(engine, storage):
    for gate in engine.gates:
        plan = json.loads(gate["plan"])
        assert plan["schema"] == "pubdoc-candidate/1", plan
        assert plan["renders"], plan
        for render in plan["renders"]:
            assert render["sha256"] in storage.files, render
            assert f"/documents-drafts/f/{render['sha256']}/" in render["url"], render
        assert plan["findings"]["sha256"] in storage.files, plan
        assert [c["checker"] for c in plan["checks"]] == ["build"], plan


@then(parsers.parse('"{path}" names the gates "{first}" and "{second}"'))
def json_gates(repo, path, first, second):
    made = json.loads((repo / path).read_text())
    assert sorted(g for m in made for g in m["gates"]) == [first, second], made
