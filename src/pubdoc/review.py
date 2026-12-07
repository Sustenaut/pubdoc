"""A doc's review steps: the automatic checkers its project.yml names, run
by `pubdoc review --automatic`.

Each checker gives a `Result`: its name, its own version, a status and the
findings behind it. `passed` and `failed` are the checker's verdict;
`skipped` is a checker pubdoc registers but cannot run yet, which is never
counted as passed. A doc passes its automatic review when no checker
failed and none was skipped: a step that could not run has not shown
anything. `unchecked` is links run with `--egress` when that egress can't be
used (no node attached, or the node unavailable): its https links were not
tried, which blocks nothing and is said in its notes.

    build         every variant and layout the doc keeps builds, and no tool
                  warns of a missing font or an unresolved reference
    links         every https link in the doc's sources answers (integrations'
                  web.links), and every {pub} role names a publet of the
                  repository's publets-local.json; an http link is noted,
                  not tried
    spelling      codespell over the doc's sources finds nothing, the
                  project's words.txt (one word a line) aside; run through
                  integrations' local.tools, so a missing codespell skips it
    private-info  not yet available
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import projects, registry
from .projects import Doc

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
# A frozen doc's checkers but build: skipped on purpose, which counts as passed.
FROZEN = "skipped (frozen as sent)"
# A checker run with --advisory: what it found is said as notes and blocks nothing.
ADVISORY = "passed (advisory)"
# links with --egress that can't be used: its https links were not tried.
UNCHECKED = "unchecked"

# A tool's warning that a render silently differs from its source: a font
# fell back to another, or a reference, citation or label resolved to
# nothing. Typst says `warning: unknown font family: ...`; Curvenote (MyST)
# names a reference, cross-reference, citation or label it cannot find.
WARNINGS = re.compile(
    r"unknown font family"
    r"|(?:reference|cross-reference|citation|label)s? (?:not found|could not be resolved|is not defined|does not exist)"
    r"|unknown (?:reference|citation|label)"
    r"|no (?:target|label) (?:found )?for",
    re.IGNORECASE,
)


@dataclass
class Result:
    checker: str
    version: str
    status: str
    findings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # said, but not why it failed

    def lines(self) -> list[str]:
        head = f"{self.checker}{f' ({self.version})' if self.version else ''}: {self.status}"
        return [head, *(f"  {f}" for f in self.findings), *(f"  note: {n}" for n in self.notes)]


@dataclass
class Context:
    """What a checker needs from pubdoc: building is cli's, which imports
    this module, so it is handed in rather than imported."""
    build: Callable[[Doc, list[str]], str | None]
    tool_versions: Callable[[], str]
    # integrations' web.links client (`resolve(url)`), or its FakeLinks in a test.
    links: Any = None
    links_version: str = ""
    # integrations' Caller, which runs codespell as local.tools' codespell-local.
    caller: Any = None
    # Why links can't try https links this run ("no egress attached", "exit
    # unavailable: ..."), or "" when it can.
    unchecked: str = ""
    # The node links' requests leave from (--egress), or "" for this machine.
    via: str = ""
    # Each URL's answer, once per review, however many docs cite it.
    resolved: dict[str, Any] = field(default_factory=dict)


def warnings(output: list[str]) -> list[str]:
    """The lines of the tools' output that say a render is not what its
    sources ask for, each once, in the order they came."""
    found: list[str] = []
    for chunk in output:
        for line in chunk.splitlines():
            line = line.strip()
            if WARNINGS.search(line) and line not in found:
                found.append(line)
    return found


def check_build(doc: Doc, context: Context) -> Result:
    output: list[str] = []
    failure = context.build(doc, output)
    findings = [failure] if failure else []
    findings += warnings(output)
    return Result("build", context.tool_versions(), FAILED if findings else PASSED, findings)


def sources(doc: Doc) -> list[Path]:
    """The Markdown files the doc's renders are made from (its own parts and the
    shared ones they start from), each once, and each one's refs.bib beside it."""
    found: list[Path] = []
    for render in doc.renders():
        for path in (render.source, render.source.parent / "refs.bib"):
            if path.is_file() and path not in found:
                found.append(path)
    return found


URL = re.compile(r"\bhttps?://[^\s<>()\[\]{}\"'`|\\]+")
PUB_ROLE = re.compile(r"\{pub\}`([^`]+)`")
TRAILING = ".,;:!?*_"


def publets(doc: Doc) -> dict[str, Any] | None:
    """The repository's publets-local.json, the names {pub} may use, found upwards from the doc."""
    for directory in [doc.path, *doc.path.parents]:
        file = directory / "publets-local.json"
        if file.is_file():
            return json.loads(file.read_text(encoding="utf-8"))
    return None


def check_links(doc: Doc, context: Context) -> Result:
    findings: list[str] = []
    notes: list[str] = []
    names = publets(doc)
    for path in sources(doc):
        where = projects.shown(path)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for found in URL.finditer(line):
                url = found.group().rstrip(TRAILING)
                if not url.startswith("https://"):
                    notes.append(f"{where}:{number}: {url}: not https, not tried")
                    continue
                if context.unchecked:
                    continue
                if url not in context.resolved:
                    context.resolved[url] = context.links.resolve(url)
                answer = context.resolved[url]
                if not answer.ok:
                    findings.append(f"{where}:{number}: {url}: {answer.detail or 'no answer'}")
            for role in PUB_ROLE.finditer(line):
                name = role.group(1).strip()
                # As pub-plugin.mjs resolves it: a trailing + asks for the plural, and
                # local names are lower case.
                local = name.removesuffix("+").lower()
                if names is None:
                    findings.append(f"{where}:{number}: {{pub}}`{name}`: there is no publets-local.json "
                                    "above the doc to name publets")
                elif local not in names:
                    findings.append(f"{where}:{number}: {{pub}}`{name}` names no publet in publets-local.json")
    if context.unchecked:
        return Result("links", context.links_version, FAILED if findings else UNCHECKED, findings,
                      [context.unchecked, *notes])
    if context.via:
        notes.insert(0, f"tried through the egress of {context.via}")
    return Result("links", context.links_version, FAILED if findings else PASSED, findings, notes)


def check_spelling(doc: Doc, context: Context) -> Result:
    from integrations.calls import Unavailable
    files = [p for p in sources(doc) if p.suffix == ".md"]
    words = doc.project.path / "words.txt"
    ignore = ["--ignore-words", str(words)] if words.is_file() else []
    try:
        version = context.caller.run("local.tools", "codespell-local", ["codespell", "--version"]).text().strip()
        # Words inside a link are the link's (ore.exeter.ac.uk), not the doc's prose.
        result = context.caller.run("local.tools", "codespell-local",
                                    ["codespell", "--uri-ignore-words-list", "*", *ignore, *[str(f) for f in files]])
    except Unavailable:
        return Result("spelling", "codespell: not installed", SKIPPED, ["codespell is not installed, so it was not run"])
    findings = [projects.shown(Path(line.split(":", 1)[0])) + ":" + line.split(":", 1)[1]
                if ":" in line else line for line in result.text().splitlines() if line.strip()]
    if result.exit not in (0, 65) and not findings:
        findings = [f"codespell exited {result.exit}: {result.error_text().strip()[:300]}"]
    return Result("spelling", f"codespell {version}", FAILED if result.exit else PASSED, findings)


CHECKS: dict[str, Callable[[Doc, Context], Result]] = {
    "build": check_build,
    "links": check_links,
    "spelling": check_spelling,
}


def run(doc: Doc, checker: str, context: Context) -> Result:
    if doc.config.get("frozen") and checker != "build":
        # Kept exactly as signed: what it says may not change, so only its build is checked.
        return Result(checker, "", FROZEN)
    if checker not in CHECKS or not registry.CHECKERS[checker].implemented:
        return Result(checker, "not yet available", SKIPPED, ["this pubdoc cannot run it yet, so it was not run"])
    return CHECKS[checker](doc, context)


def advisory(result: Result) -> Result:
    """A failed result said as notes that block nothing, as a pull request's CI
    takes a checker whose answer depends on the world, not the change (links)."""
    if result.status != FAILED:
        return result
    return Result(result.checker, result.version, ADVISORY, [],
                  [*(f"advisory: {f}" for f in result.findings), *result.notes])


def record(doc: Doc, result: Result, at: str, pubdoc: str, *, advisory: bool = False) -> dict:
    """One result as a fact: a line of --json's file, for a history kept elsewhere.
    It is the checker's own verdict, taken before --advisory says it as notes:
    `advisory` says only that the run let it block nothing."""
    return {"doc": doc.label, "checker": result.checker, "version": result.version,
            "status": result.status, "findings": result.findings, "notes": result.notes,
            "advisory": advisory, "at": at, "pubdoc": pubdoc}


def automatic(doc: Doc) -> list[str]:
    """The checkers the doc's review steps name, in step order, each once."""
    names: list[str] = []
    for step in doc.review():
        for checker in step.get("automatic", []):
            if checker not in names:
                names.append(checker)
    return names


def first_line(argv: list[str]) -> str:
    """A program's `--version` answer, its first line, or why there is none."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return f"{argv[0]}: no version"
    text = (done.stdout or done.stderr).strip()
    return text.splitlines()[0] if text else f"{argv[0]}: no version"
