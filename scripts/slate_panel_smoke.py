"""Offline browser test. No provider calls or forecasts. Uses synthetic signed lines."""
from pathlib import Path
from tempfile import TemporaryDirectory
from subprocess import run
import shutil

from .slate_panels import bundle, embed
from .slate_sources import SLUGS


def example():
    games = []
    for league in SLUGS:
        g = dict(league=league, id=league, home="Home", away="Away", start="2026-12-22T01:15:00Z",
                 kind="Synthetic", visual=bundle([1, 5, 4], [2, 4, 3], -1, 7, [2, 3, 5]),
                 quote=dict(home_line=-1, total=7, home_ats=-110, away_ats=-110))
        games.append(g)
    games.append(dict(league="NFL", id="hold", home="H", away="A", quote={}, issues=["No data"]))
    return embed(games, '2026-12-21')


CHECK = """
<script>
const selector=document.querySelector('#mxgame'), box=document.querySelector('#mxdata')
function check(condition){if(!condition)throw Error('panel smoke mismatch')}
check(selector.length===10)
for(let i=0;i<selector.length;i++){
 selector.value=String(i);selector.onchange({target:selector})
 check(box.querySelectorAll('[data-panel]').length===8)
 check(!box.textContent.includes('NaN'))
 if(i===9){check(!box.querySelector('svg'));continue}
 check(box.querySelector('svg')&&box.textContent.includes('80.00%'))
 if(selector.selectedOptions[0].textContent.includes('MLS'))check(box.textContent.includes('ML · draw'))
 box.querySelector('[data-action=axes]').click()
 check(box.textContent.includes('Home score'))
 box.querySelector('[data-ladder="0"]').click()
 check(box.textContent.includes('scenario'))
 box.querySelector('[data-action=reset]').click()
 check(box.textContent.includes('Home -1 · quoted'))
}
document.body.setAttribute('data-check','all-tracks-ok')
</script>
"""


if __name__ == '__main__':
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/'smoke.html'
        path.write_text('<!doctype html><meta charset="utf-8"><body>'+example()+CHECK)
        browser = shutil.which('google-chrome') or shutil.which('chromium')
        if not browser:
            raise RuntimeError('Chrome required for hosted visual check')
        result = run([browser, '--headless', '--disable-gpu', '--no-sandbox',
                      '--user-data-dir='+tmp+'/profile', '--dump-dom', path.as_uri()],
                     capture_output=True, text=True, timeout=60, check=True)
        if '<body data-check="all-tracks-ok">' not in result.stdout:
            raise RuntimeError('Matchup browser check failed')
        print("9 tracks + 1 held game · 8 panels · axis, line and reset controls passed")
