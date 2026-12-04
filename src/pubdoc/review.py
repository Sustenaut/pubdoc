"""A doc's review steps: the automatic checkers its project.yml names, run
by `pubdoc review --automatic`.

Each checker gives a `Result`: its name, its own version, a status and the
findings behind it. `passed` and `failed` are the checker's verdict;
`skipped` is a checker pubdoc registers but cannot run yet, which is never
counted as passed. A doc passes its automatic review when no checker
failed and none was skipped: a step that could not run has not shown
anything.

    build         every variant and layout the doc keeps builds, and no tool
                  warns of a missing font or an unresolved reference
    links         not yet available
    spelling      not yet available
    private-info  not yet available
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field

from . import registry
from .projects import Doc

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"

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

    def lines(self) -> list[str]:
        head = f"{self.checker} ({self.version}): {self.status}"
        return [head, *(f"  {f}" for f in self.findings)]


@dataclass
class Context:
    """What a checker needs from pubdoc: building is cli's, which imports
    this module, so it is handed in rather than imported."""
    build: Callable[[Doc, list[str]], str | None]
    tool_versions: Callable[[], str]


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


CHECKS: dict[str, Callable[[Doc, Context], Result]] = {
    "build": check_build,
}


def run(doc: Doc, checker: str, context: Context) -> Result:
    if checker not in CHECKS or not registry.CHECKERS[checker].implemented:
        return Result(checker, "not yet available", SKIPPED, ["this pubdoc cannot run it yet, so it was not run"])
    return CHECKS[checker](doc, context)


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
