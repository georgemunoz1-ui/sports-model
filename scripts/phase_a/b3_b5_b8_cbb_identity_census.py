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
    season: int | None
    both_d1: bool | None
    reason: str | None


@dataclass(frozen=True)
class CBBResolution:
    event_id: str
    disposition: CBBStatus
    canonical_event_id: str | None
    home_id: str
    away_id: str
    season: int | None
    reason: str
    hold_reason: str | None
    provider_cross_reference: dict[str, str] | None


def canonical_event_id(season: int | None, home_id: str, away_id: str, start_time_utc: str) -> str:
    season_part = str(season) if season is not None else "unknown"
    time_part = start_time_utc.replace(":", "").replace("-", "").replace("T", "").replace("Z", "")[:8]
    digest = hashlib.sha256(f"{season_part}:{home_id}:{away_id}:{start_time_utc}".encode()).hexdigest()[:8]
    return f"CBB:{season_part}:{home_id}:{away_id}:{time_part}:{digest}"


def resolve_cbb_fixture(
    fixture: CBBFixture,
    division_members: dict[str, dict[str, Any]],
    provider_cross_reference: dict[str, dict[str, str]] | None = None,
) -> CBBResolution:
    home = fixture.home_team
    away = fixture.away_team
    provider = provider_cross_reference or {}

    home_info = provider.get(home, {})
    away_info = provider.get(away, {})

    home_member = division_members.get(fixture.home_id)
    away_member = division_members.get(fixture.away_id)

    home_d1 = home_member is not None and home_member.get("division") == "D1"
    away_d1 = away_member is not None and away_member.get("division") == "D1"

    if not home_d1 or not away_d1:
        non_d1_team = home if not home_d1 else away
        non_d1_id = fixture.home_id if not home_d1 else fixture.away_id
        return CBBResolution(
            event_id=fixture.event_id,
            disposition=CBBStatus.HELD,
            canonical_event_id=canonical_event_id(fixture.season, fixture.home_id, fixture.away_id, fixture.start_time_utc),
            home_id=fixture.home_id,
            away_id=fixture.away_id,
            season=fixture.season,
            reason=f"non_d1_opponent:{non_d1_team}",
            hold_reason=f"{non_d1_team} is not a Division I member (team_id={non_d1_id})",
            provider_cross_reference={
                "home": home_info.get("provider_id", ""),
                "away": away_info.get("provider_id", ""),
            } if provider else None,
        )

    if not (home_d1 and away_d1):
        return CBBResolution(
            event_id=fixture.event_id,
            disposition=CBBStatus.INELIGIBLE_NON_D1,
            canonical_event_id=None,
            home_id=fixture.home_id,
            away_id=fixture.away_id,
            season=fixture.season,
            reason="not_both_d1",
            hold_reason="one_or_both_teams_not_verified_division_i_in_season",
            provider_cross_reference=None,
        )

    return CBBResolution(
        event_id=fixture.event_id,
        disposition=CBBStatus.ELIGIBLE_D1,
        canonical_event_id=canonical_event_id(fixture.season, fixture.home_id, fixture.away_id, fixture.start_time_utc),
        home_id=fixture.home_id,
        away_id=fixture.away_id,
        season=fixture.season,
        reason="eligible_d1_pair",
        hold_reason=None,
        provider_cross_reference={
            "home": home_info.get("provider_id", ""),
            "away": away_info.get("provider_id", ""),
        } if provider else None,
    )


def reconcile_cbb_census(
    fixtures: list[CBBFixture],
    division_members: dict[str, dict[str, Any]],
    provider_cross_reference: dict[str, dict[str, str]] | None = None,
    expected_events: set[str] | None = None,
) -> dict[str, Any]:
    resolutions = []
    seen_event_ids = set()
    duplicates = []

    for f in fixtures:
        r = resolve_cbb_fixture(f, division_members, provider_cross_reference)
        if r.canonical_event_id in seen_event_ids:
            duplicates.append({
                "event_id": r.event_id,
                "canonical_event_id": r.canonical_event_id,
                "reason": "duplicate_canonical_event_id",
            })
        seen_event_ids.add(r.canonical_event_id)
        resolutions.append(r)

    eligible = [r for r in resolutions if r.disposition == CBBStatus.ELIGIBLE_D1]
    held = [r for r in resolutions if r.disposition == CBBStatus.HELD]
    ineligible = [r for r in resolutions if r.disposition == CBBStatus.INELIGIBLE_NON_D1]
    pending = [r for r in resolutions if r.disposition == CBBStatus.PENDING_REVIEW]

    observed_ids = {r.canonical_event_id for r in resolutions if r.canonical_event_id}
    missing = []
    extra = []

    if expected_events is not None:
        missing = sorted(expected_events - observed_ids)
        extra = sorted(observed_ids - expected_events)

    observed_count = len(fixtures)
    discrepancy = None
    if expected_events is not None:
        discrepancy = observed_count - len(expected_events)

    census_reconciled = (
        len(duplicates) == 0
        and len(missing) == 0
        and len(extra) == 0
        and (discrepancy == 0 if expected_events is not None else True)
    )

    return {
        "observed_count": observed_count,
        "expected_count": len(expected_events) if expected_events is not None else None,
        "discrepancy": discrepancy,
        "eligible_count": len(eligible),
        "held_count": len(held),
        "ineligible_count": len(ineligible),
        "pending_count": len(pending),
        "duplicate_count": len(duplicates),
        "missing_count": len(missing),
        "extra_count": len(extra),
        "census_reconciled": census_reconciled,
        "duplicates": duplicates,
        "missing_events": missing,
        "extra_events": extra,
        "resolutions": [
            {
                "event_id": r.event_id,
                "disposition": r.disposition.value,
                "canonical_event_id": r.canonical_event_id,
                "home_id": r.home_id,
                "away_id": r.away_id,
                "season": r.season,
                "reason": r.reason,
                "hold_reason": r.hold_reason,
                "provider_cross_reference": r.provider_cross_reference,
            }
            for r in resolutions
        ],
    }


if __name__ == "__main__":
    import json

    div_members = {
        "iu-indianapolis": {"division": "D1", "season": 2026},
        "uab": {"division": "D1", "season": 2026},
        "middle-tennessee": {"division": "D1", "season": 2026},
        "eastern-washington": {"division": "D1", "season": 2026},
    }

    provider_xref = {
        "Middle Tennessee": {"provider_id": "espn_mtsu_2026"},
        "UAB": {"provider_id": "espn_uab_2026"},
        "Seattle Pacific": {"provider_id": "espn_seattle_pacific_non_d1"},
        "Eastern Washington": {"provider_id": "espn_ewu_2026"},
    }

    fixtures = [
        CBBFixture(
            event_id="CBB:judson_iui", home_team="IU Indianapolis", away_team="Judson",
            home_id="iu-indianapolis", away_id="judson",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, season=2026,
            both_d1=False, reason=None,
        ),
        CBBFixture(
            event_id="CBB:mtsu_uab", home_team="UAB", away_team="Middle Tennessee",
            home_id="uab", away_id="middle-tennessee",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, season=2026,
            both_d1=True, reason=None,
        ),
        CBBFixture(
            event_id="CBB:seattle_ewu", home_team="Eastern Washington", away_team="Seattle Pacific",
            home_id="eastern-washington", away_id="seattle-pacific",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, season=2026,
            both_d1=False, reason=None,
        ),
    ]

    expected = {
        canonical_event_id(2026, "iu-indianapolis", "judson", "2026-12-17T00:00:00Z"),
        canonical_event_id(2026, "uab", "middle-tennessee", "2026-12-17T00:00:00Z"),
        canonical_event_id(2026, "eastern-washington", "seattle-pacific", "2026-12-17T00:00:00Z"),
    }

    result = reconcile_cbb_census(fixtures, div_members, provider_xref, expected)
    print(json.dumps({
        "observed_count": result["observed_count"],
        "eligible_count": result["eligible_count"],
        "held_count": result["held_count"],
        "duplicate_count": result["duplicate_count"],
        "missing_count": result["missing_count"],
        "extra_count": result["extra_count"],
        "census_reconciled": result["census_reconciled"],
    }, indent=2))

    dup_fixtures = [
        CBBFixture(
            event_id="CBB:dup_1", home_team="UAB", away_team="Middle Tennessee",
            home_id="uab", away_id="middle-tennessee",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, season=2026,
            both_d1=True, reason=None,
        ),
        CBBFixture(
            event_id="CBB:dup_2", home_team="UAB", away_team="Middle Tennessee",
            home_id="uab", away_id="middle-tennessee",
            start_time_utc="2026-12-17T00:00:00Z", season_type=2, season=2026,
            both_d1=True, reason=None,
        ),
    ]
    dup_result = reconcile_cbb_census(dup_fixtures, div_members, provider_xref, expected)
    print(json.dumps({
        "duplicate_count": dup_result["duplicate_count"],
        "census_reconciled": dup_result["census_reconciled"],
        "duplicates": dup_result["duplicates"],
    }, indent=2))