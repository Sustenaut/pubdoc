"""pubdoc's command line: check, build, preview and approve the document projects in a repo.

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

import argparse
import dataclasses
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata, resources
from pathlib import Path

import yaml

from . import compare, corpus, projects, registry, review, settings, storage, versions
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


def die(message: str, code: int = 1) -> None:
    print(f"pubdoc: {message}", file=sys.stderr)
    sys.exit(code)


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
            "  cargo build --release -p typst-cli --features typst-kit/vendor-openssl")
    os.environ["PATH"] = f"{Path(found).parent}{os.pathsep}{os.environ.get('PATH', '')}"
    return found


def need(program: str, hint: str) -> str:
    found = shutil.which(program)
    if not found:
        die(f"no '{program}' on PATH; {hint}")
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
        die(f"{projects.shown(file)} has {len(problems)} problem(s); see `pubdoc check`")
    return project


def target(name: str) -> tuple[Project, list[Doc]]:
    """A project directory (all its docs) or one doc directory of it."""
    path = Path(name).resolve()
    if (path / projects.PROJECT_FILE).is_file():
        project = project_or_die(path / projects.PROJECT_FILE)
        if not project.docs:
            die(f"{name} has no docs")
        return project, project.docs
    if (path.parent / projects.PROJECT_FILE).is_file():
        project = project_or_die(path.parent / projects.PROJECT_FILE)
        for doc in project.docs:
            if doc.path == path:
                return project, [doc]
        die(f"{name} is no doc of {projects.shown(project.path)}: it holds no doc.yml and no part file")
    die(f"{name} is not a doc or a project: no project.yml in it or the directory above")
    raise AssertionError  # pragma: no cover - die exits


def one_doc(name: str) -> Doc:
    _, docs = target(name)
    if len(docs) != 1:
        die(f"{name} is a project; name one of its docs: {', '.join(d.label for d in docs)}")
    return docs[0]


def pick(doc: Doc, variant: str | None, layout: str | None) -> Render:
    """The PDF render named, or the doc's only one where a choice is left out."""
    renders = [r for r in doc.renders(variant, layout) if r.spec["format"] == "pdf"]
    if len(renders) == 1:
        return renders[0]
    if not renders:
        die(f"{doc.label} has no PDF layout for {variant or 'any variant'} and {layout or 'any layout'}")
    choices = sorted({f"{r.variant} {r.layout}" for r in renders})
    die(f"{doc.label} has {len(renders)} PDF renders ({', '.join(choices)}); name the variant and layout")
    raise AssertionError  # pragma: no cover - die exits


# Commands ----------------------------------------------------------------

def cmd_check(args: argparse.Namespace) -> int:
    start = Path(args.path)
    if not start.exists():
        die(f"{args.path} does not exist")
    files = projects.find(start)
    if not files:
        die(f"no project.yml in {args.path} or below it")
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
        print(f"note: {note}")
    if problems:
        report(problems)
        print(f"{len(problems)} problem(s) in {len(files)} project(s)", file=sys.stderr)
        return 1
    print(f"checked {len(files)} project(s) with {docs} doc(s): no problems")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    for file in projects.find(Path(args.path)):
        problems: list[Problem] = []
        project = projects.load(file, problems)
        if not project:
            print(f"{projects.shown(file.parent)}: does not load; see `pubdoc check`")
            continue
        print(f"{projects.shown(project.path)}: {project.config['purpose']}")
        for doc in project.docs:
            print(f"  {doc.label}  ({', '.join(doc.variants())})")
    return 0


def cmd_variants(args: argparse.Namespace) -> int:
    for variant in one_doc(args.name).variants():
        print(variant)
    return 0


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
    """Run a build step. With `log`, what it says goes there, not to the
    terminal, so a checker can read its warnings."""
    if log is None:
        return subprocess.call(argv, cwd=cwd, stdout=stdout, env=env)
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
                print(f"built {projects.shown(r.output)}")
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
                print(f"built {projects.shown(r.output)}")
    return None


def cmd_build(args: argparse.Namespace) -> int:
    if args.all == (args.name is not None):
        die("build takes a doc or a project, or --all for every doc here", 2)
    if args.all:
        return build_all()
    _, docs = target(args.name)
    if (args.variant or args.layout) and len(docs) != 1:
        die("--variant and --layout need one doc")
    typst = resolve_typst()
    timestamp = None
    if args.date:
        try:
            timestamp = versions.Approval("", args.date, "", "", "").timestamp
        except ValueError:
            die(f"--date {args.date} is not a date, YYYY-MM-DD", 2)
    for doc in docs:
        if failure := build(doc, typst, args.variant, args.layout, timestamp=timestamp, date=args.date):
            die(failure)
    return 0


def build_all() -> int:
    """Build every doc of every project here, going on past a failure so
    one run reports them all."""
    files = projects.find(projects.repo_root(Path.cwd()))
    if not files:
        die("no projects here: no project.yml in this repository")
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
    print(f"built {total - len(failed)} of {total} docs"
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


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


def cmd_review(args: argparse.Namespace) -> int:
    """Run each doc's automatic review steps and print every checker's result."""
    if not args.automatic:
        die("review runs the automatic steps only so far: give --automatic", 2)
    docs: list[Doc] = []
    if args.names:
        for name in args.names:
            docs.extend(d for d in target(name)[1] if d not in docs)
    else:
        files = projects.find(projects.repo_root(Path.cwd()))
        if not files:
            die("no projects here: no project.yml in this repository")
        for file in files:
            docs.extend(project_or_die(file).docs)
    for name in [*args.only, *args.advisory]:
        if name not in registry.CHECKERS:
            die(f"no checker {name!r} ({', '.join(registry.CHECKERS)})", 2)
    context = review_context(resolve_typst(), args.egress)
    outcome = {"passed": 0, "failed": 0, "not checked": 0, "unchecked": 0}
    at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    facts: list[dict] = []
    for doc in docs:
        checkers = [c for c in review.automatic(doc) if not args.only or c in args.only]
        results = [review.run(doc, checker, context) for checker in checkers]
        facts.extend(review.record(doc, r, at, version(), advisory=r.checker in args.advisory) for r in results)
        results = [review.advisory(r) if r.checker in args.advisory else r for r in results]
        print(doc.label)
        for result in results:
            for line in result.lines():
                print(f"  {line}")
        if not results:
            print("  no automatic review steps" + (f" among {', '.join(args.only)}" if args.only else ""))
        statuses = {r.status for r in results}
        key = ("failed" if review.FAILED in statuses
               else "not checked" if review.SKIPPED in statuses
               else "unchecked" if review.UNCHECKED in statuses else "passed")
        outcome[key] += 1
    print(f"reviewed {len(docs)} doc(s): " + ", ".join(f"{n} {k}" for k, n in outcome.items() if n))
    if args.json:
        Path(args.json).write_text("".join(json.dumps(f, sort_keys=True) + "\n" for f in facts), encoding="utf-8")
    return 1 if outcome["failed"] or outcome["not checked"] else 0


def changed(docs: list[Doc], since: str) -> list[Doc]:
    """The docs a change since commit `since` touches: a file of the doc, of a
    shared part it starts from, or its project.yml."""
    if not docs:
        return []
    root = projects.repo_root(docs[0].project.path).resolve()
    paths = [(root / line).resolve() for line in git(root, "diff", "--name-only", since, "HEAD").splitlines() if line]

    def touches(doc: Doc) -> bool:
        places = [doc.path.resolve()] + [d.resolve() for part in doc.project.config["parts"]
                                         if (d := doc.project.shared_dir(part))]
        return any(p == doc.project.file.resolve() or any(p.is_relative_to(place) for place in places)
                   for p in paths)
    return [d for d in docs if touches(d)]


def cmd_candidate(args: argparse.Namespace) -> int:
    """Each changed doc's drafts in the drafts tenant, and its gates on the engine."""
    from . import candidate
    docs: list[Doc] = []
    if args.names:
        for name in args.names:
            docs.extend(d for d in target(name)[1] if d not in docs)
    else:
        for file in projects.find(projects.repo_root(Path.cwd())):
            docs.extend(project_or_die(file).docs)
    if args.since:
        docs = changed(docs, args.since)
    if not docs:
        print("no docs changed: no candidates")
        return 0
    typst = resolve_typst()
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
        if doc.config.get("frozen"):
            print(f"{doc.label}: frozen as sent, no candidate")
            continue
        conf = settings.of(doc.project)
        if not conf.drafts:
            die(f"{projects.shown(doc.project.file)} names no drafts tenant: give storage.drafts there or in "
                f"{settings.ROOT_FILE}, such as documents-drafts")
        commit = git(conf.root, "rev-parse", "HEAD")
        slug = doc.label.replace("/", "-")
        results = [review.run(doc, checker, context) for checker in review.automatic(doc)]
        print(doc.label)
        for result in results:
            for line in result.lines():
                print(f"  {line}")
        records = [review.record(doc, r, at, version()) for r in results]
        try:
            drafts_token = token(candidate.STORAGE_AUDIENCE, "PUBDOC_DRAFTS_TOKEN")
            findings = candidate.findings_file(doc.project.name, doc.label, commit, records)
            findings_url = storage.upload(conf.storage_url, conf.drafts, f"{slug}-findings-{commit[:12]}.json",
                                          findings, f"{doc.label} at {commit[:12]}: findings", kept=False,
                                          auth=drafts_token)
            engine = candidate.Engine(conf.engine_url, conf.engine_group, conf.engine_hours)
            needed = candidate.reviewers_needed(doc.review())
            for v in doc.variants():
                if failure := build(doc, typst, v, timestamp=stamp, date=date):
                    print(f"  {v}: not a candidate: {failure}")
                    failed += 1
                    continue
                renders = []
                for r in doc.renders(v):
                    data = r.output.read_bytes()
                    name = f"{slug}-{v}-{r.layout}.{r.extension}"
                    url = storage.upload(conf.storage_url, conf.drafts, name, data,
                                         f"{doc.label} ({v}, {r.layout}) at {commit[:12]}: draft", kept=False,
                                         auth=drafts_token)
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
                print(f"  {v}: candidate {sha}, " + (f"{len(gates)} gate(s) for {conf.engine_group}: "
                                                    f"{', '.join(gates)}" if gates else "no human step, no gate"))
                for render in renders:
                    print(f"    {render['layout']}: {render['url']}")
                made.append({"doc": doc.label, "variant": v, "plan_sha256": sha, "plan": plan, "gates": gates})
        except (candidate.CandidateError, storage.StorageError) as e:
            die(f"{doc.label}: {e}")
    if args.json:
        Path(args.json).write_text(json.dumps(made, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(made)} candidate(s)" + (f", {failed} variant(s) not built" if failed else ""))
    return 1 if failed else 0


def cmd_open(args: argparse.Namespace) -> int:
    doc = one_doc(args.name)
    resolve_typst()
    prepare(doc)
    src = stage_site(doc)
    port = ["--port", args.port] if args.port else []
    os.chdir(src)
    command = curvenote("start", *port)
    os.execv(command[0], command)
    return 0  # pragma: no cover - execv does not return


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
        "commit_cmd": [*pubdoc, "approve", str(doc.path), "--variant", r.variant, "--show", r.layout],
    }


def cmd_preview(args: argparse.Namespace) -> int:
    r = pick(one_doc(args.name), args.variant, args.layout)
    out = r.doc.path / BUILD
    out.mkdir(exist_ok=True)
    write_if_changed(out / ".gitignore", IGNORE_ALL.encode())
    write_if_changed(out / "review-builder.yaml",
                     ("# Written by pubdoc preview: do not edit.\n"
                      + yaml.safe_dump(review_config(r), sort_keys=False)).encode())
    preview = need("review-builder-preview", "install review-builder: pipx install ~/git/review-builder")
    os.chdir(out)
    os.execv(preview, [preview, *([args.port] if args.port else [])])
    return 0  # pragma: no cover - execv does not return


def git(where: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True)
    if done.returncode != 0:
        die(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def approver(doc: Doc) -> str:
    """Who approves: $PUBDOC_APPROVER, else the GitHub login gh is signed in
    as. When the project names reviewers, it must be one of them."""
    who = os.environ.get("PUBDOC_APPROVER")
    if not who and shutil.which("gh"):
        done = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True)
        who = done.stdout.strip() if done.returncode == 0 else None
    if not who:
        die("cannot tell who approves: sign in with `gh auth login`, or set PUBDOC_APPROVER")
    reviewers = doc.project.config.get("roles", {}).get("reviewers")
    if reviewers and who not in reviewers:
        die(f"{who} is not one of {projects.shown(doc.project.file)}'s reviewers ({', '.join(reviewers)})")
    return who


def person_token(service: str, override: str) -> str:
    """$`override`, else the approver's own token for `service` ("storage" or "engine") from
    integrations' sign-in at this machine, signing them in when needed."""
    if os.environ.get(override):
        return os.environ[override]
    from integrations.calls import Caller
    from integrations.storage_token import ENGINE, STORAGE, access_token
    try:
        return access_token(Caller("pubdoc", "approve"), ENGINE if service == "engine" else STORAGE).access_token
    except Exception as e:  # noqa: BLE001 - not signed in, the sign-in refused, or an unsafe session file
        die(f"no token for {service}: {e}")


def signed_off_plans(doc: Doc, conf: settings.Settings, variants: list[str],
                     given: list[str]) -> dict[str, tuple[dict, list, str]]:
    """Each variant's candidate plan, the gates whose decisions approve it, and the drafts'
    token; {} for a doc approved as before (no human step, or a repository that makes no
    candidates: no storage.drafts). Dies unless the gates given approve each variant."""
    from . import candidate, gates
    needed = candidate.reviewers_needed(doc.review())
    if not needed or not conf.drafts:
        if given:
            die(f"--gate is for a doc whose candidates have reviewers: {doc.label} "
                + ("has no human review step" if not needed else "is in a repository that names no storage.drafts"))
        return {}
    if not given:
        die(f"{doc.label} is approved on its reviewers' sign-off: give the gates its candidate opened, each with "
            f"--gate ID (the candidate run names them, as does {conf.engine_url}/approvals)")
    token = person_token("engine", "PUBDOC_ENGINE_READ_TOKEN")
    try:
        read = gates.checked([gates.read(conf.engine_url, g, token) for g in dict.fromkeys(given)],
                             doc.label, conf.engine_group)
        found = {v: gates.approved(read, v, needed) for v in variants}
    except gates.GateError as e:
        die(str(e))
    for v, (plan, _) in found.items():
        if doc in changed([doc], str(plan.get("commit", ""))):
            die(f"{doc.label} ({v}) has changed since the commit its candidate was made from, "
                f"{str(plan.get('commit', ''))[:12]}: its reviewers did not see this; make a new candidate")
    drafts_token = person_token("storage", "PUBDOC_DRAFTS_READ_TOKEN")
    return {v: (plan, decided, drafts_token) for v, (plan, decided) in found.items()}


def reviewed_drafts(doc: Doc, conf: settings.Settings, typst: str, variant: str, plan: dict,
                    approval: versions.Approval, token: str) -> None:
    """Put the drafts the reviewers saw where approve signs from, each checked against the
    plan's SHA-256; a rebuild here only cross-checks them, and only warns."""
    base = f"{conf.storage_url}/{conf.drafts}/"
    by_layout = {r["layout"]: r for r in plan.get("renders", [])}
    rebuilt = build(doc, typst, variant, timestamp=approval.timestamp, date=approval.date, log=[])
    if rebuilt:
        print(f"warning: {doc.label} ({variant}) did not rebuild here ({rebuilt}): signing the reviewed drafts")
    for r in doc.renders(variant):
        draft = by_layout.get(r.layout)
        if draft is None:
            die(f"the candidate of {doc.label} ({variant}) has no {r.layout} render: make a new candidate")
        try:
            data = storage.download(draft["url"], draft["sha256"], base, token)
        except storage.StorageError as e:
            die(f"the reviewed draft of {r.layout} could not be fetched: {e}")
        if not rebuilt and r.output.is_file() and storage.sha256(r.output.read_bytes()) != draft["sha256"]:
            print(f"warning: {r.layout} rebuilt here differs from the reviewed draft: signing the draft "
                  f"(PDFs are not byte-reproducible across machines)")
        r.output.parent.mkdir(parents=True, exist_ok=True)
        r.output.write_bytes(data)


def cmd_approve(args: argparse.Namespace) -> int:
    """Build, upload, sign and record a version of each variant asked for."""
    doc = one_doc(args.name)
    if doc.config.get("frozen"):
        die(f"{doc.label} is frozen: it is kept exactly as signed. To make a new version, "
            f"remove `frozen` from {projects.shown(doc.path / projects.DOC_FILE)} first")
    variants = [args.variant] if args.variant else doc.variants()
    for v in variants:
        if v not in doc.variants():
            die(f"{doc.label} has no variant {v} ({', '.join(doc.variants())})")
    conf = settings.of(doc.project)
    root = conf.root
    if not args.allow_dirty:
        dirty = git(root, "status", "--porcelain", "--untracked-files=all", "--",
                    str(doc.project.path), str(conf.corpus))
        if dirty:
            die(f"commit these first, so the version names the sources it was built from:\n{dirty}")
    for step in doc.review():
        for checker in step.get("automatic", []):
            if checker != "build" and not registry.CHECKERS[checker].implemented:
                print(f"note: checker {checker!r} is not implemented yet; approving without it")
    date = args.date or datetime.date.today().isoformat()
    approval = versions.Approval(approver=approver(doc), date=date, commit=git(root, "rev-parse", "HEAD"),
                                 rebuilt_from=args.rebuilt_from or "", pubdoc=version(),
                                 signed=versions.now())
    from . import gates
    signed_off = signed_off_plans(doc, conf, variants, args.gate)
    typst = resolve_typst()
    shown = None
    drafts: list[str] = []
    for v in variants:
        renders = doc.renders(v)
        review = None
        if signed_off:
            plan, decided, token = signed_off[v]
            approval_v = dataclasses.replace(approval, date=args.date or plan.get("date") or approval.date)
            reviewed_drafts(doc, conf, typst, v, plan, approval_v, token)
            review = gates.claims(doc.review(), plan, decided)
            drafts += [r["url"] for r in plan["renders"]] + [plan["findings"]["url"]]
            print(f"{doc.label} ({v}): signed off by {len(decided)} reviewer(s) on candidate "
                  f"{decided[0].plan_sha256[:12]}: {', '.join(g.decided_by.get('subject', '?') for g in decided)}")
        else:
            approval_v = approval
            if failure := build(doc, typst, v, timestamp=approval.timestamp, date=approval.date):
                die(failure)
        try:
            entry = versions.publish(doc, v, approval_v, renders, doc_files(doc), review)
        except (versions.VersionError, storage.StorageError) as e:
            die(str(e))
        print(f"approved version {entry['version']} of {doc.label} ({v}): {entry['publet']}")
        for layout, render in entry["renders"].items():
            print(f"  {layout}: {render['url']}")
            if layout == args.show or (shown is None and not args.show):
                shown = render["url"]
    if drafts and not args.keep_drafts:
        token = signed_off[variants[0]][2]
        for url in dict.fromkeys(drafts):
            try:
                storage.delete(url, f"{conf.storage_url}/{conf.drafts}/", token)
            except storage.StorageError as e:
                print(f"warning: the draft {url} was not deleted ({e}); the drafts tenant's expiry removes it")
    print(f"commit {projects.shown(versions.index_path(doc))} and {projects.shown(conf.corpus)}")
    # review-builder's Accept button links to the last line printed.
    if shown:
        print(shown)
    return 0


def cmd_versions(args: argparse.Namespace) -> int:
    doc = one_doc(args.name)
    index = versions.read_index(doc)
    if not index["versions"]:
        print(f"{doc.label} has no versions yet")
        return 0
    for entry in index["versions"]:
        rebuilt = f", rebuilt from {entry['rebuilt_from']}" if entry.get("rebuilt_from") else ""
        print(f"{entry['variant']} v{entry['version']}  {entry['approved']}  by {entry['approved_by']}"
              f"  {entry['publet']}{rebuilt}")
        for layout, render in entry["renders"].items():
            print(f"    {layout}: {render['url']}")
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    doc = one_doc(args.name)
    entries = [e for e in versions.read_index(doc)["versions"]
               if (not args.variant or e["variant"] == args.variant)
               and (args.version is None or int(e["version"]) == args.version)]
    if not entries:
        die(f"{doc.label} has no such version")
    entry = entries[0]
    layouts = [args.layout] if args.layout else list(entry["renders"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for layout in layouts:
        render = entry["renders"].get(layout)
        if not render:
            die(f"version {entry['version']} of {doc.label} has no {layout} render "
                f"({', '.join(entry['renders'])})")
        name = Path(render["url"]).name
        try:
            target = storage.save(render["url"], render["sha256"],
                                  versions.tenant_base(settings.of(doc.project)), out / name)
        except storage.StorageError as e:
            die(str(e))
        print(target)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    files = projects.find(Path(args.path))
    problems, checked, corpora, seen = [], 0, set(), []
    for file in files:
        project, found, _ = load_checked(file)
        if not project:
            problems.extend(str(p) for p in found)
            continue
        seen.append(project)
        for doc in project.docs:
            if not versions.index_path(doc).is_file():
                continue
            corpus = settings.of(project).corpus
            try:
                if corpus not in corpora:
                    found = versions.verify_corpus(corpus)
                    corpora.add(corpus)
                    problems.extend(found)
                problems.extend(versions.verify_doc(doc, args.remote))
            except versions.VersionError as e:
                problems.append(f"{doc.label}: {e}")
            checked += 1
    for corpus in sorted(corpora):
        signer = versions.lock(corpus).get("corpus", {}).get("key")
        trusted = next((settings.of(p).key for p in seen if settings.of(p).corpus == corpus), None)
        if not trusted:
            print(f"note: {projects.shown(corpus)} is signed by {signer}; no corpus.key names the key "
                  "to trust, so that one is accepted")
    notes = [p for p in problems if p.startswith("note: ")]
    problems = [p for p in problems if not p.startswith("note: ")]
    for note in notes:
        print(note)
    for problem in problems:
        print(f"pubdoc: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"verified {checked} doc(s)' versions against {len(corpora)} signed corpus(es)"
          + (", and every render in storage" if args.remote else ""))
    return 0


def cmd_corpus(args: argparse.Namespace) -> int:
    project = None
    if args.project:
        file = Path(args.project) / projects.PROJECT_FILE
        if not file.is_file():
            die(f"{args.project} is not a project: it holds no {projects.PROJECT_FILE}")
        project = project_or_die(file)
        root = projects.repo_root(project.path).resolve()
    else:
        root = projects.repo_root(Path.cwd()).resolve()
    try:
        done = corpus.init(project, root, args.backup_name, args.bitwarden_project, not args.no_backup,
                           key_created=args.key_created)
    except (corpus.CorpusError, versions.VersionError) as e:
        die(str(e))
    for line in done or ["nothing to do: the corpus, its key and its backup are in place"]:
        print(line)
    print("commit the corpus's corpus.json and the config naming its key, if either changed")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    try:
        report = compare.compare(Path(args.first), Path(args.second))
    except compare.CompareError as e:
        die(str(e))
    for line in report.lines():
        print(line)
    return 0 if report.same else 1


def cmd_linkedin(args: argparse.Namespace) -> int:
    source = Path(args.index)
    if not source.is_file():
        die(f"{args.index} does not exist")
    node = need("node", "install Node.js (https://nodejs.org)")
    with tempfile.TemporaryDirectory(prefix="pubdoc-") as scratch:
        script = install_plugins(Path(scratch)) / "linkedin-text.mjs"
        return subprocess.call([node, str(script), str(source)])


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


def cmd_new_project(args: argparse.Namespace) -> int:
    path = Path(args.path)
    name = path.resolve().name
    if (path / projects.PROJECT_FILE).exists():
        die(f"{args.path}/{projects.PROJECT_FILE} exists already")
    if not re.fullmatch(projects.NAME_PATTERN, name):
        die(f"{name!r} is not a project name: use lowercase letters, digits and hyphens")
    (path / "draft").mkdir(parents=True, exist_ok=True)
    (path / projects.PROJECT_FILE).write_text(
        NEW_PROJECT.format(name=name, purpose=args.purpose, template=EXAMPLE_TEMPLATE.as_posix()),
        encoding="utf-8")
    if not (path / "draft" / "main.md").exists():
        (path / "draft" / "main.md").write_text(NEW_DOC.format(name=name), encoding="utf-8")
    # The project's own copy of pubdoc's example template, left alone when it is there already.
    template = path / EXAMPLE_TEMPLATE
    if not template.exists():
        for rel, data in packaged("example-template").items():
            (template / rel).parent.mkdir(parents=True, exist_ok=True)
            (template / rel).write_bytes(data)
    print(f"wrote {args.path}/{projects.PROJECT_FILE}, a first doc, {args.path}/draft/main.md, "
          f"and its template, {args.path}/{EXAMPLE_TEMPLATE.as_posix()}")
    return 0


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


def cmd_init(_: argparse.Namespace) -> int:
    release = version()
    path = Path(LAUNCHER)
    if path.is_dir():
        die(f"./{LAUNCHER} is a directory, such as an old pubdoc submodule; remove it first")
    path.write_text(launcher(), encoding="utf-8")
    path.chmod(0o755)
    Path(PIN).write_text(f"{DISTRIBUTION} @ {WHEEL_URL.format(version=release)}\n", encoding="utf-8")
    print(f"wrote ./{LAUNCHER}, which runs the pubdoc ./{PIN} pins: {release}")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pubdoc", description=__doc__.splitlines()[0])
    p.add_argument("--version", action="version", version=f"pubdoc {version()}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name, func, help_text, *params):
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        for param, kwargs in params:
            cmd.add_argument(param, **kwargs)
        cmd.set_defaults(func=func)

    doc = ("name", {"help": "a doc's directory, <project>/<doc>"})
    where = ("path", {"nargs": "?", "default": ".",
                      "help": "where to look: every project.yml git knows of below it, "
                              "or the project it is in (default: here)"})
    variant = ("variant", {"nargs": "?", "help": "a variant; optional when only one is left"})
    layout = ("layout", {"nargs": "?", "help": "a PDF layout; optional when only one is left"})
    port = ("--port", {"help": "the port to serve on"})
    add("check", cmd_check, "check every project.yml and doc.yml: the schema, and every "
        "name they refer to", where)
    add("list", cmd_list, "the projects and their docs", where)
    add("variants", cmd_variants, "a doc's variants", doc)
    add("open", cmd_open, "a live Curvenote site of a doc", doc, port)
    add("build", cmd_build, "every variant x layout of a doc (or of each doc of a project) into "
        "<doc>/build/<variant>/<layout>.<ext>; --all builds every doc here, reporting each that fails",
        ("name", {"nargs": "?", "help": "a doc, <project>/<doc>, or a project"}),
        ("--all", {"action": "store_true", "help": "every doc of every project in this repository"}),
        ("--variant", {"help": "only this variant"}),
        ("--layout", {"help": "only this layout"}),
        ("--date", {"help": "the doc's date, YYYY-MM-DD, as approve gives it: printed by the template "
                    "unless a part sets its own, and the PDFs' creation time"}))
    add("candidate", cmd_candidate, "on main, after a merge: each changed doc's checks, its drafts in the drafts "
        "tenant for its reviewers, and a gate on the engine's approvals page per reviewer its human steps need",
        ("names", {"nargs": "*", "metavar": "doc", "help": "docs or projects (default: every doc here)"}),
        ("--since", {"metavar": "COMMIT", "help": "only the docs a change since COMMIT touches"}),
        ("--json", {"metavar": "FILE", "help": "also write the candidates, their plans and gate ids, to FILE"}))
    add("review", cmd_review, "run each doc's review steps: with --automatic, every checker its project.yml "
        "names, each reporting its version and passed, failed or skipped; exits non-zero unless every doc passed",
        ("names", {"nargs": "*", "metavar": "doc", "help": "docs or projects (default: every doc here)"}),
        ("--automatic", {"action": "store_true", "help": "the automatic checkers"}),
        ("--only", {"action": "append", "default": [], "metavar": "CHECKER",
                    "help": "run only this checker of each doc's (again for more): a nightly job's links"}),
        ("--advisory", {"action": "append", "default": [], "metavar": "CHECKER",
                        "help": "say this checker's findings as notes, blocking nothing (again for more): "
                                "a pull request's links, whose answer depends on the world"}),
        ("--egress", {"metavar": "NODE", "help": "links' requests leave from this node, the one the project has "
                      "attached (integrations' net.exit); an empty NODE is no node attached. A node that can't "
                      "be used leaves links unchecked, which blocks nothing"}),
        ("--json", {"metavar": "FILE", "help": "also write each result as a JSON line to FILE, a fact "
                                               "for a history kept elsewhere (observability)"}))
    add("preview", cmd_preview, "review-builder's watch, build and Accept loop over one PDF render",
        doc, variant, layout, port)
    add("approve", cmd_approve, "build each variant of a doc, upload its renders to storage, sign a version "
        "publet for it and record it in <doc>/versions/versions.yml", doc,
        ("--variant", {"help": "only this variant"}),
        ("--show", {"metavar": "LAYOUT", "help": "print this layout's address last, for review-builder"}),
        ("--date", {"help": "the approval date, YYYY-MM-DD (default: today)"}),
        ("--rebuilt-from", {"metavar": "COMMIT", "help": "the commit whose sources an earlier approved "
                            "version was built from, for one rebuilt to replace it"}),
        ("--allow-dirty", {"action": "store_true", "help": "approve with uncommitted changes"}),
        ("--gate", {"action": "append", "default": [], "metavar": "ID",
                    "help": "a gate the doc's candidate opened (again for each): its reviewers' decisions, read "
                            "with your own engine token, approve the drafts that are signed"}),
        ("--keep-drafts", {"action": "store_true", "help": "leave the signed drafts in the drafts tenant"}))
    add("versions", cmd_versions, "a doc's versions, newest first", doc)
    add("fetch", cmd_fetch, "download a version's renders, checked against its publet", doc,
        ("version", {"nargs": "?", "type": int, "help": "a version number (default: the latest)"}),
        ("--variant", {"help": "this variant's versions"}),
        ("--layout", {"help": "only this layout"}),
        ("--out", {"default": ".", "help": "the directory to save into (default: here)"}))
    add("verify", cmd_verify, "check every versions.yml against its corpus's signed publets", where,
        ("--remote", {"action": "store_true", "help": "and that every render in storage has its checksum"}))
    add("corpus", cmd_corpus, "make the corpus versions are signed in, and its key, once (or rebuild its "
        "store around a key restored with pubsec signing-key restore), and back the key up",
        ("action", {"choices": ["init"], "help": "init: make what is missing"}),
        ("project", {"nargs": "?", "help": "a project that names its own corpus (default: the repository's)"}),
        ("--bitwarden-project", {"metavar": "ID", "help": "the Bitwarden project the key is backed up to, "
                                 "when pubrules.json does not declare the key yet"}),
        ("--backup-name", {"metavar": "NAME", "help": "the backup's name there, when not declared yet"}),
        ("--no-backup", {"action": "store_true", "help": "do not run pubsec signing-key backup"}),
        ("--key-created", {"metavar": "INSTANT", "help": "when a restored key was made (RFC 3339 UTC), "
                           "needed only when its key object is not committed in the corpus's objects/; "
                           f"default {corpus.LEGACY_CREATED}, pub 0.4's"}))
    add("compare", cmd_compare, "whether two PDFs are the same document: pages, text, pixels",
        ("first", {"help": "a PDF"}), ("second", {"help": "another PDF"}))
    add("linkedin", cmd_linkedin, "a CV's plain-text export for LinkedIn",
        ("index", {"help": "the CV's Markdown file"}))
    add("init", cmd_init, f"write ./pubdoc and {PIN}, which pins this release for it to run with uvx")
    add("new-project", cmd_new_project, "start a document project: a project.yml and a first doc",
        ("path", {"help": "the project's directory; its name is the project's"}),
        ("--purpose", {"default": "Say what this project is for", "help": "the project's purpose"}))
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
