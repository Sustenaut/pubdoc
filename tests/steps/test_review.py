"""Steps for `pubdoc review`: the shared ones are conftest's and pubrules's plugin's."""

from __future__ import annotations

from pytest_bdd import given, parsers, scenarios

scenarios("review.feature")

WARN = {"typst": "PUBDOC_TEST_TYPST_WARN", "Curvenote": "PUBDOC_TEST_NPX_WARN"}


@given(parsers.parse('{tool} warns "{warning}"'))
def tool_warns(env, tool, warning):
    env[WARN[tool]] = warning
