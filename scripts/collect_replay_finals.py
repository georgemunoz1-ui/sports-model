"""Collect offline replay inputs. Reconstructed finals, no historical availability claim."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import time
from urllib.request import Request, urlopen

# Bound requests below the scoreboard page limit. Ranges are inclusive.
WINDOWS = {
    'NFL': ('football/nfl', '2024-09-05', '2025-01-05', 14),
    'FBS': ('football/college-football', '2024-08-24', '2024-12-14', 7),
    'FCS': ('football/college-football', '2024-08-24', '2024-11-24', 7),
    'CBB': ('basketball/mens-college-basketball', '2025-01-02', '2025-02-15', 4),
    'NBA': ('basketball/nba', '2025-01-02', '2025-04-12', 14),
    'WNBA': ('basketball/wnba', '2025-05-16', '2025-09-11', 21),
    'NHL': ('hockey/nhl', '2025-01-02', '2025-04-15', 14),
    'MLB': ('baseball/mlb', '2025-04-01', '2025-06-30', 10),
    'MLS': ('soccer/usa.1', '2025-02-22', '2025-10-18', 21),
}
GROUP = {'CBB': 50, 'FBS': 80, 'FCS': 81}
CFB = 'https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/schedules/parquet/cfb_schedules_2024.parquet'
UTC = timezone.utc


def packed(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def pull(url, receipt):
    receipt['url'] = url
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={'User-Agent': 'sports-model-historical-research/1.0'}),
                         timeout=15) as response:
                if response.status != 200 or response.geturl() != url:
                    raise ValueError('Response URL or status mismatch')
                data = response.read(32 * 1024**2 + 1)
            if not 0 < len(data) <= 32 * 1024**2:
                raise ValueError('Response size outside bounds')
            receipt.update(sha256=sha256(data).hexdigest(), bytes=len(data),
                           retrieved_at_utc=datetime.now(UTC).isoformat())
            return data
        except OSError as exc:
            if attempt == 2 or getattr(exc, 'code', None) in (400, 401, 403, 404, 429):
                raise
            time.sleep(2**attempt)


def utc(value):
    t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if t.utcoffset() is None:
        raise ValueError('Missing timezone')
    return t.astimezone(UTC).isoformat().replace('+00:00', 'Z')


def score(value):
    if isinstance(value, dict):
        value = value['value']
    if isinstance(value, bool) or not float(value).is_integer() or not 0 <= float(value) < 1000:
        raise ValueError('Invalid score')
    return int(float(value))


def parse(event, lg):
    season = event['season']
    if 'seasonType' in event:
        st=event['seasonType']
        if (st.get('name')!='Regular Season' if lg=='MLS' else str(st.get('type'))!='2'):
            return
        season={'type':2}
    slug = season.get('slug')
    if lg != 'MLS' and (slug != 'regular-season' if slug else str(season.get('type')) != '2'):
        return
    c, = event['competitions']
    status = (c.get('status') or event['status'])['type']
    final_name = 'STATUS_FULL_TIME' if lg == 'MLS' else 'STATUS_FINAL'
    if status['completed'] is not True or status.get('state') != 'post' or status.get('name') != final_name:
        return
    if lg == 'NBA' and str(c.get('type', {}).get('id')) == '39':
        return
    if lg == 'MLS' and any('playoff' in str(t).lower() or 'cup' in str(t).lower() for t in c.get('notes', [])):
        return
    sides = {s['homeAway']: s for s in c['competitors']}
    if set(sides) != {'home', 'away'} or len(c['competitors']) != 2:
        raise ValueError('Invalid sides')
    h, a = sides['home'], sides['away']
    ids = [str(s['team']['id'] if 'team' in s else s['id']) for s in (h, a)]
    key = str(event['id'])
    if ids[0] == ids[1] or not all(x.isdigit() and int(x) > 0 for x in [key, *ids]):
        raise ValueError('Invalid identity')
    x, y = score(h['score']), score(a['score'])
    if x == y and lg not in ('MLS', 'NFL'):
        raise ValueError('Invalid tie')
    neutral = c.get('neutralSite', False)
    if type(neutral) is not bool:
        raise ValueError('Invalid neutral flag')
    start = utc(event['date'])
    _, begin, end, _ = WINDOWS[lg]
    if not begin <= start[:10] <= (date.fromisoformat(end) + timedelta(days=1)).isoformat():
        return
    return key, [*ids, x, y, neutral, start]


def jobs():
    # Use one season schedule per team. The lookup is for discovery only.
    for lg, (sport, first, last, days) in WINDOWS.items():
        if lg=='FBS':
            continue
        base=f'https://site.api.espn.com/apis/site/v2/sports/{sport}/teams'
        index = dict(league=lg)
        try:
            obj=json.loads(pull(base+'?limit=500'+(f'&groups={GROUP[lg]}' if lg in GROUP else ''),index))
            ids=sorted({str(r['team']['id']) for r in obj['sports'][0]['leagues'][0]['teams']},key=int)
            year=2024 if lg in ('NFL','FCS') else 2025
            for team in ids[:(52 if lg in ('CBB','FCS') else 14)]:
                yield lg,base+f'/{team}/schedule?season={year}'+('' if lg=='MLS' else '&seasontype=2')
        except Exception as exc:
            print('TEAM_INDEX_ERROR',lg,str(exc)[:90],flush=True)
        if lg=='FCS':
            for i in range(13):
                day=date(2024,8,31)+timedelta(days=i*7)
                yield lg,f'https://site.api.espn.com/apis/site/v2/sports/{sport}/scoreboard?dates={day:%Y%m%d}&limit=500&groups=81'


def page(job):
    lg, url = job
    source = dict(league=lg)
    rows, rejected = [], Counter()
    try:
        events = json.loads(pull(url, source))['events']
        if not isinstance(events, list):
            raise ValueError('Missing events array')
        source.update(raw_count=len(events), possibly_truncated=len(events) >= 500)
        for e in events:
            try:
                result = parse(e, lg)
                if result:
                    rows.append(result)
                else:
                    rejected['out_of_scope'] += 1
            except (ValueError, TypeError, KeyError, OverflowError, AttributeError) as exc:
                rejected[type(exc).__name__] += 1
        source.update(rejected=dict(rejected), event_ids=[r[0] for r in rows])
    except Exception as exc:
        source['error'] = str(exc)[:180]
        rows = []
    return source, rows


def divisions(source):
    """Check both participants against the historical season, never a current roster."""
    import pyarrow.parquet as pq
    fields = ('game_id home_id away_id home_division away_division season season_type '
              'completed start_date start_time_tbd neutral_site home_points away_points').split()
    table = pq.ParquetFile(io.BytesIO(pull(CFB, source))).read(columns=fields)
    out = {'FBS': {}, 'FCS': {}}
    eligible = set()
    for r in table.to_pylist():
        if r['season'] == 2024:
            for side in ('home','away'):
                if str(r[side+'_division']).upper() == 'FCS':
                    eligible.add(str(r[side+'_id']))
        lg = str(r['home_division']).upper()
        if (lg not in out or str(r['away_division']).upper() != lg or r['season'] != 2024
                or r['season_type'] != 'regular' or r['completed'] is not True
                or r['start_time_tbd'] is not False or type(r['neutral_site']) is not bool):
            continue
        key, h, a = (str(r[f]) for f in ('game_id', 'home_id', 'away_id'))
        if h == a or key in out[lg] or not all(t.isdigit() and int(t)>0 for t in (key,h,a)):
            raise ValueError('Invalid football identity')
        x, y = score(r['home_points']), score(r['away_points'])
        if x != y:
            out[lg][key] = [h, a, x, y, r['neutral_site'], utc(r['start_date'])]
    source['verified_fcs_members'] = sorted(eligible)
    return out


def collect(out_dir):
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    rows = {lg: {} for lg in WINDOWS}
    sources, conflicts = [], {lg: set() for lg in WINDOWS}
    with ThreadPoolExecutor(max_workers=4) as executor:
        for source, events in executor.map(page, jobs()):
            lg = source['league']
            sources.append(source)
            for key, row in events:
                if rows[lg].setdefault(key, row) != row:
                    conflicts[lg].add(key)
    for lg, bad in conflicts.items():
        for key in bad:
            rows[lg].pop(key, None)
    print('PARSED', {lg:len(a) for lg,a in rows.items()}, Counter(s.get('error') for s in sources),flush=True)
    proof = {}
    try:
        verified = divisions(proof)
    except Exception as exc:
        proof.update(error=str(exc)[:180], scope='ESPN_GROUP_ONLY_EXCLUDING_SHARED_IDS')
        for key in set(rows['FBS']) & set(rows['FCS']):
            for lg in ('FBS','FCS'):
                del rows[lg][key]
    else:
        proof['scope'] = 'BOTH_TEAMS_SAME_DIVISION_2024'
        # FBS schedules identify FCS visitors by division, but omit most
        # FCS-vs-FCS games. Admit only ESPN finals with both IDs verified.
        known = set(proof['verified_fcs_members'])
        for key, row in rows['FCS'].items():
            if set(row[:2]) <= known and key not in rows['FBS']:
                verified['FCS'].setdefault(key,row)
        for lg, finals in verified.items():
            quarantine = {k for k in rows[lg].keys() & finals.keys() if rows[lg][k][:4] != finals[k][:4]}
            conflicts[lg].update(quarantine)
            # The same historical provider used by the football runner also fills
            # missing scoreboard pages and supplies the original neutral-site flags.
            rows[lg] = {k: v for k, v in finals.items() if k not in conflicts[lg]}
            proof[lg] = dict(accepted=len(rows[lg]), score_conflicts=len(quarantine))
    body = packed(rows)
    counts = {lg: len(d) for lg,d in rows.items()}
    report = dict(history_sha256=sha256(body).hexdigest(), counts=counts, sources=sources,
                  conflicts={k:sorted(v) for k,v in conflicts.items()}, football=proof,
                  historical_availability_proven=False, market_input=False,
                  schema=['home_id','away_id','home_score','away_score','neutral','utc_start'])
    with (root/'history.json').open('xb') as f:
        f.write(body)
    with (root/'provenance.json').open('xb') as f:
        f.write(packed(report))
    print('HISTORY', counts, 'failed pages', sum('error' in s for s in sources), 'CFB', proof['scope'], flush=True)
    return rows


if __name__ == '__main__':
    collect(sys.argv[1])
