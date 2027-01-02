"""The sign-off a version is approved on: the gates `pubdoc candidate` opened on the
convergence engine, as their reviewers decided them.

`pubdoc approve <doc> --gate ID ...` reads each gate with the approver's own team-realm
token (`integrations engine-token`'s, from the sign-in's client convergence-cli): a
member of a gate's group reads it, its plan's text and who decided it (subject, email,
group, when). A variant is approved only on one candidate's plan, the same plan SHA-256
in every gate given for it, and only when as many distinct reviewers (by their realm
subject id) approved it as its human steps need: any member of the group may decide any
gate, so two gates one person decided are one reviewer. A gate declined, of another
group, of another doc, or whose plan is not the one its SHA-256 names, refuses the lot.

What a decision said goes into the version's `review` claims as the engine returned it,
with its SHA-256, so the corpus signature covers it. It is the approver's to keep: an
email is printed nowhere but in the signed version.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from pubcli import Unavailable

from . import candidate, storage
from .errors import Stopped


class GateError(Stopped):
    """The reviewers' answer isn't a yes, or isn't one for these sources."""


@dataclass
class Gate:
    """One gate as a member of its group reads it."""

    id: str
    state: str
    group: str
    plan_sha256: str
    plan_text: str
    decided_by: dict[str, str]
    decided_at: str
    plan: dict[str, Any] = field(default_factory=dict)

    def decision(self) -> dict[str, str]:
        """The decision as the claim keeps it, in the engine's own words."""
        return {"gate": self.id, "plan_sha256": self.plan_sha256, "decision": self.state,
                "subject": self.decided_by.get("subject", ""), "email": self.decided_by.get("email", ""),
                "group": self.decided_by.get("group", ""), "decided_at": self.decided_at}


def decision_sha256(decision: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(decision, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read(engine_url: str, gate_id: str, token: str) -> Gate:
    """The gate, read with the approver's own token."""
    request = urllib.request.Request(f"{engine_url}/requests/{urllib.parse.quote(gate_id, safe='')}",
                                     headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                                              "User-Agent": storage._agent()})
    try:
        with storage._OPENER.open(request, timeout=60) as answer:
            body = json.loads(answer.read())
    except urllib.error.HTTPError as e:
        refused = ""
        try:
            refused = json.loads(e.read()).get("refused", "")
        except (ValueError, AttributeError):
            pass
        raise GateError(f"the engine would not show gate {gate_id}: {e.code} {refused}".rstrip(), Unavailable) from None
    except (urllib.error.URLError, ValueError) as e:
        raise GateError(f"the engine did not answer for gate {gate_id}: {e}", Unavailable) from None
    if not isinstance(body, dict) or body.get("kind") != "gate" or "plan_text" not in body:
        raise GateError(f"{gate_id} is not a gate a member of its group reads")
    return Gate(str(body.get("id", gate_id)), str(body.get("state", "")), str(body.get("group", "")),
                str(body.get("plan_sha256", "")), str(body.get("plan_text", "")),
                {k: str(v) for k, v in (body.get("decided_by") or {}).items()}, str(body.get("decided_at", "")))


def checked(gates: list[Gate], doc: str, group: str) -> list[Gate]:
    """Each gate's plan read and held to what it must be, or GateError."""
    for gate in gates:
        if gate.group != group:
            raise GateError(f"gate {gate.id} is for the group {gate.group or 'none'}, not {group}")
        if hashlib.sha256(gate.plan_text.encode("utf-8")).hexdigest() != gate.plan_sha256:
            raise GateError(f"gate {gate.id}'s plan is not the one its SHA-256 names")
        try:
            gate.plan = json.loads(gate.plan_text)
        except ValueError:
            raise GateError(f"gate {gate.id}'s plan is not a candidate's") from None
        if not isinstance(gate.plan, dict) or gate.plan.get("schema") != candidate.SCHEMA:
            raise GateError(f"gate {gate.id}'s plan is not a candidate's")
        if gate.plan.get("doc") != doc:
            raise GateError(f"gate {gate.id} is for {gate.plan.get('doc')}, not {doc}")
        if gate.state == "declined":
            raise GateError(f"gate {gate.id} was declined (by the subject {gate.decided_by.get('subject', '?')})")
    return gates


def approved(gates: list[Gate], variant: str, needed: int) -> tuple[dict[str, Any], list[Gate]]:
    """The one plan the gates given for `variant` approve, and the gates that count: one
    approved gate for each of `needed` distinct reviewers. GateError otherwise."""
    mine = [g for g in gates if g.plan.get("variant") == variant]
    if not mine:
        raise GateError(f"no gate given is for the variant {variant}")
    plans = {g.plan_sha256 for g in mine}
    if len(plans) != 1:
        raise GateError(f"the gates given for {variant} are of {len(plans)} candidates: give one candidate's gates")
    counted: dict[str, Gate] = {}
    for gate in mine:
        subject = gate.decided_by.get("subject", "")
        if gate.state == "approved" and subject and subject not in counted:
            counted[subject] = gate
    if len(counted) < needed:
        waiting = sum(g.state == "awaiting" for g in mine)
        raise GateError(f"{variant}: {len(counted)} distinct reviewer(s) approved, and its human steps need "
                        f"{needed}" + (f" ({waiting} gate(s) still awaiting)" if waiting else ""))
    return mine[0].plan, list(counted.values())[:needed]


def claims(steps: list[dict], plan: dict[str, Any], decided: list[Gate]) -> list[tuple[str, dict]]:
    """The review claims' rows, one claim per review step: an automatic step's checkers as the
    candidate's plan says each ended (the reviewers saw it), a human step's decisions as the
    engine returned them, each with its SHA-256."""
    results = {c["checker"]: c for c in plan.get("checks", [])}
    out: list[tuple[str, dict]] = []
    for step in steps:
        rows: dict[str, list] = {"automatic": [], "human": []}
        for checker in step.get("automatic", []):
            found = results.get(checker, {})
            rows["automatic"].append([checker, found.get("version", ""), found.get("status", "not run")])
        if "human" in step:
            for gate in decided:
                d = gate.decision()
                rows["human"].append([d["gate"], d["plan_sha256"], d["decision"], d["subject"], d["email"],
                                      d["group"], d["decided_at"], decision_sha256(d)])
        out.append((step["step"], rows))
    return out
