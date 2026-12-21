import unittest
from .refresh_guard import audit, compare


def state(event, before, after):
    return dict(event_id=event, before=before, after=after, verified=True,
                old_state="a"*64, new_state="b"*64, receipt_sha256="c"*64,
                available_at="2026-12-20T19:30Z", kind="personnel")


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.a = dict(id="n1", league="NFL", home="A", away="B", model="v1",
                      as_of="2026-12-20T19:00Z", start_PT="2026-12-20T13:00-08:00",
                      distribution_clock="2026-12-20T18:59Z", total=52, started=False,
                      total_line=51.5, OU_side="Over", OU_win=.75, OU_push=0,
                      OU_loss=.25, nfl_personnel_sha256="a"*64)
        self.b = dict(self.a, as_of="2026-12-20T20:00Z", total=43,
                      distribution_clock="2026-12-20T19:59Z", OU_side="Under",
                      OU_win=.6, OU_loss=.4, nfl_personnel_sha256="b"*64)

    def test_laundering(self):
        c = dict(self.b, as_of="2026-12-20T20:30Z", verified=True)
        rows = audit([[self.a], [self.b], [c]])
        for row in rows:
            self.assertEqual(row["status"], "UNEXPLAINED_CHANGE")
            self.assertEqual(row["retained_total"], 52)
            self.assertFalse(row["action_authority"])

    def test_verified(self):
        self.assertEqual(compare(self.a, self.b, state)["retained_total"], 43)

    def test_fixed_line(self):
        for old, new in ((.77684, .41946), (.74943, .39769), (.83663, .52197), (.89897, .63622)):
            a = dict(self.a, OU_win=old, OU_loss=round(1-old, 5))
            b = dict(self.b, OU_side="Over", OU_win=new, OU_loss=round(1-new, 5))
            row = compare(a, b)
            self.assertTrue(row["leverage_flag"])
            self.assertAlmostEqual(row["fixed_over_delta_pp"], (new-old)*100)
            self.assertEqual(row["retained_total"], 52)
        boundary = dict(self.b, OU_side="Over", OU_win=.48, OU_loss=.32, OU_push=.2)
        self.assertFalse(compare(self.a, boundary)["leverage_flag"])
        for row in (dict(self.b, total_line=53.5), dict(self.b, OU_win=None)):
            record = compare(self.a, row, state)
            self.assertIsNone(record["leverage_flag"])
            self.assertEqual(record["status"], "MISSING_FIXED_LINE_EVIDENCE")
            self.assertEqual(record["retained_total"], 52)

    def test_hash_binding(self):
        for digest in (None, "d"*64):
            row = compare(self.a, dict(self.b, nfl_personnel_sha256=digest), state)
            self.assertFalse(row["personnel_reconciled"])
            self.assertEqual(row["retained_total"], 52)
        self.assertEqual(compare(self.a, self.b, lambda *x: dict(state(*x), kind="weather"))
                         ["retained_total"], 52)

    def test_evidence(self):
        for bad in (dict(event_id="wrong"), dict(before="a"*64), dict(verified=1),
                    dict(available_at="2026-12-20T20:00Z"), dict(kind="odds"),
                    dict(new_state="a"*64), dict(receipt_sha256=None)):
            self.assertEqual(compare(self.a, self.b, lambda *x: dict(state(*x), **bad))
                             ["retained_total"], 52)

    def test_market_does_not_authorize(self):
        record = compare(self.a, dict(self.b, total=52, total_line=53.5))
        self.assertTrue(record["direction_flip"])
        self.assertEqual(record["status"], "UNCHANGED_SUMMARY")

    def test_pregame(self):
        self.assertEqual(compare(self.a, dict(self.b, as_of="2026-12-20T21:00Z"), state)
                         ["status"], "OUTSIDE_PREGAME")

    def test_invalid(self):
        for board in ([self.b, self.b], [dict(self.b, home="C")],
                      [dict(self.b, total=float("nan"))], [self.a], []):
            with self.assertRaises(ValueError):
                audit([[self.a], board])

    def test_runner_export(self):
        from .refresh_guard import aggregate_audit
        import tempfile, json, hashlib
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            paths = []
            for r in (self.a,self.b):
                d = Path(root)/str(len(paths))
                d.mkdir()
                paths.append(d)
                row = dict(league="nfl",event_id=r["id"],away="B",home="A",model_id="v1",
                           start_utc=r["start_PT"],verified_pregame=True,projected_total=r["total"])
                files = {}
                for key,value in [("provenance.json",dict(assembled_at_utc=r["as_of"])),
                                  ("board.json",[row,dict(row,event_id="held",projected_total=None)])]:
                    data = json.dumps(value).encode()
                    (d/key).write_bytes(data)
                    files[key] = hashlib.sha256(data).hexdigest()
                (d/"display-verification.json").write_text(json.dumps(dict(
                    schema="sports.visible_card_verification.v1",date="2026-12-20",rows=2,
                    files=files,action_authority=False)))
            report = aggregate_audit(paths)
            self.assertEqual(report["comparisons"][0]["retained_total"],52)
            self.assertEqual(len(report["holds"]),2)
            (paths[1]/"board.json").write_text("[]")
            with self.assertRaises(ValueError):
                aggregate_audit(paths)
