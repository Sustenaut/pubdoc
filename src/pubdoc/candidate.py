"""`pubdoc candidate`: a doc's drafts for its reviewers, and the gates they sign off on.

Run by the docs workflow on main after a merge (or by hand there, for a named doc),
never on a pull request: for each changed doc that is not frozen, it runs the doc's
automatic checkers, builds each variant, writes each render to the project's drafts
tenant (storage's `documents-drafts`, kept only until its expiry) with the findings
beside them, and opens one gate on the convergence engine per reviewer the doc's
human steps need, for each variant. A gate's plan names only identities and
SHA-256s, so it is a few hundred bytes of the engine's 8 KB:

    {"schema": "pubdoc-candidate/1", "project": ..., "doc": ..., "variant": ...,
     "commit": ..., "renders": [{"layout", "name", "sha256", "url"}],
     "checks": [{"checker", "version", "status"}], "findings": {"sha256", "url"}}

The engine binds each decision to the plan's SHA-256, the candidate's id, and a
render's address is its SHA-256: the bytes a reviewer opens are the bytes approve
signs.

Both writes go with the workflow's own GitHub OIDC token, one for each audience:
storage's, which the drafts tenant takes from the docs workflow on main alone, and
the engine's, which takes a gate from a repository of its owners on main.
$PUBDOC_DRAFTS_TOKEN and $PUBDOC_ENGINE_TOKEN stand in for them (a test's).
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from pubcli import Denied, No, Unavailable

from . import storage
from .errors import Stopped

SCHEMA = "pubdoc-candidate/1"
FINDINGS = "pubdoc-findings/1"
PLAN_LIMIT = 8 * 1024  # the engine's limit on a gate's plan
STORAGE_AUDIENCE = "storage.sustenaut.eu"
ENGINE_AUDIENCE = "https://convergence.sustenaut.eu"


class CandidateError(Stopped):
    kind = Unavailable


def may_ask(override: str, audience: str) -> None:
    """Refuse where no token for `audience` can be had, before the plan. The token itself is asked
    for when it is used, as it lasts only minutes."""
    if not (os.environ.get(override) or (os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
                                         and os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN"))):
        raise CandidateError(f"no token for {audience}: candidate runs in a GitHub Actions job with "
                             f"id-token: write (or set {override})", Denied)


def oidc_token(audience: str, override: str) -> str:
    """$`override` when set, else the GitHub Actions job's OIDC token for
    `audience` (the job needs `id-token: write`)."""
    if os.environ.get(override):
        return os.environ[override]
    may_ask(override, audience)
    url, bearer = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"], os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]
    sep = "&" if "?" in url else "?"
    request = urllib.request.Request(f"{url}{sep}audience={urllib.parse.quote(audience, safe='')}",
                                     headers={"Authorization": f"Bearer {bearer}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            value = json.loads(answer.read()).get("value")
    except (urllib.error.URLError, ValueError) as e:
        raise CandidateError(f"GitHub gave no OIDC token for {audience}: {e}") from None
    if not value:
        raise CandidateError(f"GitHub gave no OIDC token for {audience}")
    return value


def plan_text(plan: dict[str, Any]) -> str:
    """The plan as the gate carries it: JSON, sorted, compact."""
    return json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def plan_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def findings_file(project: str, doc: str, commit: str, records: list[dict]) -> bytes:
    """Every checker's result for one doc at one commit, as the drafts beside it."""
    return (json.dumps({"schema": FINDINGS, "project": project, "doc": doc, "commit": commit,
                        "results": records}, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def reviewers_needed(steps: list[dict]) -> int:
    """How many distinct reviewers the doc's human steps ask for: one gate each."""
    return max((int(s.get("human", {}).get("reviewers", 0)) for s in steps if "human" in s), default=0)


@dataclass
class Engine:
    """The convergence engine's requests route, as candidate uses it: one gate."""

    url: str
    group: str
    hours: int
    token: str = field(repr=False, default="")

    def gate(self, text: str) -> dict:
        if len(text.encode("utf-8")) > PLAN_LIMIT:
            raise CandidateError(f"a plan of {len(text.encode('utf-8'))} bytes is over the engine's {PLAN_LIMIT}", No)
        body = json.dumps({"kind": "gate", "plan": text, "group": self.group, "hours": self.hours}).encode()
        request = urllib.request.Request(f"{self.url}/requests", data=body, method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": f"Bearer {self.token}",
                                                  "User-Agent": storage._agent()})
        try:
            with storage._OPENER.open(request, timeout=60) as answer:
                return json.loads(answer.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise CandidateError(f"the engine refused the gate: {e.code} {detail}") from None
        except urllib.error.URLError as e:
            raise CandidateError(f"the engine did not answer: {e.reason}") from None
