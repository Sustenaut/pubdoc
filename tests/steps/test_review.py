"""Steps for `pubdoc review`: the shared ones are conftest's and pubrules's plugin's."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from integrations.clients.links import FakeLinks
from pytest_bdd import given, parsers, scenarios, then, when

from pubdoc import projects, review

scenarios("review.feature")

WARN = {"typst": "PUBDOC_TEST_TYPST_WARN", "Curvenote": "PUBDOC_TEST_NPX_WARN"}


@given(parsers.parse('{tool} warns "{warning}"'))
def tool_warns(env, tool, warning):
    env[WARN[tool]] = warning


@given("codespell is installed")
def codespell_installed(env):
    env["PATH"] = os.pathsep.join([env["PATH"], str(Path(sys.executable).parent)])


def _doc(repo, name):
    project = projects.load(repo / name.split("/")[0] / projects.PROJECT_FILE, [])
    return next(d for d in project.docs if d.label.endswith(name))


@when(parsers.re(r'the links checker reads "(?P<name>[^"]+)" with "(?P<url>[^"]+)" answering (?P<status>\d+)'),
      target_fixture="checked")
def links_failing(repo, monkeypatch, name, url, status):
    monkeypatch.chdir(repo)  # paths are shown from where pubdoc runs, as the command does
    links = FakeLinks({url: int(status)})
    context = review.Context(build=None, tool_versions=None, links=links, links_version="pubint test")
    return {"result": review.run(_doc(repo, name), "links", context), "links": links}


@when(parsers.parse('the links checker reads "{name}" with every link answering'), target_fixture="checked")
def links_answering(repo, monkeypatch, name):
    monkeypatch.chdir(repo)
    links = FakeLinks()
    context = review.Context(build=None, tool_versions=None, links=links, links_version="pubint test")
    return {"result": review.run(_doc(repo, name), "links", context), "links": links}


@when(parsers.parse('the links checker reads "{name}" unchecked, because "{why}"'), target_fixture="checked")
def links_unchecked(repo, monkeypatch, name, why):
    monkeypatch.chdir(repo)
    links = FakeLinks()
    context = review.Context(build=None, tool_versions=None, links=links, links_version="pubint test", unchecked=why)
    return {"result": review.run(_doc(repo, name), "links", context), "links": links}


@when(parsers.parse('the links checker reads "{name}" through the egress of "{node}"'), target_fixture="checked")
def links_through(repo, monkeypatch, name, node):
    monkeypatch.chdir(repo)
    links = FakeLinks()
    context = review.Context(build=None, tool_versions=None, links=links, links_version="pubint test", via=node)
    return {"result": review.run(_doc(repo, name), "links", context), "links": links}


@given(parsers.parse('tailscale says "{node}" is online "{online}" and the exit in use'))
def tailscale_says(fakes, node, online):
    status = {"BackendState": "Running", "Peer": {"nodekey:1": {
        "HostName": node, "DNSName": f"{node}.tail1234.ts.net.", "Online": online == "true",
        "ExitNodeOption": True, "ExitNode": True}}}
    script = fakes / "tailscale"
    script.write_text(f"#!/bin/sh\ncat <<'EOF'\n{json.dumps(status)}\nEOF\n")
    script.chmod(0o755)


@then("the checker asked for nothing")
def asked_nothing(checked):
    assert not checked["links"].resolved, checked["links"].resolved


@then(parsers.parse('the checker\'s result is "{status}"'))
def checker_status(checked, status):
    assert checked["result"].status == status, checked["result"]


@then(parsers.parse('the checker found "{finding}"'))
def checker_found(checked, finding):
    assert finding in checked["result"].findings, checked["result"].findings


@then(parsers.parse('the checker noted "{note}"'))
def checker_noted(checked, note):
    assert note in checked["result"].notes, checked["result"].notes


@then(parsers.parse('the checker asked for "{first}" and "{second}", each once'))
def asked_once(checked, first, second):
    assert sorted(checked["links"].resolved) == sorted([first, second]), checked["links"].resolved


@then(parsers.parse('"{path}" holds one fact for "{doc}" "{checker}" "{status}"'))
def holds_fact(repo, path, doc, checker, status):
    import json
    facts = [json.loads(line) for line in (repo / path).read_text().splitlines()]
    assert len(facts) == 1, facts
    fact = facts[0]
    assert (fact["doc"], fact["checker"], fact["status"]) == (doc, checker, status), fact
    assert set(fact) == {"doc", "checker", "version", "status", "findings", "notes", "advisory", "at", "pubdoc"}, fact
    assert fact["advisory"] is False, fact


@then(parsers.parse('"{path}" holds one advisory fact for "{doc}" "{checker}" "{status}" finding "{finding}"'))
def holds_advisory_fact(repo, path, doc, checker, status, finding):
    import json
    facts = [json.loads(line) for line in (repo / path).read_text().splitlines()]
    assert len(facts) == 1, facts
    fact = facts[0]
    assert (fact["doc"], fact["checker"], fact["status"], fact["advisory"]) == (doc, checker, status, True), fact
    assert fact["findings"] == [finding], fact
    assert not any(n.startswith("advisory:") for n in fact["notes"]), fact
