"""Checks on the reviewed, reconstructed archive, not evidence of live model quality."""
import csv
from hashlib import sha256
import io
import math
from pathlib import Path

import pytest
from pipelines.cards.nba_close_point_reference import CACHE, CACHE_SHA, market_point, nba_close_point_rows


def test_home_handicap_or_total_reference():
    assert market_point("spread", -3.5) == 3.5
    assert market_point("spread", 2.) == -2.
    assert market_point("total", 211.5) == 211.5
    with pytest.raises(ValueError, match="UNSUPPORTED_POINT_CONTRACT"):
        market_point("moneyline",0)
    with pytest.raises(ValueError):market_point("spread",float("nan"))


def test_derived_archive_readback_and_binary_firewall():
    rows=nba_close_point_rows()
    assert len(rows)==1926
    assert len({(r["provider_event_id"],r["market"]) for r in rows})==1926
    assert len({r["espn_event"] for r in csv.DictReader(io.StringIO(CACHE.read_text())) if r["crosswalk"]=="MATCHED"})==865
    for r in rows:
        assert r["p_model"] is r["cutoff_ts"] is r["close_quote_clock"] is r["clv_prob_points"] is None
        if r["close_point_error_status"] != "ADMITTED_DIAGNOSTIC_ONLY":
            assert r["model_absolute_error"] is None and r["market_absolute_error"] is None
        if r["close_source"]=="published_book_close":
            assert r["close_price_1_decimal"]>1 and r["close_price_2_decimal"]>1
            odd1,odd2=r["close_price_1_decimal"],r["close_price_2_decimal"]
            assert math.isclose(r["p_novig_close"],(1/odd1)/(1/odd1+1/odd2))
        else:assert r["p_novig_close"] is None
    for m,obs,exp in [("spread",12.01360125688096,11.147607934655776),("total",15.200002710002668,14.575845974329054)]:
        a=[r for r in rows if r["market"]==m and r["close_point_error_status"]=="ADMITTED_DIAGNOSTIC_ONLY"]
        assert len(a)==857
        assert len({r["event_id"] for r in a})==857
        assert all(r["model"]=="nba.fixed_parent.8b20d506d255dd14.research" and r["forecast_sha256"] for r in a)
        assert math.isclose(sum(r["model_absolute_error"] for r in a)/len(a),obs)
        assert math.isclose(sum(r["market_absolute_error"] for r in a)/len(a),exp)


def test_corrupt_input_refused(tmp_path):
    f=tmp_path/"renamed-source.csv"
    b=CACHE.read_bytes()
    assert sha256(b).hexdigest()==CACHE_SHA
    f.write_bytes(b+b"\n")
    with pytest.raises(ValueError,match="UNREVIEWED_INPUT_DIGEST"):
        nba_close_point_rows(cache=f)
