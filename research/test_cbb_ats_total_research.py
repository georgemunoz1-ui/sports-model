from datetime import datetime, timedelta, timezone
import cbb_ats_total_research as m

def make(i):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=i)
    s = lambda h: (t + timedelta(hours=h)).isoformat()
    f = {"event_id": str(i), "model_id": "v1", "league": "CBB",
         "settlement": m.SETTLEMENT, "identity_verified": True, "tip_verified": True,
         "feature_at": s(-2), "frozen_at": s(-1), "start_at": s(0),
         "margin": 3, "margin_sd": 10, "total": 140, "total_sd": 12}
    r = {"event_id": str(i), "status": "FINAL", "settlement": m.SETTLEMENT,
         "observed_at": s(3), "home_score": 75 + i % 10, "away_score": 65 + i % 7}
    q = {"event_id": str(i), "settlement": m.SETTLEMENT, "book": "Test",
         "quoted_at": s(-0.75), "captured_at": s(-0.5), "axis": "total",
         "line": 140, "first_price": -110, "second_price": -110}
    return {"forecast": f, "forecast_sha256": m.digest(f), "result": r,
            "result_sha256": m.digest(r), "quotes": [{"quote": q, "quote_sha256": m.digest(q)}]}
rows = [make(i) for i in range(32)]
out = m.walk(rows)
assert out["action_authority"] is False and out["pit"] == "SELF_ATTESTED"
assert out["evaluations"][0]["train_n"] == 0
last = out["evaluations"][-1]
assert last["train_n"] == 31 and last["candidate"] is not None
assert "31" not in last["train_ids"]
assert last["baseline"]["action_authority"] is False
assert out["evaluations"][0]["outcome"] is None
assert out["evaluations"][0]["baseline_brier"] is None
f = rows[0]["forecast"]
q = dict(rows[0]["quotes"][0]["quote"])
q.update(axis="margin", line=0)
c = m.compare(f, m.digest(f), q, m.digest(q))
assert c["p_push"] == 0 and abs(c["p_first"] + c["p_second"] - 1) < 1e-12
b = out["evaluations"][0]["baseline"]
assert b["max_ev"] < 0 and b["research_lean"] in ("OVER", "UNDER")
held = dict(f, identity_verified=False)
assert m.view(held, m.digest(held), "0", "NO_PICK", [])["forecast_status"] == "RECONCILIATION_HOLD"
assert m.compare(held, m.digest(held), q, m.digest(q))["quote_status"] == "HELD"
q["line"] = -10
c = m.compare(f, m.digest(f), q, m.digest(q))
assert c["p_push"] > 0
r = make(0)
r["quotes"] = [{"quote": q, "quote_sha256": m.digest(q)}]
assert m.walk([r])["evaluations"][0]["outcome"] is None
q["line"] = -10.5
assert m.compare(f, m.digest(f), q, m.digest(q))["p_push"] == 0
def rejected(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("invalid input accepted")
bad = make(0)
bad["forecast"]["total"] += 1
rejected(lambda: m.validate(bad))
rejected(lambda: m.walk([make(0), make(0)]))
lateq = dict(q, captured_at=f["start_at"])
rejected(lambda: m.compare(f, m.digest(f), lateq, m.digest(lateq)))
late = [make(i) for i in range(32)]
late[30]["result"]["observed_at"] = late[31]["forecast"]["frozen_at"]
late[30]["result_sha256"] = m.digest(late[30]["result"])
later = m.walk(late)["evaluations"][-1]
assert later["train_n"] == 30 and "30" not in later["train_ids"]
invalid = make(0)
invalid["result"]["status"] = "IN_PROGRESS"
invalid["result_sha256"] = m.digest(invalid["result"])
rejected(lambda: m.validate(invalid))
print("EXTENDED_SYNTHETIC_PASS")
