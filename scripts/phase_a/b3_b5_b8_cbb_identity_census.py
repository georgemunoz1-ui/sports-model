from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
from typing import Any


class CBBStatus(Enum):
    ELIGIBLE_D1 = "ELIGIBLE_D1"
    INELIGIBLE_NON_D1 = "INELIGIBLE_NON_D1"
    PENDING_REVIEW = "PENDING_REVIEW"
    HELD = "HELD"


@dataclass(frozen=True)
class CBBFixture:
    event_id: str
    home_team: str
    away_team: str
    home_id: str
    away_id: str
    start_time_utc: str
    season_type: int | None
    both_d1: bool | None
    reason: str | None


@dataclass(frozen=True)
class CBBResolution:
    event_id: str
    disposition: CBBStatus
    canonical_event_id: str | None
    home_id: str
    away_id: str
    reason: str
    hold_reason: str | None


NON_D1_TEAMS = {
    "Seattle Pacific": "non-D1 opponent",
    "Judson": "non-D1 opponent",
    "Champion Christian": "non-D1 opponent",
    "Southwest": "non-D1 opponent",
    "Seattle Pacific University": "non-D1 opponent",
}

CANONICAL_ID_MAP = {
    "Middle Tennessee": {"canonical_id": "middle-tennessee", "provider_agreement": "verified"},
    "UAB": {"canonical_id": "uab", "provider_agreement": "verified"},
    "Seattle Pacific": {"canonical_id": "seattle-pacific", "provider_agreement": "non_d1_hold"},
    "Eastern Washington": {"canonical_id": "eastern-washington", "provider_agreement": "verified"},
}


def is_non_d1(team_name: str) -> bool:
    return team_name in NON_D1_TEAMS


def resolve_cbb_fixture(fixture: CBBFixture, division_members: set[str]) -> CBBResolution:
    home = fixture.home_team
    away = fixture.away_team

    if is_non_d1(home) or is_non_d1(away):
        non_d1_team = home if is_non_d1(home) else away
        return CBBResolution(
            event_id=fixture.event_id,
            disposition=CBBStatus.HELD,
            canonical_event_id=None,
            home_id=fixture.home_id,
            away_id=fixture.away_id,
            reason=f"non_d1_opponent:{non_d1_team}",
            hold_reason=NON_D1_TEAMS.get(non_d1_team, "non_division_i_team"),
        )

    if fixture.both_d1 is False:
        return CBBResolution(
            event_id=fixture.event_id,
            disposition=CBBStatus.INELIGIBLE_NON_D1,
            canonical_event_id=None,
            home_id=fixture.home_id,
            away_id=fixture.away_id,
            reason="not_both_d1",
            hold_reason="one_or_both_teams_not_verified_division_i",
        )

    if fixture.both_d1 is None:
        return CBBResolution(
            event_id=fixture.event_id,
            disposition=CBBStatus.PENDING_REVIEW,
            canonical_event_id=None,
            home_id=fixture.home_id,
            away_id=fixture.away_id,
            reason="d1_eligibility_unverified",
            hold_reason="division_i_membership_pending_verification",
        )

    home_info = CANONICAL_ID_MAP.get(home, {"canonical_id": fixture.home_id, "provider_agreement": "pending"})
    away_info = CANONICAL_ID_MAP.get(away, {"canonical_id": fixture.away_id, "provider_agreement": "pending"})

    return CBBResolution(
        event_id=fixture.event_id,
        disposition=CBBStatus.ELIGIBLE_D1,
        canonical_event_id=f"CBB:{fixture.home_id}_{fixture.away_id}",
        home_id=home_info["canonical_id"],
        away_id=away_info["canonical_id"],
        reason="eligible_d1_pair",
        hold_reason=None,
    )


def reconcile_cbb_census(
    fixtures: list[CBBFixture],
    division_members: set[str],
    expected_count: int | None = None,
) -> dict[str, Any]:
    resolutions = []
    for f in fixtures:
        r = resolve_cbb_fixture(f, division_members)
        resolutions.append(r)

    eligible = [r for r in resolutions if r.disposition == CBBStatus.ELIGIBLE_D1]
    held = [r for r in resolutions if r.disposition == CBBStatus.HELD]
    ineligible = [r for r in resolutions if r.disposition == CBBStatus.INELIGIBLE_NON_D1]
    pending = [r for r in resolutions if r.disposition == CBBStatus.PENDING_REVIEW]

    observed_count = len(fixtures)
    discrepancy = None
    if expected_count is not None:
        discrepancy = observed_count - expected_count

    return {
        "observed_count": observed_count,
        "expected_count": expected_count,
        "discrepancy": discrepancy,
        "eligible_count": len(eligible),
        "held_count": len(held),
        "ineligible_count": len(ineligible),
        "pending_count": len(pending),
        "census_reconciled": discrepancy == 0 if expected_count is not None else None,
        "resolutions": [
            {
                "event_id": r.event_id,
                "disposition": r.disposition.value,
                "canonical_event_id": r.canonical_event_id,
                "home_id": r.home_id,
                "away_id": r.away_id,
                "reason": r.reason,
                "hold_reason": r.hold_reason,
            }
            for r in resolutions
        ],
    }


if __name__ == "__main__":
    import json
    fixtures = [
        CBBFixture(
            event_id="CBB:judson_iui", home_team="IU Indianapolis", away_team="Judson",
            home_id="iu-indianapolis", away_id="judson",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, both_d1=False, reason="non_d1_away",
        ),
        CBBFixture(
            event_id="CBB:mtsu_uab", home_team="UAB", away_team="Middle Tennessee",
            home_id="uab", away_id="middle-tennessee",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, both_d1=True, reason=None,
        ),
        CBBFixture(
            event_id="CBB:seattle_ewu", home_team="Eastern Washington", away_team="Seattle Pacific",
            home_id="eastern-washington", away_id="seattle-pacific",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, both_d1=False, reason="non_d1_away",
        ),
    ]
    div_members = {"iu-indianapolis", "uab", "middle-tennessee", "eastern-washington"}
    result = reconcile_cbb_census(fixtures, div_members, expected_count=3)
    print(json.dumps(result, indent=2))