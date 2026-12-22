def market_readback(result):
    """Report only same-sample pairs from the verified grader, never a promotion."""
    rows = []
    for cell, group in sorted(result['cells'].items()):
        for key, pair in sorted(group['comparisons'].items()):
            names = key.split('+')
            if len(names) != 2 or 'market' not in names:
                continue
            arm = next(n for n in names if n != 'market')
            scores = pair['scores']
            row = dict(cell=cell, arm=arm, **{k:pair[k] for k in ('graded','pending','pushes','frozen')})
            for metric in ('brier','log_loss'):
                value = None
                if pair['graded']:
                    a, b = scores[arm][metric], scores['market'][metric]
                    if isinstance(a, (float,int)) and isinstance(b, (float,int)):
                        value = a-b
                row[metric+'_minus_market'] = value
            rows.append(row)
    return dict(day=result['day'],freeze_sha256=result['freeze_sha256'],
                results_sha256=result['results_sha256'],rows=rows,
                sign='negative favors arm',automatic_promotion=False,action_authority=False)
