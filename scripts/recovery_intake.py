"""Read-only recovery intake. Never credits units, arms a model or edits a registry."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

SLOTS = tuple(f'RJ-005-AVAILABILITY-{i:02}' for i in range(1, 7))
MODEL = 'nfl.rs.epa_logit_ridge.v0_2.shadow'
REGISTRY_PIN = '2efa3b4ee8e998c4e13323f89c3c01bf0e15de1c2bb870cb72483bd2ae5b50e7'


def check(valid, message):
    if not valid:
        raise ValueError(message)


def strict(pairs):
    d = dict(pairs)
    check(len(d) == len(pairs), 'DUPLICATE_KEY')
    return d


def read_pinned(path, pin):
    raw = path.read_bytes()
    check(hashlib.sha256(raw).hexdigest() == pin, 'DIGEST_MISMATCH')
    return json.loads(raw, object_pairs_hook=strict)


def utc(value):
    check(isinstance(value, str) and 'T' in value and value.endswith('Z'), 'UTC_REQUIRED')
    return datetime.fromisoformat(value[:-1] + '+00:00')


def inspect_wnba(catalog, pin, folder, now, *, games=None):
    """Catalog digest must be supplied separately by an independent evidence custodian."""
    table = read_pinned(catalog, pin)
    check(table['schema'] == 'rj005.catalog.v1' and set(table['slots']) == set(SLOTS),
          'INCOMPLETE_COHORT')
    sections, events, identities = {}, {}, {}
    result = {}
    for slot in SLOTS:
        try:
            r = table['slots'][slot]
            identity = (r['event_id'], r['team_id'])
            check(all(isinstance(v, str) and v.strip() == v and v for v in identity), 'IDENTITY')
            identities.setdefault(identity, []).append(slot)
            start = utc(r['start_utc'])
            events.setdefault(identity[0], {})[slot] = start
            if games is not None:
                game = games[identity[0]]
                check(identity[1] in {str(game[k]['teamId']) for k in ('awayTeam', 'homeTeam')}
                      and start == utc(game['gameDateTimeUTC']), 'OFFICIAL_TEAM_EVENT_TIP')
            published = utc(r['published_utc'])
            captured = utc(r['captured_utc'])
            check(published <= captured <= now and published < start, 'TIME_CONFLICT')
            url = urlsplit(r['url'])
            # The official PDF store has a distinct league-specific path on the NBA CMS.
            # A pinned report is only a candidate for review, never automatic evidence.
            pdf = published.astimezone(ZoneInfo('America/New_York')).strftime(
                'https://ak-static.cms.nba.com/referee/wnba_injury/Injury-Report_%Y-%m-%d_%I_%M%p.pdf')
            cms = r['url'] == pdf
            check(cms or (url.scheme == 'https' and url.hostname and url.netloc == url.hostname
                          and (url.hostname == 'wnba.com' or url.hostname.endswith('.wnba.com'))), 'SOURCE')
            p = folder / (slot + '.report')
            check(not p.is_symlink() and p.is_file(), 'REPORT_ABSENT')
            raw = p.read_bytes()
            check(raw and hashlib.sha256(raw).hexdigest() == r['report_sha256'], 'REPORT_DIGEST')
            if cms:
                # Exact official CMS reports require both schedule identity and
                # a named section. An omitted team never means available.
                from scripts.source_wnba_recovery import _pdf_text, _sections
                check(games is not None, 'OFFICIAL_SCHEDULE_REQUIRED')
                minute = published.replace(second=0, microsecond=0).astimezone(ZoneInfo('America/New_York'))
                text, created = _pdf_text(raw, minute)
                check(datetime.fromisoformat(created) <= captured, 'PDF_CREATED_AFTER_CAPTURE')
                row, = [s for s in _sections(text, game) if s['team_id'] == identity[1]]
                check(row['status'] == 'ARCHIVE_SECTION_ONLY', 'OFFICIAL_SECTION_' + row['status'])
            lo, hi = r['section_bytes']
            check(type(lo) is type(hi) is int and 0 <= lo < hi <= len(raw), 'SECTION_BOUNDS')
            check(hashlib.sha256(raw[lo:hi]).hexdigest() == r['section_sha256'], 'SECTION_DIGEST')
            sections.setdefault((r['report_sha256'], lo, hi), []).append(slot)
            result[slot] = 'ARCHIVE_ONLY' if captured >= start else 'PRESTART_REVIEW_REQUIRED'
        except (ValueError, KeyError, TypeError, OSError, AttributeError, subprocess.SubprocessError) as exc:
            result[slot] = 'BLOCKED ' + str(exc)
    # Reject both sides of contradictory evidence, independent of catalog order.
    for (digest_a, a, b), left in sections.items():
        for (digest_b, c, d), right in sections.items():
            if digest_a == digest_b and (a, b) != (c, d) and a < d and c < b:
                result.update(dict.fromkeys(left + right, 'BLOCKED OVERLAPPING_REPORT_SECTION'))
    for group in events.values():
        if len(set(group.values())) > 1:
            result.update(dict.fromkeys(group, 'BLOCKED CONFLICTING_TIP'))
    for groups, reason in ((sections, 'REPEATED_REPORT_SECTION'), (identities, 'REPEATED_TEAM_EVENT')):
        for slots in groups.values():
            if len(slots) > 1:
                result.update(dict.fromkeys(slots, 'BLOCKED ' + reason))
    return result


def inspect_nfl(registry):
    entry = read_pinned(registry, REGISTRY_PIN)['models'][MODEL]
    check(entry['role'] == 'REGULAR_SEASON_OFFLINE_SHADOW'
          and entry['forecast_authority'] == 'NONE'
          and entry['score_simulation'] == 'WITHDRAWN'
          and entry['official_units'] == 0 and entry['promotion'] == 'NO_PROMOTE'
          and all(entry[k] is False for k in ('prospective_paper_armed', 'action_authority',
              'default_eligible', 'forecast_registration', 'live_authority', 'market_overlay',
              'publication_eligible')), 'SCOPE_CHANGED')
    return 'OFFLINE_ONLY_PAPER_UNARMED'


def audit(root, catalog=None, pin=None, folder=None):
    r = dict(action_authority=False, credited_units=0, registration=False, publication=False)
    try:
        r['RJ-006'] = inspect_nfl(root / 'data/nfl/model/registry_v4.json')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        r['RJ-006'] = 'BLOCKED ' + str(exc)
    try:
        check(catalog and pin and folder, 'OBLIGATION_CATALOG_UNBOUND')
        r['RJ-005'] = inspect_wnba(catalog, pin, folder, datetime.now(timezone.utc))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        r['RJ-005'] = dict.fromkeys(SLOTS, 'BLOCKED ' + str(exc))
    return r


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path('.'))
    p.add_argument('--catalog', type=Path)
    p.add_argument('--pin')
    p.add_argument('--folder', type=Path)
    print(json.dumps(audit(**vars(p.parse_args())), indent=2))
