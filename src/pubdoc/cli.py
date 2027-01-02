"""pubdoc's command line, built with pubcli: `pubdoc --help` lists the commands a person or an LLM
runs, and `pubdoc --describe` every command, with what it takes, writes and is for.

A document project is a directory holding a project.yml, anywhere in a
repository; each doc in it is a directory of MyST parts beside that file
(projects.py says how). `build` stages a doc's parts and the shared parts
they start from in the doc's build/, writes the MyST configuration for
every variant and layout there from project.yml, runs the pinned
Curvenote, then `typst compile` on each Typst export, and runs each
exporter layout. Everything it writes stays in the doc's build/, which
ignores itself.
"""

from __future__ import annotations

import dataclasses
import datetime
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from importlib import metadata, resources
from pathlib import Path
from typing import Any, NoReturn

import yaml
from pubcli import BadData, Command, Context, Denied, Failure, No, NoInput, Program, Unavailable, UsageError

from . import compare, corpus, projects, registry, review, settings, storage, versions
from .errors import Stopped
from .projects import BUILD, VERSIONS, Doc, Problem, Project, Render

CURVENOTE_VERSION = "0.17.2"
# Curvenote pins none of the ~1,100 packages under it, so npm takes each one's
# newest version as of this instant, not one published minutes before a build.
# Move it with CURVENOTE_VERSION, or for a security fix below it, to a day at
# least three days past, as the fleet waits for any new package.
CURVENOTE_BEFORE = "2026-12-21T23:59:59Z"
LAUNCHER = "pubdoc"
# The distribution: PyPI's "pubdoc" is another project, so pubdoc's is
# pubdocrules. The package, the command and the repository stay pubdoc.
DISTRIBUTION = "pubdocrules"
WHEEL_URL = "https://github.com/Sustenaut/pubdoc/releases/download/v{version}/pubdocrules-{version}-py3-none-any.whl"
# The launcher's pin, one requirement line beside it, where pubrules's nightly
# moves it to pubdoc's latest release like any other release wheel pin.
PIN = "requirements-pubdoc.txt"
# Inside a doc's build/: pubdoc's MyST plugins, and the staged sources Curvenote builds.
PLUGINS, SOURCES = "plugins", "src"
# The example template new-project copies into a new project, as templates/plain.
EXAMPLE_TEMPLATE = Path("templates") / "plain"
IGNORE_ALL = "# Written by pubdoc: everything here is built, never committed.\n*\n"


def version() -> str:
    try:
        return metadata.version(DISTRIBUTION)
    except metadata.PackageNotFoundError:  # a checkout run without installing
        return "0+unknown"


# Who a command is for (pubcli's RULES.md, CLI-02). What a command runs decides, not only what it
# writes: preview's page has a button that signs with the person's key.
ANYONE, PERSON, MACHINE = ("person", "llm"), ("person",), ("machine",)
SIGN_IN = ("the storage sign-in of the person at this machine, whose page opens only where there is a terminal; "
           "anywhere else, run `integrations storage-token` first")

program = Program(
    "pubdoc", version(), summary="Check, build, preview and approve the document projects in a repository.",
    examples=["pubdoc check", "pubdoc build job-applications/acme"],
    docs="https://github.com/Sustenaut/pubdoc#readme", issues="https://github.com/Sustenaut/pubdoc/issues")


def command(path: str, **kw: Any) -> Callable[[Callable[[Context], int]], Command]:
    """`program.command`, whose handler's own errors end with pubcli's exit code for their kind."""
    made = program.command(path, **kw)

    def take(handler: Callable[[Context], int]) -> Command:
        @functools.wraps(handler)
        def run(ctx: Context) -> int:
            try:
                return handler(ctx)
            except Stopped as stopped:
                raise stopped.failure() from None
        return made(run)
    return take


def die(message: str, kind: type[Failure] = No) -> NoReturn:
    raise Stopped(message, kind)


def resolve_typst() -> str:
    """typst on PATH, else a local build at ~/git/typst. Curvenote runs typst
    itself too, so its directory goes onto PATH for child processes."""
    found = shutil.which("typst")
    local = Path.home() / "git/typst/target/release/typst"
    if not found and os.access(local, os.X_OK):
        found = str(local)
    if not found:
        die("no 'typst' on PATH and no build at ~/git/typst/target/release/typst.\n"
            "Install typst (https://typst.app), or build it from ~/git/typst:\n"
            "  cargo build --release -p typst-cli --features typst-kit/vendor-openssl", Unavailable)
    os.environ["PATH"] = f"{Path(found).parent}{os.pathsep}{os.environ.get('PATH', '')}"
    return found


def need(name: str, hint: str) -> str:
    found = shutil.which(name)
    if not found:
        die(f"no '{name}' on PATH; {hint}", Unavailable)
    return found


def write_if_changed(path: Path, data: bytes) -> None:
    """Rewrite only a file that differs, so a running preview sees no churn."""
    if not path.is_file() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def mirror(wanted: dict[Path, bytes], target: Path) -> Path:
    """Make `target` hold exactly `wanted`, rewriting only the files that differ."""
    for rel, data in wanted.items():
        write_if_changed(target / rel, data)
    if target.is_dir():
        for path in sorted(target.rglob("*"), reverse=True):
            rel = path.relative_to(target)
            if (path.is_file() or path.is_symlink()) and rel not in wanted:
                path.unlink()
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
    return target


def packaged(directory: str) -> dict[Path, bytes]:
    """Every file of one of pubdoc's package data directories, by its path in it."""
    wanted: dict[Path, bytes] = {}
    stack = [(resources.files("pubdoc") / directory, Path())]
    while stack:
        node, prefix = stack.pop()
        for child in node.iterdir():
            if child.is_dir():
                stack.append((child, prefix / child.name))
            else:
                wanted[prefix / child.name] = child.read_bytes()
    return wanted


def install_plugins(target: Path) -> Path:
    """Make `target` hold exactly this release's MyST plugins."""
    return mirror(packaged("plugins"), target)


def curvenote(*args: str) -> list[str]:
    return [need("npx", "install Node.js (https://nodejs.org)"), "--yes",
            f"--before={CURVENOTE_BEFORE}", f"curvenote@{CURVENOTE_VERSION}", *args]


# Projects and docs -------------------------------------------------------

def report(problems: list[Problem]) -> None:
    for problem in problems:
        print(f"pubdoc: {problem}", file=sys.stderr)


def load_checked(file: Path) -> tuple[Project | None, list[Problem], list[str]]:
    problems: list[Problem] = []
    project = projects.load(file, problems)
    notes: list[str] = []
    if project:
        found, notes = projects.check(project)
        problems.extend(found)
    return project, problems, notes


def project_or_die(file: Path) -> Project:
    project, problems, _ = load_checked(file)
    if problems or not project:
        report(problems)
        die(f"{projects.shown(file)} has {len(problems)} problem(s); see `pubdoc check`", BadData)
    return project


def target(name: str) -> tuple[Project, list[Doc]]:
    """A project directory (all its docs) or one doc directory of it."""
    path = Path(name).resolve()
    if (path / projects.PROJECT_FILE).is_file():
        project = project_or_die(path / projects.PROJECT_FILE)
        if not project.docs:
            die(f"{name} has no docs", NoInput)
        return project, project.docs
    if (path.parent / projects.PROJECT_FILE).is_file():
        project = project_or_die(path.parent / projects.PROJECT_FILE)
        for doc in project.docs:
            if doc.path == path:
                return project, [doc]
        die(f"{name} is no doc of {projects.shown(project.path)}: it holds no doc.yml and no part file", UsageError)
    die(f"{name} is not a doc or a project: no project.yml in it or the directory above", UsageError)


def one_doc(name: str) -> Doc:
    _, docs = target(name)
    if len(docs) != 1:
        die(f"{name} is a project; name one of its docs: {', '.join(d.label for d in docs)}", UsageError)
    return docs[0]


def pick(doc: Doc, variant: str | None, layout: str | None) -> Render:
    """The PDF render named, or the doc's only one where a choice is left out."""
    renders = [r for r in doc.renders(variant, layout) if r.spec["format"] == "pdf"]
    if len(renders) == 1:
        return renders[0]
    if not renders:
        die(f"{doc.label} has no PDF layout for {variant or 'any variant'} and {layout or 'any layout'}", UsageError)
    choices = sorted({f"{r.variant} {r.layout}" for r in renders})
    die(f"{doc.label} has {len(renders)} PDF renders ({', '.join(choices)}); name the variant and layout", UsageError)


# Building ----------------------------------------------------------------

def doc_files(doc: Doc) -> dict[Path, bytes]:
    """The doc's files and those of the shared parts it starts from, by
    their path in the project, so a part's MyST include of ../shared/...
    resolves the same when staged."""
    project = doc.project
    wanted: dict[Path, bytes] = {}
    sources = [doc.path] + sorted({project.shared_dir(part) for part in project.config["parts"]
                                  if project.shared_dir(part)})
    for source in sources:
        if not source.is_dir():
            continue
        rel = source.relative_to(project.path)
        for here, dirs, files in os.walk(source):
            dirs[:] = [d for d in dirs if not (Path(here) == doc.path and d in (BUILD, VERSIONS))
                       and not d.startswith(".")]
            for f in files:
                path = Path(here) / f
                wanted[rel / path.relative_to(source)] = path.read_bytes()
    return wanted


def fonts() -> Path:
    """The fonts pubdoc carries (fonts/README.md): typst sees these alone."""
    return Path(str(resources.files("pubdoc") / "fonts"))


def typst_env() -> dict[str, str]:
    """The environment Curvenote runs in: its own typst, which compiles the
    export too, sees pubdoc's fonts alone, as pubdoc's typst does, so neither
    depends on the fonts a machine has (nor warns of one it lacks)."""
    return {**os.environ, "TYPST_FONT_PATHS": str(fonts()), "TYPST_IGNORE_SYSTEM_FONTS": "true"}


def typst_fonts() -> list[str]:
    return ["--ignore-system-fonts", "--font-path", str(fonts())]


def myst_config(doc: Doc, root: Path, toc: list[Path], renders: list[Render],
                date: str | None = None) -> bytes:
    """A myst.yml in `root` whose table of contents is `toc` and which
    exports each render. An export through the table of contents, not one
    naming its `article:`, nests a part's headings under its title (# is a
    level-2 heading), as the templates expect."""
    installed = os.path.relpath(doc.path / BUILD / PLUGINS, root)
    plugins = [str(Path(installed) / "annotations.mjs")]
    # pub-plugin.mjs needs the repository's publets-local.json, found upwards.
    if any((d / "publets-local.json").is_file() for d in [doc.path, *doc.path.parents]):
        plugins.insert(0, str(Path(installed) / "pub-plugin.mjs"))
    exports = [{"format": "typst",
                "template": os.path.relpath(doc.project.template_dir(r.spec["template"]), root),
                "output": os.path.relpath(r.typst_source, root)}
               for r in renders]
    project = {"plugins": plugins, "toc": [{"file": str(f)} for f in toc], "exports": exports}
    if date:
        # The doc's date, which a template prints, unless a part sets its own.
        project["date"] = date
    myst = {"version": 1, "project": project, "site": {"nav": []}}
    return ("# Written by pubdoc from project.yml: do not edit.\n"
            + yaml.safe_dump(myst, sort_keys=False)).encode()


def stage(doc: Doc, renders: list[Render], date: str | None = None) -> dict[Path, list[Render]]:
    """Stage one MyST project per part file the Typst renders use, in
    build/src/<file>/, each holding the doc's files and its shared parts and
    a myst.yml whose table of contents is that one file. Curvenote builds a
    project's exports from its table of contents, so a project per file is
    what lets each render take its own variant of a part."""
    files = doc_files(doc)
    src = doc.path / BUILD / SOURCES
    groups: dict[Path, list[Render]] = {}
    for r in renders:
        if "template" in r.spec:
            groups.setdefault(r.source.relative_to(doc.project.path), []).append(r)
    wanted: dict[Path, bytes] = {}
    staged: dict[Path, list[Render]] = {}
    for article, group in groups.items():
        name = Path(".".join(article.with_suffix("").parts))
        for rel, data in files.items():
            wanted[name / rel] = data
        wanted[name / "myst.yml"] = myst_config(doc, src / name, [article], group, date)
        staged[src / name] = group
    mirror(wanted, src)
    return staged


def stage_site(doc: Doc) -> Path:
    """One MyST project of every part file the doc's renders use, for a live site."""
    site = doc.path / BUILD / "site"
    wanted = doc_files(doc)
    toc = sorted({r.source.relative_to(doc.project.path) for r in doc.renders()})
    wanted[Path("myst.yml")] = myst_config(doc, site, toc, [])
    return mirror(wanted, site)


def prepare(doc: Doc) -> Path:
    out = doc.path / BUILD
    write_if_changed(out / ".gitignore", IGNORE_ALL.encode())
    return install_plugins(out / PLUGINS)


def call(argv: list[str], log: list[str] | None, cwd: Path | None = None, stdout=None,
         env: dict[str, str] | None = None) -> int:
    """Run a build step. What it says goes to stderr, as stdout is pubdoc's own
    result; with `log`, it goes there, so a checker can read its warnings."""
    if log is None:
        return subprocess.call(argv, cwd=cwd, stdout=stdout or sys.stderr, env=env)
    done = subprocess.run(argv, cwd=cwd, stdout=stdout or subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          check=False, env=env)
    log.extend(part for part in (done.stdout if stdout is None else None, done.stderr) if part)
    return done.returncode


def build(doc: Doc, typst: str, variant: str | None = None, layout: str | None = None,
          timestamp: int | None = None, date: str | None = None, log: list[str] | None = None) -> str | None:
    """Build every render of `doc`, or those named: None when all were
    built, else why one was not. With `timestamp`, each PDF says it was made
    then, so the same sources and tools make the same bytes. With `log`,
    the tools' output is kept there instead of shown."""
    renders = doc.renders(variant, layout)
    if not renders:
        return f"{doc.label} has nothing to build for {variant or 'any variant'} and {layout or 'any layout'}"
    plugins = prepare(doc)
    for src, group in stage(doc, renders, date).items():
        if call(curvenote("build", "--typst"), log, cwd=src, env=typst_env()) != 0:
            return f"curvenote build failed for {doc.label}"
        for r in group:
            typ = r.typst_source
            stamp = ["--creation-timestamp", str(timestamp)] if timestamp is not None else []
            if call([typst, "compile", *typst_fonts(), *stamp, str(typ), str(r.output)], log) != 0:
                return f"typst compile failed for {projects.shown(typ)}"
            if log is None:
                print(f"built {projects.shown(r.output)}", flush=True)
    for r in renders:
        if r.spec.get("exporter") == "linkedin":
            node = need("node", "install Node.js (https://nodejs.org)")
            r.output.parent.mkdir(parents=True, exist_ok=True)
            with r.output.open("w", encoding="utf-8") as out:
                # In the doc's directory, so pub-plugin.mjs finds the repo's publets.
                if call([node, str(plugins / "linkedin-text.mjs"), str(r.source)], log,
                        cwd=doc.path, stdout=out) != 0:
                    return f"the linkedin exporter failed for {projects.shown(r.source)}"
            if log is None:
                print(f"built {projects.shown(r.output)}", flush=True)
    return None


def review_context(typst: str, egress: str | None = None) -> review.Context:
    """With `egress` (--egress), links' requests leave from that node, through
    integrations' net.exit: "" is a project with no node attached, and a node that
    can't be used now leaves links unchecked, saying why."""
    def build_logged(doc: Doc, log: list[str]) -> str | None:
        return build(doc, typst, log=log)

    def tool_versions() -> str:
        return f"{review.first_line([typst, '--version'])}; curvenote {CURVENOTE_VERSION}"

    from integrations.calls import Caller
    from integrations.clients.exit import Exits, ExitUnavailable
    from integrations.clients.links import Links
    caller = Caller("pubdoc", "review")
    way, unchecked = None, ""
    if egress == "":
        unchecked = "no egress attached"
    elif egress is not None:
        try:
            way = Exits(caller).egress(egress)
        except ExitUnavailable as e:
            unchecked = f"exit unavailable: {e.reason}"
    return review.Context(build=build_logged, tool_versions=tool_versions,
                          links=Links(caller, user_agent=f"pubdoc/{version()}", egress=way),
                          links_version=f"pubint {metadata.version('pubint')}", caller=caller,
                          unchecked=unchecked, via=way.node if way else "")


def changed(docs: list[Doc], since: str, kind: type[Failure] = UsageError) -> list[Doc]:
    """The docs a change since commit `since` touches: a file of the doc, of a
    shared part it starts from, or its project.yml, and not its versions/, which
    an approval writes. `kind`: the failure, where this clone has no such commit."""
    if not docs:
        return []
    root = projects.repo_root(docs[0].project.path).resolve()
    paths = [(root / line).resolve() for line in git(root, "diff", "--name-only", since, "HEAD", kind=kind).splitlines() if line]

    def touches(doc: Doc) -> bool:
        places = [doc.path.resolve()] + [d.resolve() for part in doc.project.config["parts"]
                                         if (d := doc.project.shared_dir(part))]
        made = doc.path.resolve() / VERSIONS
        return any(p == doc.project.file.resolve() or any(p.is_relative_to(place) for place in places)
                   for p in paths if not p.is_relative_to(made))
    return [d for d in docs if touches(d)]


def review_config(r: Render) -> dict:
    """review-builder's configuration for one render. Its Accept button runs
    approve, which prints the approved render's address in storage."""
    doc, out = r.doc, r.doc.path / BUILD
    watched = [f for d in [doc.path] + [doc.project.shared_dir(p) for p in doc.project.config["parts"]]
               if d and d.is_dir() for f in sorted(d.iterdir())
               if f.is_file() and f.suffix in (".md", ".yml", ".bib")]
    watched.append(doc.project.file)
    pubdoc = [sys.executable, "-m", "pubdoc"]
    return {
        "title": f"{doc.label}: {r.variant} {r.layout}",
        "watched_files": [os.path.relpath(f, out) for f in watched],
        "build_cmd": [*pubdoc, "build", str(doc.path), "--variant", r.variant, "--layout", r.layout],
        "pdf_path": str(r.output.relative_to(out)),
        "preview_dirname": str(Path("preview") / r.variant / r.layout),
        # Pressing Accept is the yes, and the person who presses it is there to sign in; the
        # button gives approve no terminal to ask either on.
        "commit_cmd": [*pubdoc, "approve", str(doc.path), "--variant", r.variant, "--show", r.layout,
                       "--yes", "--sign-in"],
    }


def git(where: Path, *args: str, kind: type[Failure] = NoInput) -> str:
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True)
    if done.returncode != 0:
        die(f"git {' '.join(args)} failed: {done.stderr.strip()}", kind)
    return done.stdout.strip()


def approver(doc: Doc) -> str:
    """Who approves: $PUBDOC_APPROVER, else the GitHub login gh is signed in
    as. When the project names reviewers, it must be one of them."""
    who = os.environ.get("PUBDOC_APPROVER")
    if not who and shutil.which("gh"):
        done = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True)
        who = done.stdout.strip() if done.returncode == 0 else None
    if not who:
        die("cannot tell who approves: sign in with `gh auth login`, or set PUBDOC_APPROVER", Denied)
    reviewers = doc.project.config.get("roles", {}).get("reviewers")
    if reviewers and who not in reviewers:
        die(f"{who} is not one of {projects.shown(doc.project.file)}'s reviewers ({', '.join(reviewers)})", Denied)
    return who


def engine_token() -> str:
    """$PUBDOC_ENGINE_READ_TOKEN, else the approver's own token for the engine from integrations'
    sign-in at this machine, signing them in where a browser may open."""
    if os.environ.get("PUBDOC_ENGINE_READ_TOKEN"):
        return os.environ["PUBDOC_ENGINE_READ_TOKEN"]
    from integrations.calls import Caller, IntegrationError
    from integrations.storage_token import ENGINE, NotSignedIn, SignInFailed, UnsafeFile, access_token
    try:
        return access_token(Caller("pubdoc", "approve"), ENGINE, sign_in_here=storage.browser).access_token
    except (NotSignedIn, UnsafeFile, SignInFailed, IntegrationError) as e:
        die(*storage.no_sign_in("the engine's", "engine-token", e))


def drafts_token() -> str:
    """$PUBDOC_DRAFTS_READ_TOKEN, else the approver's own storage token, still good after a long build."""
    return os.environ.get("PUBDOC_DRAFTS_READ_TOKEN") or storage.person()


def signed_off_plans(doc: Doc, conf: settings.Settings, variants: list[str],
                     given: list[str]) -> dict[str, tuple[dict, list]]:
    """Each variant's candidate plan, and the gates whose decisions approve it; {} for a doc approved as before (no human step, or a repository that makes no
    candidates: no storage.drafts). Dies unless the gates given approve each variant."""
    from . import candidate, gates
    needed = candidate.reviewers_needed(doc.review())
    if not needed or not conf.drafts:
        if given:
            die(f"--gate is for a doc whose candidates have reviewers: {doc.label} "
                + ("has no human review step" if not needed else "is in a repository that names no storage.drafts"), UsageError)
        return {}
    if not given:
        die(f"{doc.label} is approved on its reviewers' sign-off: give the gates its candidate opened, each with "
            f"--gate ID (the candidate run names them, as does {conf.engine_url}/approvals)", UsageError)
    token = engine_token()
    read = gates.checked([gates.read(conf.engine_url, g, token) for g in dict.fromkeys(given)],
                         doc.label, conf.engine_group)
    found = {v: gates.approved(read, v, needed) for v in variants}
    for v, (plan, _) in found.items():
        if doc in changed([doc], str(plan.get("commit", "")), NoInput):
            die(f"{doc.label} ({v}) has changed since the commit its candidate was made from, "
                f"{str(plan.get('commit', ''))[:12]}: its reviewers did not see this; make a new candidate")
    return found


def reviewed_drafts(doc: Doc, conf: settings.Settings, typst: str, variant: str, plan: dict,
                    approval: versions.Approval) -> None:
    """Put the drafts the reviewers saw where approve signs from, each checked against the
    plan's SHA-256; a rebuild here only cross-checks them, and only warns."""
    base = f"{conf.storage_url}/{conf.drafts}/"
    by_layout = {r["layout"]: r for r in plan.get("renders", [])}
    rebuilt = build(doc, typst, variant, timestamp=approval.timestamp, date=approval.date, log=[])
    if rebuilt:
        print(f"warning: {doc.label} ({variant}) did not rebuild here ({rebuilt}): signing the reviewed drafts",
              file=sys.stderr)
    for r in doc.renders(variant):
        draft = by_layout.get(r.layout)
        if draft is None:
            die(f"the candidate of {doc.label} ({variant}) has no {r.layout} render: make a new candidate")
        try:
            data = storage.download(draft["url"], draft["sha256"], base, drafts_token())
        except storage.StorageError as e:
            die(f"the reviewed draft of {r.layout} could not be fetched: {e}", e.kind)
        if not rebuilt and r.output.is_file() and storage.sha256(r.output.read_bytes()) != draft["sha256"]:
            print(f"warning: {r.layout} rebuilt here differs from the reviewed draft: signing the draft "
                  f"(PDFs are not byte-reproducible across machines)", file=sys.stderr)
        r.output.parent.mkdir(parents=True, exist_ok=True)
        r.output.write_bytes(data)


NEW_PROJECT = """\
# A document project: see https://github.com/Sustenaut/pubdoc#document-projects
project: {name}
purpose: {purpose}
parts:
  main: {{required: true}}
variants:
  default: {{audience: Everyone}}
layouts:
  main-pdf: {{part: main, template: ./{template}, format: pdf}}
review:
  - step: checks
    automatic: [build]
"""

NEW_DOC = """\
---
title: {name}
---

# Introduction

Write here.
"""


def launcher() -> str:
    return f"""#!/usr/bin/env bash
# Written by `pubdoc init`. It names no release: it runs the pubdoc that
# {PIN}, beside it, pins. Change that line, or let pubrules's nightly
# move it, to move this repository to another release.
#
# Run this repository's pubdoc from its root, or from anywhere through this
# script's path:
#
#   ./pubdoc check
#   ./pubdoc build job-applications/veriff
#
# uvx fetches that release's wheel once and keeps it in uv's cache; nothing
# is installed into the repository or the system.
set -euo pipefail

pin="$(dirname "${{BASH_SOURCE[0]}}")/{PIN}"
if [ ! -f "$pin" ]; then
  echo "pubdoc: no $pin, which pins the pubdoc ./pubdoc runs; run pubdoc init again" >&2
  exit 1
fi
# The requirement is named by the distribution: pubdocrules, or pubdoc for a
# release from before the name changed.
url="$(sed -n 's/^[A-Za-z0-9_.-]* @ //p' "$pin" | head -n 1)"
if [ -z "$url" ]; then
  echo "pubdoc: $pin has no line \"pubdocrules @ URL\"; run pubdoc init again" >&2
  exit 1
fi

if ! command -v uvx >/dev/null 2>&1; then
  echo "pubdoc: ./pubdoc runs pubdoc with uv, which is not installed: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  exit 127
fi

exec uvx --from "$url" pubdoc "$@"
"""


# Commands ----------------------------------------------------------------

def every(names: list[str]) -> list[Doc]:
    """The docs of each doc or project named, once each."""
    docs: list[Doc] = []
    for name in names:
        docs.extend(d for d in target(name)[1] if d not in docs)
    return docs


def here() -> list[Path]:
    files = projects.find(projects.repo_root(Path.cwd()))
    if not files:
        die("no projects here: no project.yml in this repository", NoInput)
    return files


def dated(given: str | None, otherwise: str = "") -> str:
    """`given` (--date), a date as versions.yml keeps it, or `otherwise`."""
    if not given:
        return otherwise
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", given):
        die(f"--date {given} is not a date, YYYY-MM-DD", UsageError)
    try:
        datetime.date.fromisoformat(given)
    except ValueError:
        die(f"--date {given} is not a date, YYYY-MM-DD", UsageError)
    return given


def doc_operand(made: Command) -> None:
    made.operand("name", metavar="DOC", help="a doc's directory, <project>/<doc>")


def where_operand(made: Command) -> None:
    made.operand("path", metavar="PATH", optional=True,
                 help="where to look: every project.yml git knows of below it, or the project it is in (default: here)")


def docs_operand(made: Command) -> None:
    made.operand("names", metavar="DOC", optional=True, many=True, help="docs or projects (default: every doc here)")


@command("check", audience=ANYONE, examples=["pubdoc check", "pubdoc check job-applications"],
         help="Check every project.yml and doc.yml: the schema, and every name they refer to.")
def check(ctx: Context) -> int:
    path = ctx.args.path or "."
    start = Path(path)
    if not start.exists():
        die(f"{path} does not exist", NoInput)
    files = projects.find(start)
    if not files:
        die(f"no project.yml in {path} or below it", NoInput)
    problems: list[Problem] = []
    notes: set[str] = set()
    docs = 0
    roots = set()
    for file in files:
        project, found, said = load_checked(file)
        problems.extend(found)
        notes.update(said)
        for doc in project.docs if project else []:
            if doc.config.get("frozen"):
                problems.extend(Problem(doc.path / projects.DOC_FILE, message)
                                for message in versions.frozen_problems(doc))
        docs += len(project.docs) if project else 0
        roots.add(projects.repo_root(file.parent).resolve())
    for root in sorted(roots):
        settings.root_config(root, problems)
    for note in sorted(notes):
        ctx.print(f"note: {note}")
    if problems:
        report(problems)
        print(f"{len(problems)} problem(s) in {len(files)} project(s)", file=sys.stderr)
        return 1
    ctx.print(f"checked {len(files)} project(s) with {docs} doc(s): no problems")
    return 0


where_operand(check)


@command("list", audience=ANYONE, examples=["pubdoc list"], help="List the projects and their docs.")
def list_docs(ctx: Context) -> int:
    for file in projects.find(Path(ctx.args.path or ".")):
        project = projects.load(file, [])
        if not project:
            ctx.print(f"{projects.shown(file.parent)}: does not load; see `pubdoc check`")
            continue
        ctx.print(f"{projects.shown(project.path)}: {project.config['purpose']}")
        for doc in project.docs:
            ctx.print(f"  {doc.label}  ({', '.join(doc.variants())})")
    return 0


where_operand(list_docs)


@command("variants", audience=ANYONE, examples=["pubdoc variants job-applications/acme"], help="List a doc's variants.")
def variants_of(ctx: Context) -> int:
    for variant in one_doc(ctx.args.name).variants():
        ctx.print(variant)
    return 0


doc_operand(variants_of)


@command("open", audience=PERSON, examples=["pubdoc open job-applications/acme"],
         help="Serve a live Curvenote site of a doc, until it is stopped. `build` writes the same pages as files.")
def open_site(ctx: Context) -> int:
    doc = one_doc(ctx.args.name)
    resolve_typst()
    prepare(doc)
    src = stage_site(doc)
    port = ["--port", ctx.args.port] if ctx.args.port else []
    os.chdir(src)
    argv = curvenote("start", *port)
    os.execv(argv[0], argv)
    return 0  # pragma: no cover - execv does not return


doc_operand(open_site)
open_site.option("--port", metavar="PORT", help="the port to serve on")


@command("build", audience=ANYONE, examples=["pubdoc build job-applications/acme", "pubdoc build --all"],
         help="Build every variant and layout of a doc, or of each doc of a project, into "
              "<doc>/build/<variant>/<layout>.<ext>, which git ignores.")
def build_docs(ctx: Context) -> int:
    a = ctx.args
    if a.all == (a.name is not None):
        die("build takes a doc or a project, or --all for every doc here", UsageError)
    date = dated(a.date)
    if a.all:
        return build_all(ctx)
    _, docs = target(a.name)
    if a.variant or a.layout:
        if len(docs) != 1:
            die("--variant and --layout need one doc", UsageError)
        if not docs[0].renders(a.variant, a.layout):
            die(f"{docs[0].label} has nothing to build for {a.variant or 'any variant'} and "
                f"{a.layout or 'any layout'}", UsageError)
    typst = resolve_typst()
    timestamp = versions.Approval("", date, "", "", "").timestamp if date else None
    for doc in docs:
        if failure := build(doc, typst, a.variant, a.layout, timestamp=timestamp, date=date or None):
            die(failure)
    return 0


def build_all(ctx: Context) -> int:
    """Build every doc of every project here, going on past a failure so
    one run reports them all."""
    files = here()
    typst = resolve_typst()
    total, failed = 0, []
    for file in files:
        project, problems, _ = load_checked(file)
        if problems or not project:
            report(problems)
            total += 1
            failed.append(f"{projects.shown(file.parent)} (does not check)")
            continue
        for doc in project.docs:
            total += 1
            if failure := build(doc, typst):
                print(f"pubdoc: {failure}", file=sys.stderr)
                failed.append(doc.label)
    ctx.print(f"built {total - len(failed)} of {total} docs" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


build_docs.operand("name", metavar="DOC", optional=True, help="a doc, <project>/<doc>, or a project")
build_docs.option("--all", action="store_true",
                  help="every doc of every project in this repository, reporting each that fails")
build_docs.option("--variant", metavar="NAME", help="only this variant")
build_docs.option("--layout", metavar="NAME", help="only this layout")
build_docs.option("--date", metavar="DATE", help="the doc's date, YYYY-MM-DD, as approve gives it: printed by the "
                  "template unless a part sets its own, and the PDFs' creation time")


@command("review", audience=ANYONE, examples=["pubdoc review --automatic job-applications/acme"],
         help="Run each doc's review steps: with --automatic, every checker its project.yml names, each reporting its "
              "version and passed, failed or skipped. Exits 1 unless every doc passed. The links checker asks each "
              "site a doc cites.")
def review_docs(ctx: Context) -> int:
    a = ctx.args
    if not a.automatic:
        die("review runs the automatic steps only so far: give --automatic", UsageError)
    for name in [*a.only, *a.advisory]:
        if name not in registry.CHECKERS:
            die(f"no checker {name!r} ({', '.join(registry.CHECKERS)})", UsageError)
    docs = every(a.names) if a.names else [d for file in here() for d in project_or_die(file).docs]
    context = review_context(resolve_typst(), a.egress)
    outcome = {"passed": 0, "failed": 0, "not checked": 0, "unchecked": 0}
    at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    facts: list[dict] = []
    for doc in docs:
        checkers = [c for c in review.automatic(doc) if not a.only or c in a.only]
        results = [review.run(doc, checker, context) for checker in checkers]
        facts.extend(review.record(doc, r, at, version(), advisory=r.checker in a.advisory) for r in results)
        results = [review.advisory(r) if r.checker in a.advisory else r for r in results]
        ctx.print(doc.label)
        for result in results:
            for line in result.lines():
                ctx.print(f"  {line}")
        if not results:
            ctx.print("  no automatic review steps" + (f" among {', '.join(a.only)}" if a.only else ""))
        statuses = {r.status for r in results}
        key = ("failed" if review.FAILED in statuses
               else "not checked" if review.SKIPPED in statuses
               else "unchecked" if review.UNCHECKED in statuses else "passed")
        outcome[key] += 1
    ctx.print(f"reviewed {len(docs)} doc(s): " + ", ".join(f"{n} {k}" for k, n in outcome.items() if n))
    if a.json_file:
        Path(a.json_file).write_text("".join(json.dumps(f, sort_keys=True) + "\n" for f in facts), encoding="utf-8")
    return 1 if outcome["failed"] or outcome["not checked"] else 0


docs_operand(review_docs)
review_docs.option("--automatic", action="store_true", help="the automatic checkers")
review_docs.option("--only", action="append", default=[], metavar="CHECKER",
                   help="run only this checker of each doc's (again for more): a nightly job's links")
review_docs.option("--advisory", action="append", default=[], metavar="CHECKER",
                   help="say this checker's findings as notes, blocking nothing (again for more): a pull request's "
                        "links, whose answer depends on the world")
review_docs.option("--egress", metavar="NODE", help="links' requests leave from this node, the one the project has "
                   "attached (integrations' net.exit); an empty NODE is no node attached. A node that can't be used "
                   "leaves links unchecked, which blocks nothing")
review_docs.option("--json-file", metavar="FILE", help="also write each result as a JSON line to FILE, a fact for a "
                   "history kept elsewhere (observability)")


@command("candidate", audience=MACHINE, writes="remote", examples=["pubdoc candidate --since COMMIT --yes"],
         variables={"PUBDOC_DRAFTS_TOKEN": "storage's token, in place of the job's own",
                    "PUBDOC_ENGINE_TOKEN": "the engine's token, in place of the job's own"},
         help="On main, after a merge: each changed doc's checks, its drafts in the drafts tenant for its reviewers, "
              "and a gate on the engine's approvals page for each reviewer its human steps need.")
def candidates(ctx: Context) -> int:
    """Each changed doc's drafts in the drafts tenant, and its gates on the engine."""
    from . import candidate
    a = ctx.args
    docs = every(a.names) if a.names else [d for file in projects.find(projects.repo_root(Path.cwd()))
                                          for d in project_or_die(file).docs]
    if a.since:
        docs = changed(docs, a.since)
    for doc in docs:
        if doc.config.get("frozen"):
            ctx.print(f"{doc.label}: frozen as sent, no candidate")
    docs = [doc for doc in docs if not doc.config.get("frozen")]
    if not docs:
        ctx.print("no docs changed: no candidates")
        return 0
    for doc in docs:
        if not settings.of(doc.project).drafts:
            die(f"{projects.shown(doc.project.file)} names no drafts tenant: give storage.drafts there or in "
                f"{settings.ROOT_FILE}, such as documents-drafts", BadData)
    typst = resolve_typst()
    if not ctx.dry_run:
        candidate.may_ask("PUBDOC_DRAFTS_TOKEN", candidate.STORAGE_AUDIENCE)
    for doc in docs:
        conf, needed = settings.of(doc.project), candidate.reviewers_needed(doc.review())
        ctx.print(f"plan: {doc.label}: drafts of {', '.join(doc.variants())} in {conf.storage_url}/{conf.drafts}, "
                  + (f"and {needed} gate(s) for {conf.engine_group} on each" if needed else "no human step, no gate"))
    if not ctx.confirm(f"Make the candidates of {len(docs)} doc(s)?"):
        return 0
    context = review_context(typst)
    tokens: dict[str, str] = {}

    def token(audience: str, override: str) -> str:
        if audience not in tokens:
            tokens[audience] = candidate.oidc_token(audience, override)
        return tokens[audience]

    date = datetime.date.today().isoformat()
    stamp = versions.Approval("", date, "", "", "").timestamp
    at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    made: list[dict] = []
    failed = 0
    for doc in docs:
        conf = settings.of(doc.project)
        commit = git(conf.root, "rev-parse", "HEAD")
        slug = doc.label.replace("/", "-")
        results = [review.run(doc, checker, context) for checker in review.automatic(doc)]
        ctx.print(doc.label)
        for result in results:
            for line in result.lines():
                ctx.print(f"  {line}")
        records = [review.record(doc, r, at, version()) for r in results]
        try:
            auth = token(candidate.STORAGE_AUDIENCE, "PUBDOC_DRAFTS_TOKEN")
            findings = candidate.findings_file(doc.project.name, doc.label, commit, records)
            findings_url = storage.upload(conf.storage_url, conf.drafts, f"{slug}-findings-{commit[:12]}.json",
                                          findings, f"{doc.label} at {commit[:12]}: findings", kept=False, auth=auth)
            engine = candidate.Engine(conf.engine_url, conf.engine_group, conf.engine_hours)
            needed = candidate.reviewers_needed(doc.review())
            for v in doc.variants():
                if failure := build(doc, typst, v, timestamp=stamp, date=date):
                    ctx.print(f"  {v}: not a candidate: {failure}")
                    failed += 1
                    continue
                renders = []
                for r in doc.renders(v):
                    data = r.output.read_bytes()
                    name = f"{slug}-{v}-{r.layout}.{r.extension}"
                    url = storage.upload(conf.storage_url, conf.drafts, name, data,
                                         f"{doc.label} ({v}, {r.layout}) at {commit[:12]}: draft", kept=False,
                                         auth=auth)
                    renders.append({"layout": r.layout, "name": name, "sha256": storage.sha256(data), "url": url})
                plan = {"schema": candidate.SCHEMA, "project": doc.project.name, "doc": doc.label, "variant": v,
                        "commit": commit, "date": date, "renders": renders,
                        "checks": [{"checker": r.checker, "version": r.version, "status": r.status} for r in results],
                        "findings": {"sha256": storage.sha256(findings), "url": findings_url}}
                text = candidate.plan_text(plan)
                gates = []
                if needed:
                    engine.token = token(candidate.ENGINE_AUDIENCE, "PUBDOC_ENGINE_TOKEN")
                    gates = [str(engine.gate(text).get("id", "")) for _ in range(needed)]
                sha = candidate.plan_sha256(text)
                ctx.print(f"  {v}: candidate {sha}, " + (f"{len(gates)} gate(s) for {conf.engine_group}: "
                                                        f"{', '.join(gates)}" if gates else "no human step, no gate"))
                for render in renders:
                    ctx.print(f"    {render['layout']}: {render['url']}")
                made.append({"doc": doc.label, "variant": v, "plan_sha256": sha, "plan": plan, "gates": gates})
        except (candidate.CandidateError, storage.StorageError) as e:
            die(f"{doc.label}: {e}", e.kind)
    if a.json_file:
        Path(a.json_file).write_text(json.dumps(made, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    ctx.print(f"{len(made)} candidate(s)" + (f", {failed} variant(s) not built" if failed else ""))
    return 1 if failed else 0


docs_operand(candidates)
candidates.option("--since", metavar="COMMIT", help="only the docs a change since COMMIT touches")
candidates.option("--json-file", metavar="FILE", help="also write the candidates, their plans and gate ids, to FILE")


@command("preview", audience=PERSON, examples=["pubdoc preview job-applications/acme engineering cv-pdf"],
         help="Serve one PDF render with review-builder, rebuilt at every change, until it is stopped. Its page has an "
              "Accept button, which runs `approve` for that variant: it signs a version with your key, for good.")
def preview(ctx: Context) -> int:
    r = pick(one_doc(ctx.args.name), ctx.args.variant, ctx.args.layout)
    out = r.doc.path / BUILD
    out.mkdir(exist_ok=True)
    write_if_changed(out / ".gitignore", IGNORE_ALL.encode())
    write_if_changed(out / "review-builder.yaml",
                     ("# Written by pubdoc preview: do not edit.\n"
                      + yaml.safe_dump(review_config(r), sort_keys=False)).encode())
    builder = need("review-builder-preview", "install review-builder: pipx install ~/git/review-builder")
    os.chdir(out)
    os.execv(builder, [builder, *([ctx.args.port] if ctx.args.port else [])])
    return 0  # pragma: no cover - execv does not return


doc_operand(preview)
preview.operand("variant", metavar="VARIANT", optional=True, help="a variant; optional when only one is left")
preview.operand("layout", metavar="LAYOUT", optional=True, help="a PDF layout; optional when only one is left")
preview.option("--port", metavar="PORT", help="the port to serve on")


@command("approve", audience=PERSON, writes="remote",
         examples=["pubdoc approve job-applications/acme --dry-run", "pubdoc approve job-applications/acme --gate ID"],
         variables={"PUBDOC_APPROVER": "who approves, in place of the GitHub login gh is signed in as",
                    "PUBDOC_STORAGE_TOKEN": "storage's token, in place of the sign-in's"},
         help="Build each variant of a doc, upload its renders to storage for good, sign a version publet for it with "
              "the corpus's key and record it in <doc>/versions/versions.yml. Where its reviewers signed off on a "
              "candidate (--gate), it signs the drafts they saw, then deletes those drafts.")
def approve(ctx: Context) -> int:
    """Everything that can refuse is asked before the plan: once it is accepted, only a build, storage or pub stops it."""
    from . import gates
    a = ctx.args
    storage.browser = ctx.interactive or (a.sign_in and not a.no_input)
    doc = one_doc(a.name)
    if doc.config.get("frozen"):
        die(f"{doc.label} is frozen: it is kept exactly as signed. To make a new version, "
            f"remove `frozen` from {projects.shown(doc.path / projects.DOC_FILE)} first")
    wanted = [a.variant] if a.variant else doc.variants()
    if a.variant and a.variant not in doc.variants():
        die(f"{doc.label} has no variant {a.variant} ({', '.join(doc.variants())})", UsageError)
    day = dated(a.date)
    conf = versions.ready(doc)
    if not a.allow_dirty:
        dirty = git(conf.root, "status", "--porcelain", "--untracked-files=all", "--",
                    str(doc.project.path), str(conf.corpus))
        if dirty:
            die(f"commit these first, so the version names the sources it was built from:\n{dirty}")
    approval = versions.Approval(approver=approver(doc), date=day or datetime.date.today().isoformat(),
                                 commit=git(conf.root, "rev-parse", "HEAD"), rebuilt_from=a.rebuilt_from or "",
                                 pubdoc=version(), signed=versions.now())
    signed_off = signed_off_plans(doc, conf, wanted, a.gate)
    typst = resolve_typst()
    # Each token the work needs, taken before any of it: a sign-in that fails costs no build.
    storage.token()
    drafts = list(dict.fromkeys(url for plan, _ in signed_off.values()
                                for url in [*(r["url"] for r in plan["renders"]), plan["findings"]["url"]]))
    if drafts:
        drafts_token()
    if a.keep_drafts:
        drafts = []
    show_plan(ctx, doc, conf, wanted, approval, signed_off, drafts)
    if not ctx.confirm(f"Approve {doc.label}?"):
        return 0

    shown = None
    signed: list[str] = []
    for v in wanted:
        approval_v, said = approval, None
        try:
            if v in signed_off:
                plan, decided = signed_off[v]
                approval_v = dataclasses.replace(approval, date=day or plan.get("date") or approval.date)
                reviewed_drafts(doc, conf, typst, v, plan, approval_v)
                said = gates.claims(doc.review(), plan, decided)
                ctx.print(f"{doc.label} ({v}): signed off by {len(decided)} reviewer(s) on candidate "
                          f"{decided[0].plan_sha256[:12]}: {', '.join(g.decided_by.get('subject', '?') for g in decided)}")
            elif failure := build(doc, typst, v, timestamp=approval.timestamp, date=approval.date):
                die(failure)
            entry = versions.publish(doc, v, approval_v, doc.renders(v), doc_files(doc), said)
        except Stopped as e:
            if signed:
                first, _, rest = str(e).partition("\n")
                die(f"{first}; {', '.join(signed)} is signed and stays: commit {projects.shown(versions.index_path(doc))} "
                    f"and {projects.shown(conf.corpus)}, then approve the others with --variant"
                    + (f"\n{rest}" if rest else ""))
            raise
        signed.append(f"version {entry['version']} of {v}")
        ctx.print(f"approved version {entry['version']} of {doc.label} ({v}): {entry['publet']}")
        for layout, render in entry["renders"].items():
            ctx.print(f"  {layout}: {render['url']}")
            if layout == a.show or (shown is None and not a.show):
                shown = render["url"]
    for url in drafts:
        try:
            storage.delete(url, f"{conf.storage_url}/{conf.drafts}/", drafts_token())
        except storage.StorageError as e:
            ctx.warn(f"the draft {url} was not deleted ({e}); the drafts tenant's expiry removes it")
    ctx.print(f"commit {projects.shown(versions.index_path(doc))} and {projects.shown(conf.corpus)}")
    # review-builder's Accept button links to the last line printed.
    if shown:
        ctx.print(shown)
    return 0


def same_as(doc: Doc, entry: dict) -> bool:
    """Whether the doc's sources are those version `entry` was made from, as far as this clone can tell."""
    if entry.get("rebuilt_from"):
        return False
    try:
        return not changed([doc], str(entry.get("commit", "")))
    except Stopped:  # a clone without that commit
        return False


def show_plan(ctx: Context, doc: Doc, conf: settings.Settings, wanted: list[str], approval: versions.Approval,
              signed_off: dict[str, tuple[dict, list]], drafts: list[str]) -> None:
    """What approve is about to do, for the person to say yes to."""
    ctx.print(f"plan: {approval.approver} approves {doc.label} at commit {approval.commit[:12]}, signed in "
              f"{projects.shown(conf.corpus)}")
    index = versions.read_index(doc)
    for v in wanted:
        before = versions.latest(index, v)
        line = f"  {v}: version {versions.following(before)}"
        if v in signed_off:
            plan, decided = signed_off[v]
            line += f", the drafts {len(decided)} reviewer(s) approved as candidate {decided[0].plan_sha256[:12]}"
        if before and not ctx.args.allow_dirty and same_as(doc, before):
            line += f" (nothing has changed since version {before['version']})"
        ctx.print(line)
    ctx.print(f"  uploads each render to {conf.storage_url}/{conf.tenant}, for good")
    for step in doc.review():
        for checker in step.get("automatic", []):
            if checker != "build" and not registry.CHECKERS[checker].implemented:
                ctx.print(f"  note: checker {checker!r} is not implemented yet; approving without it")
    if drafts:
        ctx.print("  then deletes the candidate's drafts:")
        for url in drafts:
            ctx.print(f"    {url}")


doc_operand(approve)
approve.option("--variant", metavar="NAME", help="only this variant")
approve.option("--show", metavar="LAYOUT", help="print this layout's address last, for review-builder")
approve.option("--date", metavar="DATE", help="the approval date, YYYY-MM-DD (default: today)")
approve.option("--rebuilt-from", metavar="COMMIT", help="the commit whose sources an earlier approved version was "
               "built from, for one rebuilt to replace it")
approve.option("--allow-dirty", action="store_true", help="approve with uncommitted changes")
approve.option("--gate", action="append", default=[], metavar="ID",
               help="a gate the doc's candidate opened (again for each): its reviewers' decisions, read with your own "
                    "engine token, approve the drafts that are signed")
approve.option("--keep-drafts", action="store_true", help="leave the signed drafts in the drafts tenant")
approve.option("--sign-in", action="store_true",
               help="open the sign-in page in a browser when your sign-in has ended, though there is no terminal: for "
                    "the Accept button of `preview`, whose person is there. Without it, no terminal ends with 77")


@command("versions", audience=ANYONE, examples=["pubdoc versions job-applications/acme"],
         help="List a doc's versions, newest first.")
def versions_of(ctx: Context) -> int:
    doc = one_doc(ctx.args.name)
    index = versions.read_index(doc)
    if not index["versions"]:
        ctx.print(f"{doc.label} has no versions yet")
        return 0
    for entry in index["versions"]:
        rebuilt = f", rebuilt from {entry['rebuilt_from']}" if entry.get("rebuilt_from") else ""
        ctx.print(f"{entry['variant']} v{entry['version']}  {entry['approved']}  by {entry['approved_by']}"
                  f"  {entry['publet']}{rebuilt}")
        for layout, render in entry["renders"].items():
            ctx.print(f"    {layout}: {render['url']}")
    return 0


doc_operand(versions_of)


@command("fetch", audience=ANYONE, examples=["pubdoc fetch job-applications/acme --layout cv-pdf --out /tmp"],
         variables={"PUBDOC_STORAGE_TOKEN": "storage's token, in place of the sign-in's"},
         help=f"Download a version's renders, each checked against its publet. It reads with {SIGN_IN}.")
def fetch(ctx: Context) -> int:
    a = ctx.args
    storage.browser = ctx.interactive
    doc = one_doc(a.name)
    if a.version and not a.version.isdecimal():
        die(f"{a.version!r} is not a version's number", UsageError)
    entries = [e for e in versions.read_index(doc)["versions"]
               if (not a.variant or e["variant"] == a.variant)
               and (not a.version or int(e["version"]) == int(a.version))]
    if not entries:
        die(f"{doc.label} has no such version", NoInput)
    entry = entries[0]
    layouts = [a.layout] if a.layout else list(entry["renders"])
    for layout in layouts:
        if layout not in entry["renders"]:
            die(f"version {entry['version']} of {doc.label} has no {layout} render ({', '.join(entry['renders'])})",
                UsageError)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for layout in layouts:
        render = entry["renders"][layout]
        ctx.print(str(storage.save(render["url"], render["sha256"], versions.tenant_base(settings.of(doc.project)),
                                   out / Path(render["url"]).name)))
    return 0


doc_operand(fetch)
fetch.operand("version", metavar="N", optional=True, help="a version number (default: the latest)")
fetch.option("--variant", metavar="NAME", help="this variant's versions")
fetch.option("--layout", metavar="NAME", help="only this layout")
fetch.option("--out", metavar="DIR", default=".", help="the directory to save into (default: here)")


@command("verify", audience=ANYONE, examples=["pubdoc verify", "pubdoc verify --remote"],
         variables={"PUBDOC_STORAGE_TOKEN": "storage's token, in place of the sign-in's"},
         help=f"Check every versions.yml against its corpus's signed publets. With --remote it reads with {SIGN_IN}.")
def verify(ctx: Context) -> int:
    a = ctx.args
    storage.browser = ctx.interactive
    problems, checked, corpora, seen = [], 0, set(), []
    for file in projects.find(Path(a.path or ".")):
        project, found, _ = load_checked(file)
        if not project:
            problems.extend(str(p) for p in found)
            continue
        seen.append(project)
        for doc in project.docs:
            if not versions.index_path(doc).is_file():
                continue
            if a.remote:
                storage.token()  # not being signed in is no problem of the versions
            corpus_at = settings.of(project).corpus
            try:
                if corpus_at not in corpora:
                    found = versions.verify_corpus(corpus_at)
                    corpora.add(corpus_at)
                    problems.extend(found)
                problems.extend(versions.verify_doc(doc, a.remote))
            except versions.VersionError as e:
                if e.kind is Unavailable:
                    raise
                problems.append(f"{doc.label}: {e}")
            checked += 1
    for corpus_at in sorted(corpora):
        signer = versions.lock(corpus_at).get("corpus", {}).get("key")
        trusted = next((settings.of(p).key for p in seen if settings.of(p).corpus == corpus_at), None)
        if not trusted:
            ctx.print(f"note: {projects.shown(corpus_at)} is signed by {signer}; no corpus.key names the key "
                      "to trust, so that one is accepted")
    for note in (p for p in problems if p.startswith("note: ")):
        ctx.print(note)
    problems = [p for p in problems if not p.startswith("note: ")]
    for problem in problems:
        print(f"pubdoc: {problem}", file=sys.stderr)
    if problems:
        return 1
    ctx.print(f"verified {checked} doc(s)' versions against {len(corpora)} signed corpus(es)"
              + (", and every render in storage" if a.remote else ""))
    return 0


where_operand(verify)
verify.option("--remote", action="store_true", help="and that every render in storage has its checksum")


program.group("corpus", help="The corpus versions are signed in, and its key.")


@command("corpus init", audience=PERSON, writes="remote",
         examples=["pubdoc corpus init --bitwarden-project ID --backup-name pub-signing-key-NAME"],
         help="Make the corpus versions are signed in, and its key, once, or rebuild its store around a key restored "
              "with pubsec signing-key restore; then back the key up to Bitwarden, whose token pubsec asks for.")
def corpus_init(ctx: Context) -> int:
    a = ctx.args
    project = None
    if a.project:
        file = Path(a.project) / projects.PROJECT_FILE
        if not file.is_file():
            die(f"{a.project} is not a project: it holds no {projects.PROJECT_FILE}", UsageError)
        project = project_or_die(file)
    root = projects.repo_root(project.path if project else Path.cwd()).resolve()
    for line in corpus.plan(project, root, a.backup_name, a.bitwarden_project, not a.no_backup):
        ctx.print(f"plan: {line}")
    if not ctx.confirm("Go ahead?"):
        return 0
    done = corpus.init(project, root, a.backup_name, a.bitwarden_project, not a.no_backup,
                       key_created=a.key_created, ask=ctx.interactive)
    for line in done or ["nothing to do: the corpus, its key and its backup are in place"]:
        ctx.print(line)
    ctx.print("commit the corpus's corpus.json and the config naming its key, if either changed")
    return 0


corpus_init.operand("project", metavar="PROJECT", optional=True,
                    help="a project that names its own corpus (default: the repository's)")
corpus_init.option("--bitwarden-project", metavar="ID", help="the Bitwarden project the key is backed up to, when "
                   "pubrules.json does not declare the key yet")
corpus_init.option("--backup-name", metavar="NAME", help="the backup's name there, when not declared yet")
corpus_init.option("--no-backup", action="store_true", help="do not run pubsec signing-key backup")
corpus_init.option("--key-created", metavar="INSTANT", help="when a restored key was made (RFC 3339 UTC), needed only "
                   "when its key object is not committed in the corpus's objects/; default "
                   f"{corpus.LEGACY_CREATED}, pub 0.4's")


@command("compare", audience=ANYONE, examples=["pubdoc compare old.pdf new.pdf"],
         help="Say whether two PDFs are the same document: pages, text, pixels. Exits 1 when they differ.")
def compare_pdfs(ctx: Context) -> int:
    for name in (ctx.args.first, ctx.args.second):
        if not Path(name).is_file():
            die(f"{name} does not exist", NoInput)
    found = compare.compare(Path(ctx.args.first), Path(ctx.args.second))
    for line in found.lines():
        ctx.print(line)
    return 0 if found.same else 1


compare_pdfs.operand("first", metavar="PDF", help="a PDF")
compare_pdfs.operand("second", metavar="OTHER", help="another PDF")


@command("linkedin", audience=ANYONE, examples=["pubdoc linkedin cv/index.md"],
         help="Print a CV as plain text, for LinkedIn.")
def linkedin(ctx: Context) -> int:
    source = Path(ctx.args.index)
    if not source.is_file():
        die(f"{source} does not exist", NoInput)
    node = need("node", "install Node.js (https://nodejs.org)")
    with tempfile.TemporaryDirectory(prefix="pubdoc-") as scratch:
        script = install_plugins(Path(scratch)) / "linkedin-text.mjs"
        if subprocess.call([node, str(script), str(source)]) != 0:
            die(f"the linkedin exporter failed for {source}")
    return 0


linkedin.operand("index", metavar="FILE", help="the CV's Markdown file")


@command("init", audience=ANYONE, writes="local", examples=["pubdoc init"],
         help=f"Write ./{LAUNCHER} and {PIN}, which pins this release for it to run with uvx.")
def init(ctx: Context) -> int:
    release = version()
    path = Path(LAUNCHER)
    if path.is_dir():
        die(f"./{LAUNCHER} is a directory, such as an old pubdoc submodule; remove it first")
    wanted = {path: launcher(), Path(PIN): f"{DISTRIBUTION} @ {WHEEL_URL.format(version=release)}\n"}
    if ctx.args.check:
        stale = [str(f) for f, text in wanted.items() if not f.is_file() or f.read_text(encoding="utf-8") != text]
        ctx.print(f"init would write {' and '.join(stale)}" if stale else f"./{LAUNCHER} and {PIN} are {release}'s")
        return 1 if stale else 0
    for file, text in wanted.items():
        file.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    ctx.print(f"wrote ./{LAUNCHER}, which runs the pubdoc ./{PIN} pins: {release}")
    return 0


@command("new-project", audience=ANYONE, writes="local",
         examples=['pubdoc new-project notes --purpose "Notes for the team"'],
         help="Start a document project: a project.yml, a first doc and a template. --check always ends with 1: a "
              "directory that holds a project already is refused, and any other would be written.")
def new_project(ctx: Context) -> int:
    given = ctx.args.path
    path = Path(given)
    name = path.resolve().name
    if (path / projects.PROJECT_FILE).exists():
        die(f"{given}/{projects.PROJECT_FILE} exists already")
    if not re.fullmatch(projects.NAME_PATTERN, name):
        die(f"{name!r} is not a project name: use lowercase letters, digits and hyphens", UsageError)
    files = (f"{given}/{projects.PROJECT_FILE}, a first doc, {given}/draft/main.md, "
             f"and its template, {given}/{EXAMPLE_TEMPLATE.as_posix()}")
    if ctx.args.check:
        ctx.print(f"new-project would write {files}")
        return 1
    (path / "draft").mkdir(parents=True, exist_ok=True)
    (path / projects.PROJECT_FILE).write_text(
        NEW_PROJECT.format(name=name, purpose=ctx.args.purpose, template=EXAMPLE_TEMPLATE.as_posix()),
        encoding="utf-8")
    if not (path / "draft" / "main.md").exists():
        (path / "draft" / "main.md").write_text(NEW_DOC.format(name=name), encoding="utf-8")
    # The project's own copy of pubdoc's example template, left alone when it is there already.
    template = path / EXAMPLE_TEMPLATE
    if not template.exists():
        for rel, data in packaged("example-template").items():
            (template / rel).parent.mkdir(parents=True, exist_ok=True)
            (template / rel).write_bytes(data)
    ctx.print(f"wrote {files}")
    return 0


new_project.operand("path", metavar="DIR", help="the project's directory; its name is the project's")
new_project.option("--purpose", metavar="TEXT", default="Say what this project is for", help="the project's purpose")


def main(argv: list[str] | None = None) -> int:
    return program.run(argv)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
