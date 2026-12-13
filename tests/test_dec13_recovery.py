from datetime import date, datetime, timezone
from io import BytesIO
import time
import pandas as pd
import pytest
from scripts.stage_diagnostics import StageFailure
from scripts.prepare_cfb_current import pending_window
from scripts import cfb_slate_sources as cfb


def test_future_bowls_do_not_select_this_slates_arm():
    now = datetime(2026,12,13,9,tzinfo=timezone.utc)
    current = pd.DataFrame(dict(kick=pd.to_datetime(["2026-12-14T07:59Z","2026-12-14T08:00Z","2026-12-15T22:30Z"]),
                                completed=[False]*3,week=[15,1,1]))
    assert pending_window(current,now).week.min() == 1
    assert pending_window(current,now,now.date()).week.tolist() == [15]
    assert pending_window(current.iloc[1:],now,now.date()).empty
    with pytest.raises(ValueError):
        pending_window(current,now,date(2026,12,15))


def test_command_failure_evidence():
    e = StageFailure("prepare_cfb_current",-9,time.monotonic(),BytesIO(b"token=X\nhttps://example.org\nFailure"))
    assert e.diagnostic["signal"] == 9
    assert e.diagnostic["stderr_tail"] == "Failure"
    assert e.diagnostic["cause"] == "UNDETERMINED"


def test_cross_subdivision_membership_and_refusal():
    assert cfb.members({"id":81,"children":[{"standings":{"entries":[{"team":{"id":"4"}}]}}]},81) == {"4"}
    with pytest.raises(ValueError):
        cfb.members({"id":80},81)
