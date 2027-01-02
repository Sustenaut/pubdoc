"""Steps for pubdoc's command line: what --describe says, and the versions it runs with."""

from __future__ import annotations

import json
import tomllib
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from pytest_bdd import scenarios, then, when

scenarios("command-line.feature")

PROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def described(commands):
    """Each command `--describe` names, those in a group included."""
    for one in commands:
        yield from described(one["commands"]) if one["commands"] else [one]


@then("the commands are:")
def the_commands(result, datatable):
    have = [[c["path"], c["writes"] or "no", ", ".join(c["for"])]
            for c in described(json.loads(result.stdout)["commands"])]
    assert sorted(have) == datatable[1:], have


@when("each package pubdoc requires is looked up", target_fixture="required")
def looked_up():
    """pyproject.toml's own ranges, which uvx resolves, not the checkout's installed metadata."""
    wanted = [Requirement(line) for line in tomllib.loads(PROJECT.read_text())["project"]["dependencies"]]
    return {r: metadata.version(r.name) for r in wanted}


@then("it is installed at a version pubdoc allows")
def installed_versions(required):
    assert required and all(version in r.specifier for r, version in required.items()), required
