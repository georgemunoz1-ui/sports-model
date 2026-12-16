"""Held, market-blind sensitivity on existing CBB distributions. No fitting or grading."""
import csv
from datetime import datetime
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from research import ats_calibration as ats

ROOT = Path(__file__).resolve().parents[2]
FITS = ROOT / 'data/research/closing_holdout_20261205'
PINS = {
    'research-cbb.zip': '4d9835a3a702a8bad3cf8cb1eb6358d7b92bcc241a059a86e66f8ed1199c57d1',
    'cbb/native/card.json': 'e65e5282dfdad7885713dfdebfb0b2d2002daffd217b16b916358ca4daab82b0',
    'frozen_ats_calibrator.json': '4280a13988e01d2d42b635148662e1049f62c5d53ecd8a29f7a24c8aa51c59da',
    'cbb_total_location_fit.json': 'd8ac75fd7f3f42420a22f64103522dc6c63bfa5d8793576c5b1d992d438cf21f',
    'protocol.json': 'f52d6b8deb7e1051ce6434a3d39400644e30709a4c5454e277414c3fb7dc0361'
}


def check(ok, why):
    if not ok:
        raise ValueError(why)


def pinned(name, data):
    check(sha256(data).hexdigest() == PINS[name], name)
    return json.loads(data)


def half_lines(dist, lines, offset=0):
    x = np.array(dist['support'])
    p = np.array(dist['masses'], dtype=float)
    check(x.dtype.kind in 'iu' and x.ndim == 1 and x.shape == p.shape and
          (np.diff(x) > 0).all() and (p >= 0).all() and
          abs(math.fsum(p) - 1) < 1e-10, 'invalid supplied law')
    check(np.all(np.mod(lines, 1) == .5) and isinstance(offset, int), 'half points only')
    yes = (x + offset > lines[:, None]) @ p
    no = (x + offset < lines[:, None]) @ p
    return np.column_stack((no, np.zeros_like(yes), yes)) / (yes + no)[:, None]


def run():
    check(os.getenv('GITHUB_ACTIONS') == 'true' and
          os.environ['GITHUB_REF'] == 'refs/heads/lab/dec16-opportunity-20261216', 'hosted lab only')
    work = Path(os.environ['RUNNER_TEMP'])
    out = work / 'report'
    out.mkdir()
    archive = work / 'archives/17002441494.zip'
    check(sha256(archive.read_bytes()).hexdigest() == PINS['research-cbb.zip'], 'archive')
    with ZipFile(archive) as z:
        card = pinned('cbb/native/card.json', z.read('cbb/native/card.json'))
    model, total, protocol = [pinned(name, (FITS / name).read_bytes()) for name in list(PINS)[2:]]
    check(ats._code_hash() == model['code_sha256'] and model['temperature_slope'] == .25
          and total['shift_points'] == -1 and protocol['decision'] == 'HOLD', 'pin')
    check(card['date'] == '2026-12-16' and card['canonical_registration'] is False and
          card['market_input'] is False and total['market_input'] is False and
          all(s['action_authority'] is False for s in (model, total, card, protocol)), 'scope')
    check(all(datetime.fromisoformat(t) < datetime.fromisoformat(card['as_of_utc']) for t in
              (model['created_at_utc'], total['created_at_utc'], protocol['frozen_at_utc'])), 'late')
    trained = set(model['training_events']) | set(total['training_events'])
    seen = set()
    rows = []
    for row in card['forecasts']:
        if 'simulation' not in row:
            continue
        eid = row['event_id']
        check(eid not in trained | seen and row['action_authority'] is False, 'event')
        check(all(row[k] == model[k] == total['scope'][k] for k in ('model_id', 'settlement'))
              and model['cohort'] == total['scope']['cohort'], 'wrong model')
        check(datetime.fromisoformat(card['generated_at_utc']) <
              datetime.fromisoformat(row['start_time_utc']), 'pregame')
        seen.add(eid)
        for kind, lines in [('margin', np.arange(-59.5, 60)), ('total', np.arange(80.5, 261))]:
            dist = row['distributions'][kind]
            base = half_lines(dist, -lines if kind == 'margin' else lines)
            adjusted = (ats._apply(base, model['temperature_slope']) if kind == 'margin'
                        else half_lines(dist, lines, total['shift_points']))
            for a in (base, adjusted):
                check(np.isfinite(a).all() and (a >= 0).all() and (a <= 1 + 1e-12).all()
                      and (a[:, 1] == 0).all() and np.max(abs(a.sum(axis=1) - 1)) < 1e-12
                      and (np.diff(a[:, 2]) * (1 if kind == 'margin' else -1) >= -1e-12).all(), 'mass')
            for line, b, a in zip(lines, base, adjusted):
                rows.append((eid, kind, line, b[2], b[0], a[2], a[0]))
    check(len(seen) == card['forecast_count'] == 43 and len(rows) == 43 * 301, 'population')
    with (out / 'sensitivity.csv').open('w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['event_id', 'product', 'home_handicap_or_total', 'parent_home_or_over',
                    'parent_away_or_under', 'stress_home_or_over', 'stress_away_or_under'])
        w.writerows(rows)
    report = dict(status='RED/HOLD', pick='NO_PICK', overlay=False, action_authority=False,
                  units=0, official_registration=False, market_input=False, grading=False,
                  scope='Native CBB only, research sensitivity. No validation or line recommendation.',
                  archive_id=17002441494, source_run=49802808779, inputs=PINS,
                  commit=os.environ['GITHUB_SHA'], run=os.environ['GITHUB_RUN_ID'],
                  events=len(seen), training_overlap=0, contracts=len(rows),
                  slope=model['temperature_slope'], translation=total['shift_points'],
                  training_n=[len(s['training_events']) for s in (model, total)])
    print(json.dumps(report))
    (out / 'receipt.json').write_text(json.dumps(report, indent=2))
    (out / 'SHA256SUMS').write_text(''.join(f'{sha256(p.read_bytes()).hexdigest()}  {p.name}\n'
                                           for p in sorted(out.iterdir())))


if __name__ == '__main__':
    run()
