"""Display only. Compact integer joint scores, without sampling or issuing forecasts."""
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np

if __package__:
    from .slate_references import references
else:
    from slate_references import references

TEMPLATE = Path(__file__).with_name("slate_panels.html")
SCHEMA = "matchup-panels.v1"


def bundle(home_scores, away_scores, home_line, total, weights=None):
    """Losslessly group repeated pairs. Never estimate a joint law from marginal probabilities."""
    h, a = np.asarray(home_scores), np.asarray(away_scores)
    k = None if weights is None else np.asarray(weights)

    def valid(x):
        if x.dtype.kind not in 'iuf' or not (x.min() >= 0 and x.max() <= 2**30):
            return False
        return x.dtype.kind != 'f' or (x == np.floor(x)).all()

    if not (h.shape == a.shape and h.ndim == 1 and h.size and valid(h) and valid(a)
            and (k is None or (k.shape == h.shape and valid(k) and k.min() > 0
                               and k.sum(dtype=float) <= 2**53-1))):
        raise ValueError("Invalid paired score mass")
    stride = int(a.max()) + 1
    codes = h.astype('int64', copy=False) * stride
    codes += a.astype('int64', copy=False)
    # Bound working memory even for sparse, adversarially large scores.
    if (int(h.max()) + 1) * stride <= min(4 * h.size, 1 << 18):
        mass = np.bincount(codes, weights=k)
        keys = np.flatnonzero(mass)
        counts = mass[keys].astype('int64', copy=False)
    else:
        keys, inverse = np.unique(codes, return_inverse=True)
        counts = np.bincount(inverse, weights=k).astype('int64', copy=False)
    x, y = keys // stride, keys % stride
    n = h.size if k is None else int(k.sum(dtype='int64'))
    if counts.sum() != n:
        raise ValueError("Joint mass mismatch")

    def center(line, values, sign):
        if line is not None:
            if type(line) not in (int, float) or not math.isfinite(line) or line * 2 % 1:
                raise ValueError("Unsupported threshold")
            return line
        order = np.argsort(values)
        i = np.searchsorted(counts[order].cumsum(), n / 2)
        return sign * int(values[order[i]]) + .5

    return dict(n=n, pairs=np.column_stack((x, y, counts)).tolist(),
                line=center(home_line, x-y, -1), total=center(total, x+y, 1))


def model_view(g, day, cutoff):
    """Whitelisted fields only. No vendor markup, local paths or credentials."""
    keys = ('id', 'league', 'home', 'away', 'start', 'archive', 'kind', 'quote',
            'visual', 'summary', 'issues', 'flags', 'refresh', 'prior_quote', 'cutoff')
    view = {key: g[key] for key in keys if key in g}
    meta = g.get('meta') or {}
    view['meta'] = {k: meta[k] for k in ('model', 'created', 'sha256', 'pooled', 'ml_home',
                                         'ml_count', 'ml_model', 'ml_sha256', 'ml_created') if k in meta}
    view['references'] = references(view, day, cutoff) if cutoff else dict(
        rows=[], issues=['No verified cutoff for external comparison'], sha256=None)
    return view


def embed(games, day, *, linked=False):
    """For native boards, references use the model cutoff. Slate views are prebound."""
    rows = games if linked else [model_view(g, day, g.get('cutoff')) for g in games]
    payload = json.dumps(dict(schema=SCHEMA, day=day, games=rows, linked=linked),
                         sort_keys=True, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    return TEMPLATE.read_text(encoding='utf-8').replace('/*VISUAL_DATA*/', payload)


def bind(card, previous):
    old = {g['id']: g for g in previous.get('games', [])}
    views = []
    for g in card['games']:
        prior = old.get(g['id'])
        if prior and all(g.get(k) == prior.get(k) for k in ('league', 'hid', 'aid', 'start', 'neutral')):
            g['prior_quote'] = prior.get('quote', {})
        view = model_view(g, card['day'], card['built'])
        views.append(view)
    return views


def manifest(card, views, page):
    return dict(schema=SCHEMA, day=card['day'], run=card['run'], revision=card['revision'],
                built=card['built'], card_sha256=sha256(page.encode()).hexdigest(),
                renderer_sha256=sha256(TEMPLATE.read_bytes()).hexdigest(),
                action=False, models_unchanged=True, events=[
                    dict(id=g['id'], league=g['league'], panels=8, pairs=g.get('visual', {}).get('n', 0),
                         paired_sha256=g['meta'].get('sha256'), native_ml_sha256=g['meta'].get('ml_sha256'),
                         reference_sha256=g['references']['sha256'],
                         model_rows=sum(x['kind']=='model' for x in g['references']['rows']),
                         position_rows=sum(x['kind']=='position' for x in g['references']['rows']),
                         issues=g['references']['issues']) for g in views])


def verify_packet(root, card):
    """Rebind the actual displayed event list, renderer, reference archive and UTC cutoff."""
    page = (root/'card.html').read_text(encoding='utf-8')
    marker = '<script type="application/json" id="mxpacket">'
    if page.count(marker) != 1:
        raise ValueError("Missing or duplicate matchup packet")
    data = json.loads(page.split(marker)[1].split('</script>', 1)[0])
    views = data['games']
    if (len(views) != len(card['games']) or embed(views, card['day'], linked=True) not in page
            or manifest(card, views, page) != json.loads((root/'visual-manifest.json').read_bytes())):
        raise ValueError("Visual manifest mismatch")
    for view, g in zip(views, card['games']):
        if ('visual' in view) != ('markets' in g):
            raise ValueError('Visual coverage differs from verified markets')
        if {k: v for k, v in view.items() if k != 'visual'} != model_view(g, card['day'], card['built']):
            raise ValueError("Visual fixture or source mismatch")
    return views
