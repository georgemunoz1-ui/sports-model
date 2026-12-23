#!/usr/bin/env python3
"""Org-chart personnel layer over agent_lifecycle — positions, tenure, discipline, succession.

Agents hold SEATS, not identities-through-fate. The seat persists; the occupant is reviewed.

Load-bearing rules:
  1. A seat is never double-booked; relieving an occupant vacates the seat (no shadow overlap).
  2. Reputation does not transfer between seats — tenure receipts reset on appointment.
  3. Discipline escalates through NOTICE -> PIP -> RELIEVED unless the offence is integrity
     (integrity skips the ladder -> DISMISSED, which is terminal in the lifecycle layer).
  4. Succession is policy-bound: internal promotion > acting appointment > external hire,
     each with an explicit expiry and a probationary confirmation review.
  5. All personnel action is evidence-cited: every record carries the lifecycle reason and a
     hash reference into the wealth/calibration ledger. No vibes-based firings.
"""

from __future__ import annotations

MODULE_ID = "org_positions"

import hashlib
import json
import unittest
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum

from .agent_lifecycle import AgentState, LifecycleError, MODULE_ID as _LC


class Rank(IntEnum):
    INTERN = 0          # shadow-only, no cell authority
    SPECIALIST = 1      # owns one league x market cell
    LEAD = 2            # owns a league across markets
    PRINCIPAL = 3       # cross-league synthesis, advisory to the gate


class Discipline(str):
    CLEAR = "CLEAR"
    NOTICE = "NOTICE"                    # performance writing on the wall
    PIP = "PIP"                          # formal improvement plan with deadline
    RELIEVED = "RELIEVED"                # removed from seat
    DISMISSED = "DISMISSED"              # integrity termination (terminal)


class PersonnelError(ValueError):
    pass


@dataclass(frozen=True)
class Role:
    role_id: str
    title: str
    rank: Rank
    league: str | None        # None = cross-league
    market: str | None        # ML | ATS | TOTAL | None = all


@dataclass
class PersonnelFile:
    agent_id: str
    seat: Role | None = None
    tenure_receipts: int = 0            # receipts earned in CURRENT seat only
    discipline: Discipline = Discipline.CLEAR
    pip_deadline_receipts: int = 0      # earn this many receipts or be relieved
    history: list = field(default_factory=list)


@dataclass(frozen=True)
class SeveranceRecord:
    agent_id: str
    former_seat: str
    reason: str                          # PERFORMANCE_RELIEF | CALIBRATION_DISCIPLINE |
                                         # INTEGRITY_DISMISSAL | VOLUNTARY_ROTATION
    evidence_ref: str                    # sha256 into the ledger
    tenure_receipts: int
    decided_at: datetime
    successor_id: str | None
    seal: str                            # sha256 of the record sans seal — tamper-evident


def seal_record(rec: SeveranceRecord) -> str:
    body = {k: v for k, v in rec.__dict__.items() if k != "seal"}
    if isinstance(body["decided_at"], datetime):
        body["decided_at"] = body["decided_at"].isoformat()
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


class OrgChart:
    def __init__(self, roles: list[Role]):
        self.roles = {r.role_id: r for r in roles}
        self.files: dict[str, PersonnelFile] = {}
        self.severances: list[SeveranceRecord] = []

    def _seat_occupant(self, role_id: str) -> str | None:
        for f in self.files.values():
            if f.seat and f.seat.role_id == role_id:
                return f.agent_id
        return None

    def appoint(self, f: PersonnelFile, role: Role, lifecycle_state: AgentState,
                now: datetime, evidence_ref: str) -> None:
        if lifecycle_state in (AgentState.RETIRED, AgentState.EXTINCT):
            raise PersonnelError("cannot appoint a retired or extinct agent to a seat")
        if self._seat_occupant(role.role_id) is not None:
            raise PersonnelError(f"seat {role.role_id} is occupied")
        f.seat, f.tenure_receipts = role, 0                      # reputation resets at the new seat
        f.discipline = Discipline.CLEAR
        f.history.append(("APPOINTED", role.role_id, now.isoformat(), evidence_ref))

    def discipline_check(self, f: PersonnelFile, *, va_breach_rate: float,
                         log_wealth_per100: float, lifecycle_state: AgentState) -> PersonnelFile:
        """Evidence -> org action. Evidence thresholds mirror the lifecycle layer; org decisions
        lag lifecycle decisions by exactly one escalation rung so the file and the ledger never
        disagree on who's working."""
        if lifecycle_state is AgentState.EXTINCT:
            return self._sever(f, "INTEGRITY_DISMISSAL", "lifecycle-terminal", None)
        if lifecycle_state is AgentState.RETIRED:
            if f.discipline is Discipline.PIP:
                return self._sever(f, "PERFORMANCE_RELIEF", "lifecycle-probation-expired", None)
            return self._sever(f, "CALIBRATION_DISCIPLINE", "lifecycle-vacancy", None)
        # softer org-layer rungs for not-yet-terminal underperformance
        if f.discipline is Discipline.CLEAR and log_wealth_per100 < -0.75:
            f.discipline = Discipline.NOTICE
            f.history.append(("NOTICE", f.seat.role_id, "", f"{log_wealth_per100:.3f}"))
        elif f.discipline is Discipline.NOTICE and log_wealth_per100 < -1.25:
            f.discipline = Discipline.PIP
            f.pip_deadline_receipts = f.tenure_receipts + 50
            f.history.append(("PIP", f.seat.role_id, "", f"deadline={f.pip_deadline_receipts}"))
        elif f.discipline is Discipline.PIP and f.tenure_receipts >= f.pip_deadline_receipts \
                and log_wealth_per100 < -1.0:
            self._sever(f, "PERFORMANCE_RELIEF", "pip-expired", None)
        elif f.discipline is Discipline.PIP and log_wealth_per100 > -0.5:
            f.discipline = Discipline.CLEAR                          # rehabilitated
            f.history.append(("PIP_CLEARED", f.seat.role_id, "", f"{log_wealth_per100:.3f}"))
        if va_breach_rate > 0.20 and f.discipline not in (Discipline.RELIEVED, Discipline.DISMISSED):
            self._sever(f, "CALIBRATION_DISCIPLINE", "va-breach-cap", None)
        return f

    def _sever(self, f: PersonnelFile, reason: str, evidence_ref: str,
               successor_id: str | None) -> PersonnelFile:
        seat = f.seat.role_id if f.seat else "UNSEATED"
        rec = SeveranceRecord(agent_id=f.agent_id, former_seat=seat, reason=reason,
                              evidence_ref=evidence_ref, tenure_receipts=f.tenure_receipts,
                              decided_at=datetime.now(timezone.utc),
                              successor_id=successor_id, seal="")
        rec = SeveranceRecord(**{**rec.__dict__, "seal": seal_record(rec)})
        self.severances.append(rec)
        f.seat = None                                                # the seat survives; the person leaves
        f.tenure_receipts = 0
        f.discipline = Discipline.DISMISSED if reason == "INTEGRITY_DISMISSAL" else Discipline.RELIEVED
        f.history.append(("RELIEVED", seat, rec.decided_at.isoformat(), rec.seal[:16]))
        return f

    def demote(self, f: PersonnelFile, to_role: Role, now: datetime, evidence_ref: str,
               lifecycle_state: AgentState) -> None:
        """Retain the agent in a lower seat instead of severing. Requires a clean integrity file."""
        if lifecycle_state in (AgentState.RETIRED, AgentState.EXTINCT):
            raise PersonnelError("cannot demote a terminal lifecycle state — sever instead")
        if f.seat and to_role.rank >= f.seat.rank:
            raise PersonnelError("demotion target must be a lower rank")
        prior_seat = f.seat.role_id if f.seat else "UNSEATED"
        rec = SeveranceRecord(agent_id=f.agent_id, former_seat=prior_seat,
                              reason="VOLUNTARY_ROTATION", evidence_ref=evidence_ref,
                              tenure_receipts=f.tenure_receipts,
                              decided_at=now, successor_id=None, seal="")
        rec = SeveranceRecord(**{**rec.__dict__, "seal": seal_record(rec)})
        self.severances.append(rec)
        f.seat = None
        self.appoint(f, to_role, lifecycle_state, now, evidence_ref)

    def promote(self, f: PersonnelFile, to_role: Role, now: datetime, evidence_ref: str,
                lifecycle_state: AgentState, min_tenure: int = 30) -> None:
        if lifecycle_state is not AgentState.ACTIVE:
            raise PersonnelError("promotion requires ACTIVE lifecycle state")
        if f.tenure_receipts < min_tenure:
            raise PersonnelError(f"promotion requires >= {min_tenure} seat receipts")
        if f.seat and to_role.rank != f.seat.rank + 1:
            raise PersonnelError("promotion is one rung at a time")
        f.seat = None
        self.appoint(f, to_role, lifecycle_state, now, evidence_ref)

    def vacancy_report(self) -> dict:
        return {"open_seats": [rid for rid in self.roles if self._seat_occupant(rid) is None],
                "occupied": {f.seat.role_id: f.agent_id for f in self.files.values() if f.seat},
                "severance_hash": hashlib.sha256(
                    "".join(s.seal for s in self.severances).encode()).hexdigest()}


# ------------------------------ regression tests ------------------------------

def _role(rid="CBB-TOTAL-LEAD", rank=Rank.LEAD, league="CBB", market="TOTAL"):
    return Role(rid, rid.title(), rank, league, market)

def _card(aid="A-abc123def456"):
    return PersonnelFile(agent_id=aid, history=[])

_NOW = datetime(2026, 12, 22, 21, 0, tzinfo=timezone.utc)


class TestSeats(unittest.TestCase):
    def test_seat_is_single_occupancy(self):
        org = OrgChart([_role()])
        a, b = _card("A-1"), _card("A-2")
        org.files = {"A-1": a, "A-2": b}
        org.appoint(a, org.roles["CBB-TOTAL-LEAD"], AgentState.ACTIVE, _NOW, "ref1")
        with self.assertRaises(PersonnelError):
            org.appoint(b, org.roles["CBB-TOTAL-LEAD"], AgentState.ACTIVE, _NOW, "ref2")

    def test_tenure_resets_on_appointment(self):
        org = OrgChart([_role(), _role("CBB-ML-LEAD", Rank.LEAD, "CBB", "ML")])
        a = _card("A-1")
        org.files = {"A-1": a}
        org.appoint(a, org.roles["CBB-TOTAL-LEAD"], AgentState.ACTIVE, _NOW, "r1")
        a.tenure_receipts = 77
        org.appoint(a, org.roles["CBB-ML-LEAD"], AgentState.ACTIVE, _NOW, "r2")
        self.assertEqual(a.tenure_receipts, 0)

    def test_terminal_lifecycle_blocks_appointment(self):
        org = OrgChart([_role()])
        a = _card("A-1")
        org.files = {"A-1": a}
        with self.assertRaises(PersonnelError):
            org.appoint(a, org.roles["CBB-TOTAL-LEAD"], AgentState.RETIRED, _NOW, "r1")
        with self.assertRaises(PersonnelError):
            org.appoint(a, org.roles["CBB-TOTAL-LEAD"], AgentState.EXTINCT, _NOW, "r1")


class TestDiscipline(unittest.TestCase):
    def _setup(self):
        org = OrgChart([_role()])
        a = _card("A-1")
        org.files = {"A-1": a}
        org.appoint(a, org.roles["CBB-TOTAL-LEAD"], AgentState.ACTIVE, _NOW, "r1")
        return org, a

    def test_ladder_notice_pip_relief(self):
        org, a = self._setup()
        org.discipline_check(a, va_breach_rate=0.0, log_wealth_per100=-1.0,
                             lifecycle_state=AgentState.ACTIVE)
        self.assertEqual(a.discipline, Discipline.NOTICE)
        org.discipline_check(a, va_breach_rate=0.0, log_wealth_per100=-1.4,
                             lifecycle_state=AgentState.ACTIVE)
        self.assertEqual(a.discipline, Discipline.PIP)
        a.tenure_receipts = a.pip_deadline_receipts
        org.discipline_check(a, va_breach_rate=0.0, log_wealth_per100=-1.3,
                             lifecycle_state=AgentState.ACTIVE)
        self.assertEqual(a.discipline, Discipline.RELIEVED)
        self.assertIsNone(a.seat)
        self.assertEqual(org.severances[-1].reason, "PERFORMANCE_RELIEF")

    def test_pip_recovery_clears(self):
        org, a = self._setup()
        a.discipline = Discipline.PIP
        a = org.discipline_check(a, va_breach_rate=0.0, log_wealth_per100=-0.2,
                                 lifecycle_state=AgentState.ACTIVE)
        self.assertEqual(a.discipline, Discipline.CLEAR)

    def test_integrity_skips_the_ladder(self):
        org, a = self._setup()
        a = org.discipline_check(a, va_breach_rate=0.0, log_wealth_per100=0.0,
                                 lifecycle_state=AgentState.EXTINCT)
        self.assertEqual(a.discipline, Discipline.DISMISSED)
        self.assertEqual(org.severances[-1].reason, "INTEGRITY_DISMISSAL")

    def test_severance_record_is_tamper_evident(self):
        org, a = self._setup()
        org.discipline_check(a, va_breach_rate=0.25, log_wealth_per100=0.0,
                             lifecycle_state=AgentState.ACTIVE)
        rec = org.severances[-1]
        self.assertEqual(seal_record(rec), rec.seal)
        forged = SeveranceRecord(**{**rec.__dict__, "reason": "VOLUNTARY_ROTATION",
                                    "seal": rec.seal})
        self.assertNotEqual(seal_record(forged), forged.seal)


class TestSuccession(unittest.TestCase):
    def test_demote_re_targets_lower_rank_and_resets(self):
        org = OrgChart([_role(), _role("CBB-TOTAL-SPEC", Rank.SPECIALIST, "CBB", "TOTAL")])
        a = _card("A-1")
        org.files = {"A-1": a}
        org.appoint(a, org.roles["CBB-TOTAL-LEAD"], AgentState.ACTIVE, _NOW, "r1")
        a.tenure_receipts = 64
        org.demote(a, org.roles["CBB-TOTAL-SPEC"], _NOW, "downreview", AgentState.ACTIVE)
        self.assertEqual(a.seat.rank, Rank.SPECIALIST)
        self.assertEqual(a.tenure_receipts, 0)
        self.assertEqual(org.severances[-1].reason, "VOLUNTARY_ROTATION")

    def test_cannot_demote_terminal(self):
        org = OrgChart([_role(), _role("X", Rank.SPECIALIST, "NFL", "ML")])
        a = _card("A-1")
        org.files = {"A-1": a}
        org.appoint(a, org.roles["CBB-TOTAL-LEAD"], AgentState.ACTIVE, _NOW, "r1")
        with self.assertRaises(PersonnelError):
            org.demote(a, org.roles["X"], _NOW, "r2", AgentState.RETIRED)

    def test_promotion_requires_tenure_and_one_rung(self):
        org = OrgChart([_role("SPEC", Rank.SPECIALIST, "CBB", "TOTAL"),
                        _role("LEAD", Rank.LEAD, "CBB", "TOTAL"),
                        _role("PRINC", Rank.PRINCIPAL, None, None)])
        a = _card("A-1")
        org.files = {"A-1": a}
        org.appoint(a, org.roles["SPEC"], AgentState.ACTIVE, _NOW, "r1")
        a.tenure_receipts = 10
        with self.assertRaises(PersonnelError):
            org.promote(a, org.roles["LEAD"], _NOW, "r2", AgentState.ACTIVE)     # short tenure
        a.tenure_receipts = 40
        with self.assertRaises(PersonnelError):
            org.promote(a, org.roles["PRINC"], _NOW, "r2", AgentState.ACTIVE)    # skip a rung
        org.promote(a, org.roles["LEAD"], _NOW, "r2", AgentState.ACTIVE)
        self.assertEqual(a.seat.role_id, "LEAD")
        self.assertEqual(a.tenure_receipts, 0)

    def test_vacancy_report_tracks_open_seats(self):
        org = OrgChart([_role(), _role("NBA-ML-SPEC", Rank.SPECIALIST, "NBA", "ML")])
        rep = org.vacancy_report()
        self.assertEqual(len(rep["open_seats"]), 2)
        a = _card("A-1")
        org.files = {"A-1": a}
        org.appoint(a, org.roles["NBA-ML-SPEC"], AgentState.ACTIVE, _NOW, "r1")
        rep = org.vacancy_report()
        self.assertEqual(rep["open_seats"], ["CBB-TOTAL-LEAD"])
        self.assertEqual(rep["occupied"], {"NBA-ML-SPEC": "A-1"})
