from datetime import date, timedelta
from pathlib import Path
import pytest
import yaml
from scripts import source_timing as t


def test_single_pacific_day_and_lead():
    wf = yaml.load(Path('.github/workflows/daily-card.yml').read_text(),Loader=yaml.BaseLoader)
    assert wf['on']['schedule'] == [dict(cron=c) for c in t.CRONS]
    for n in range(730):
        day = date(2026,1,1)+timedelta(days=n)
        at = t.planned(day.isoformat(),"schedule",t.CRON).astimezone(t.PT)
        assert t.planned(day.isoformat(),"schedule",t.CRONS[1]).astimezone(t.PT) == at
        assert at.date()==day and at.hour in (0,1) and at.minute==11
    assert t.planned("2026-12-23","workflow_dispatch",t.CRON) is None
    with pytest.raises(ValueError):
        t.planned("2026-12-23","schedule","17 12 * * *")


def test_market_timing_boundary_fails_closed():
    q=dict(captured_at='2026-12-23T10:00Z',start='2026-12-23T10:00Z',kind='REPORTED_OPEN',
           time_vs_start='AT_OR_AFTER_START',disposition='TIMING_HOLD',reason_code='CAPTURE_AT_OR_AFTER_START')
    other=dict(q,start='2026-12-23T10:00:01Z',time_vs_start='BEFORE_START',disposition='SCHEDULE_HOLD',
               reason_code='REVERSED_ORIENTATION')
    result=t.split([q,other])
    assert result['at_or_after_start']==result['before_start']==1
    assert result['maximum_lead_seconds']==1
    with pytest.raises(ValueError):
        t.split([dict(q,native_disposition='COMPARED')])
    assert t.split([])['records']==0


def test_alert_reference_and_single_recovery_window():
    from scripts import forecast_control_audit as controls, pregame_watchdog
    observer = yaml.load(Path(".github/workflows/forecast-control-observer.yml").read_text(),Loader=yaml.BaseLoader)
    assert dict(cron="31 8 * * *") in observer["on"]["schedule"]
    for day in ("2026-12-23","2027-07-10"):
        start = controls.slot(date.fromisoformat(day))
        assert start == t.planned(day,"schedule",t.CRON)
        for n,allowed in [(5,False),(6,True),(12,True),(13,False)]:
            assert pregame_watchdog.evaluate(start+timedelta(minutes=n),[])["fallback_possible"] is allowed
        assert pregame_watchdog.evaluate(start+timedelta(minutes=20),[])["status"]=="START_MISSING"
