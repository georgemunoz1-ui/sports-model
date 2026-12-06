from scripts.daily_card_workflow import provider_card_census

DAY = "2026-12-05"


def check(provider_ids, native_ids, scheduled=None):
    captured = {i: {"event": {"id": i, "date": "2026-12-06T02:00Z"},
                    "source_sha256": "a"*64, "retrieved_at_utc": "2026-12-05T20:30Z"}
                for i in provider_ids}
    captured["tomorrow"] = {"event": {"id": "9", "date": "2026-12-06T08:00Z"}}
    card = {"league": "mls", "card_date": DAY, "forecasts": [
        {"event_id": "MLS:"+i, "forecast_status": "HELD"} for i in native_ids],
        "scheduled_game_count": len(native_ids) if scheduled is None else scheduled}
    return provider_card_census("mls", DAY, captured, card)


def test_dec5_provider_only_and_equal_count_substitution():
    for ids in ([], ["123"]):
        r = check(["401937601"], ids)
        assert not r["identity_match"]
        assert [e["event_id"] for e in r["missing_from_native"]] == ["MLS:401937601"]
        assert r["native_only_ids"] == ["MLS:"+i for i in ids]


def test_held_is_present_and_next_pacific_day_is_excluded():
    assert check(["1"], ["1"])["identity_match"]


def test_duplicate_and_inconsistent_declared_count_refused():
    assert check(["1"], ["1","1"])["duplicate_native_ids"] == ["MLS:1"]
    assert not check(["1"], ["1"], scheduled=2)["identity_match"]
