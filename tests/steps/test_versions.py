"""Steps for a doc's versions: approve, versions, fetch, verify, and compare.

`pub`, storage and poppler are stand-ins (standins.py): the suite checks
what pubdoc asks of them and what it records, not publet's signatures or
storage itself.
"""

from __future__ import annotations

import datetime
import json
import re
import stat
import subprocess
import sys

import pytest
import yaml
from integrations import storage_token
from integrations.clients.sign_in import Tokens
from pytest_bdd import given, parsers, scenarios, then, when

from pubdoc import storage as pubdoc_storage
from pubdoc.cli import program

from conftest import calls
from standins import POPPLER, PUB, Engine, Storage

scenarios("versions.feature")
scenarios("compare.feature")
scenarios("signoff.feature")
scenarios("sign-in.feature")


@pytest.fixture
def engine():
    server = Engine()
    yield server
    server.close()


@given("storage takes the documents and drafts tenants for the repository")
def documents_and_drafts(repo, env, storage):
    (repo / "pubdoc.yml").write_text(
        f"storage: {{tenant: documents, drafts: documents-drafts, url: \"{storage.url}\"}}\n")
    for name in ("PUBDOC_STORAGE_TOKEN", "PUBDOC_DRAFTS_TOKEN", "PUBDOC_DRAFTS_READ_TOKEN"):
        env[name] = Storage.TOKEN


@given("the engine takes gates for the repository")
def engine_takes(repo, env, engine):
    with (repo / "pubdoc.yml").open("a") as f:
        f.write(f"engine: {{url: \"{engine.url}\"}}\n")
    env["PUBDOC_ENGINE_TOKEN"] = Engine.TOKEN
    env["PUBDOC_ENGINE_READ_TOKEN"] = Engine.READ_TOKEN


@given(parsers.re(r'the reviewer "(?P<subject>[^"]+)" \("(?P<email>[^"]+)"\) (?P<state>approved|declined) gate "(?P<gate>[^"]+)"'))
def reviewer_decided(engine, subject, email, state, gate):
    engine.decided[gate] = {"state": state, "decided_by": {"subject": subject, "email": email,
                                                           "group": "docs-reviewers"}}


@given(parsers.parse('the engine shows gate "{gate}" with another plan text'))
def tampered(engine, gate):
    engine.tampered.add(gate)


@given("the repository's pubdoc.yml names no drafts tenant")
def no_drafts(repo):
    text = (repo / "pubdoc.yml").read_text().replace(", drafts: documents-drafts", "")
    (repo / "pubdoc.yml").write_text(text)


@then("the version's renders are the drafts its candidate made")
def renders_are_drafts(repo, engine):
    plan = json.loads(engine.gates[0]["plan"])
    index = yaml.safe_load((repo / "job-applications/globex/versions/versions.yml").read_text())
    signed = {layout: r["sha256"] for layout, r in index["versions"][0]["renders"].items()}
    assert signed == {r["layout"]: r["sha256"] for r in plan["renders"]}, (signed, plan["renders"])


@then("the drafts are deleted")
def drafts_deleted(storage, engine):
    plan = json.loads(engine.gates[0]["plan"])
    names = {r["name"] for r in plan["renders"]} | {plan["findings"]["url"].rsplit("/", 1)[1]}
    assert set(storage.deleted) == names, (storage.deleted, names)


@then("no draft is deleted")
def none_deleted(storage):
    assert storage.deleted == [], storage.deleted


@pytest.fixture
def storage():
    server = Storage()
    yield server
    server.close()


def executable(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@given("publet's pub is installed")
def pub_installed(fakes):
    executable(fakes / "pub", PUB.replace("#!PYTHON", f"#!{sys.executable}"))


@given("poppler is installed")
def poppler_installed(fakes):
    for name, body in POPPLER.items():
        executable(fakes / name, f"#!/bin/sh\n{body}")


@given(parsers.parse('pub says it is "{first_line}"'))
def pub_version(env, first_line):
    env["PUBDOC_TEST_PUB_VERSION"] = first_line


@given(parsers.parse('storage takes the tenant "{tenant}" for the repository'))
def storage_tenant(repo, env, storage, tenant):
    (repo / "pubdoc.yml").write_text(f"storage: {{tenant: {tenant}, url: \"{storage.url}\"}}\n")
    env["PUBDOC_STORAGE_TOKEN"] = Storage.TOKEN


@given(parsers.parse('a corpus at "{path}" with its signing key'))
def corpus(repo, path):
    where = repo / path
    (where / ".publet").mkdir(parents=True)
    (where / "corpus.json").write_text('{"name": "corpus", "label": "corpus", "bound": 67108864, "parents": []}\n')
    (where / ".publet" / "signing.key").write_bytes(b"a test key, not a real one")
    with (repo / ".gitignore").open("a") as f:
        f.write("/corpus/.publet/\n")


@given(parsers.parse('"{who}" approves'))
def who_approves(env, who):
    env["PUBDOC_APPROVER"] = who


GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org"]


@given("everything is committed")
def committed(repo):
    subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", "change"], check=True, capture_output=True)


@given(parsers.parse('storage serves other bytes for "{layout}" of "{doc}"'))
def storage_tampers(repo, storage, layout, doc):
    index = yaml.safe_load((repo / doc / "versions" / "versions.yml").read_text())
    storage.files[index["versions"][0]["renders"][layout]["sha256"]] = b"%PDF-1.7 something else"


def index(repo, doc):
    return yaml.safe_load((repo / doc / "versions" / "versions.yml").read_text())


@then(parsers.parse('"{doc}" records version {number:d} of "{variant}", approved by "{who}"'))
def records(repo, doc, number, variant, who):
    entry = next(e for e in index(repo, doc)["versions"] if e["variant"] == variant and e["version"] == number)
    assert entry["approved_by"] == who, entry
    assert entry["publet"].startswith(("pub:sha2-256:", "pub:sha2-384:")), entry


@then(parsers.parse('"{doc}"\'s version {number:d} of "{variant}" is a publet named by sha2-384'))
def named_by_sha2_384(repo, doc, number, variant):
    entry = next(e for e in index(repo, doc)["versions"] if e["variant"] == variant and e["version"] == number)
    assert re.fullmatch(r"pub:sha2-384:[a-z2-7]{77}", entry["publet"]), entry


@then(parsers.parse('every object in "{directory}" is named by sha2-384'))
def objects_named_by_sha2_384(repo, directory):
    names = sorted(p.name for p in (repo / directory).glob("*.cbor"))
    assert names, f"no objects in {directory}"
    assert all(re.fullmatch(r"pub_sha2-384_[a-z2-7]{77}\.cbor", n) for n in names), names


@then(parsers.parse('"{doc}"\'s version {number:d} supersedes version {earlier:d}'))
def supersedes(repo, doc, number, earlier):
    versions = {e["version"]: e for e in index(repo, doc)["versions"]}
    assert versions[number]["supersedes"] == versions[earlier]["publet"], versions
    assert [e["version"] for e in index(repo, doc)["versions"]][:2] == [number, earlier]


@then(parsers.parse('"{doc}"\'s renders are in storage with their checksums'))
def renders_stored(repo, storage, doc):
    import hashlib
    for entry in index(repo, doc)["versions"]:
        for render in entry["renders"].values():
            data = storage.files[render["sha256"]]
            assert hashlib.sha256(data).hexdigest() == render["sha256"]
            assert render["url"].startswith(storage.url)


@then(parsers.parse('storage holds {count:d} files'))
def storage_holds(storage, count):
    assert len(storage.files) == count, list(storage.files)


@then(parsers.parse('pub was run in "{where}" with "{args}"'))
def pub_ran(tmp_path, repo, where, args):
    assert ("pub", str(repo / where), args) in calls(tmp_path), calls(tmp_path)


@then(parsers.parse('typst was asked for the creation time {stamp:d}'))
def typst_stamp(tmp_path, stamp):
    assert any(tool == "typst" and f"--creation-timestamp {stamp} " in argv
               for tool, _, argv in calls(tmp_path)), calls(tmp_path)


@given(parsers.parse('the repository\'s corpus is at "{path}"'))
def corpus_at(repo, path):
    with (repo / "pubdoc.yml").open("a") as f:
        f.write(f"corpus: {{path: {path}}}\n")


@given(parsers.parse('the repository trusts the key "{key}"'))
def trusts(repo, key):
    with (repo / "pubdoc.yml").open("a") as f:
        f.write(f"corpus: {{key: \"{key}\"}}\n")


@given(parsers.parse('every object in "{path}" has a byte more'))
def tamper(repo, path):
    for obj in (repo / path).glob("*.cbor"):
        with obj.open("ab") as f:
            f.write(b" ")


def locked_rows(repo):
    return json.loads((repo / "corpus/corpus.lock").read_text())


def object_file(repo, what):
    """The file of the corpus's only `what`: its publet, a claim, or a claim's signature."""
    claim = re.fullmatch(r"(?:(\w+) claim|publet)( signature)?", what)
    rows = {r["slug"]: r["cid"] for r in locked_rows(repo)["publets"]}
    cid = next(c for s, c in rows.items() if s.partition("#")[2] == (claim[1] or ""))
    objects = repo / "corpus/objects"
    if claim[2]:
        return next(p for p in objects.glob("*.cbor")
                    if json.loads(p.read_bytes()).get("body", {}).get("target") == cid)
    return objects / f"{cid.replace(':', '_')}.cbor"


@given(parsers.re(r"the corpus's (?P<what>.+) has a byte more"), target_fixture="touched")
def tamper_one(repo, what):
    path = object_file(repo, what)
    path.write_bytes(path.read_bytes() + b" ")
    return path


@given(parsers.re(r"the corpus's (?P<what>.+) is gone"), target_fixture="touched")
def remove_one(repo, what):
    path = object_file(repo, what)
    path.unlink()
    return path


@then("stderr names that object")
def names_object(result, touched):
    assert touched.stem.replace("_", ":") in result.err.decode(), result


@given("pub publishes the claims unsigned")
def unsigned_claims(env):
    env["PUBDOC_TEST_PUB_UNSIGNED"] = "1"


@given(parsers.parse('corpus.lock says the "{claim}" claim is "{cid}"'))
def relock(repo, claim, cid):
    lock = locked_rows(repo)
    next(r for r in lock["publets"] if r["slug"].endswith(f"#{claim}"))["cid"] = cid
    (repo / "corpus/corpus.lock").write_text(json.dumps(lock))


@given(parsers.parse('corpus.lock first says the "{claim}" claim is "{cid}"'))
def relock_first(repo, claim, cid):
    lock = locked_rows(repo)
    real = next(r for r in lock["publets"] if r["slug"].endswith(f"#{claim}"))
    lock["publets"].insert(0, {**real, "cid": cid})
    (repo / "corpus/corpus.lock").write_text(json.dumps(lock))


@given(parsers.parse('corpus.lock swaps the "{claim}" claims of its two publets'))
def swap_rows(repo, claim):
    lock = locked_rows(repo)
    one, two = (r for r in lock["publets"] if r["slug"].endswith(f"#{claim}"))
    one["cid"], two["cid"] = two["cid"], one["cid"]
    (repo / "corpus/corpus.lock").write_text(json.dumps(lock))


@given(parsers.parse('the newest "{layout}" render of "{doc}" is recorded at "{url}"'), target_fixture="asked")
def recorded_at(repo, storage, layout, doc, url):
    path = repo / doc / "versions" / "versions.yml"
    data = yaml.safe_load(path.read_text())
    host = storage.url.split("://", 1)[1]
    data["versions"][0]["renders"][layout]["url"] = url.replace("{storage}", storage.url).replace("{host}", host)
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return storage.requests


@then("storage was asked for nothing more")
def nothing_more(storage, asked):
    assert storage.requests == asked, storage.requests


@given(parsers.parse('the newest version is dropped from "{doc}"\'s versions.yml'))
def drop_newest(repo, doc):
    path = repo / doc / "versions" / "versions.yml"
    data = yaml.safe_load(path.read_text())
    data["versions"] = data["versions"][1:]
    path.write_text(yaml.safe_dump(data, sort_keys=False))


@given(parsers.parse('pub\'s dates are pinned to "{instant}"'))
def dates_pinned(monkeypatch, instant):
    monkeypatch.setenv("PUB_CREATED", instant)


def _publet_created(repo, doc: str) -> str:
    slug = "doc." + doc.replace("/", ".") + ".engineering"
    return json.loads((repo / "corpus" / "publets" / slug / "publet.json").read_text())["created"]


@then(parsers.parse('the version publet of "{doc}" is dated within a minute of now'))
def publet_dated_now(repo, doc):
    created = _publet_created(repo, doc)
    then_ = datetime.datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.UTC)
    assert abs((datetime.datetime.now(datetime.UTC) - then_).total_seconds()) < 60, created


@then(parsers.parse('the version publet of "{doc}" is dated "{instant}"'))
def publet_dated(repo, doc, instant):
    assert _publet_created(repo, doc) == instant


# The sign-in, run in this process so that it can be a stand-in: pytest gives it no terminal.

@given("the repository makes candidates")
def makes_candidates(repo, engine, storage):
    (repo / "pubdoc.yml").write_text(f"storage: {{tenant: documents, drafts: documents-drafts, url: \"{storage.url}\"}}\n"
                                     f"engine: {{url: \"{engine.url}\"}}\n")


@given("the person's session has ended", target_fixture="pages")
def session_ended(monkeypatch, env):
    """Each sign-in page that was opened; a session that has ended needs one, where one may be."""
    pages = []

    def tokens(_sign_in, _session, start, _service=None):
        if start is None:
            raise storage_token.NotSignedIn("not signed in")
        pages.append(1)
        return Tokens(Storage.TOKEN, "a-refresh-token")

    for name in ("PUBDOC_STORAGE_TOKEN", "PUBDOC_DRAFTS_READ_TOKEN", "PUBDOC_ENGINE_READ_TOKEN"):
        env.pop(name, None)
    monkeypatch.setattr(storage_token, "tokens", tokens)
    monkeypatch.setattr(pubdoc_storage, "_signed_in", None)
    return pages


@pytest.fixture
def in_this_process(monkeypatch, repo, env, capfd, tmp_path):
    def go(argv):
        for name in ("PUBDOC_STORAGE_TOKEN", "GITHUB_TOKEN"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.chdir(repo)
        (tmp_path / "calls.log").unlink(missing_ok=True)
        code = program.run(argv)
        return code, capfd.readouterr()
    return go


@when("the Accept button's command runs", target_fixture="ended")
def accept(repo, in_this_process):
    config = yaml.safe_load((repo / "job-applications/globex/build/review-builder.yaml").read_text())
    assert config["commit_cmd"][1:3] == ["-m", "pubdoc"], config
    return in_this_process(config["commit_cmd"][3:])


@when(parsers.re(r'pubdoc runs here with (?P<args>(?:"[^"]*" ?)+)$'), target_fixture="ended")
def runs_here(in_this_process, args):
    return in_this_process(args.strip().strip('"').split('" "'))


@then(parsers.parse("it ended with {code:d}"))
def ended_with(ended, code):
    assert ended[0] == code, ended


@then(parsers.parse('it said "{text}"'))
def it_said(ended, text):
    assert text in ended[1].err, ended


@then("the sign-in page was opened")
def page_opened(pages):
    assert pages


@then("no sign-in page was opened")
def no_page(pages):
    assert not pages
