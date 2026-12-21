"""Exercise an exported map using the hosted runner's Chrome, with no third-party JS."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

probe = """
<script>
try {
const find=s=>document.querySelector(s);
const check=(b,m)=>{if(!b)throw new Error(m)};
const put=(id,val)=>{find(id).value=val;find(id).dispatchEvent(new Event('input'))};
check(document.querySelectorAll('.item').length===D.routes.length,'route count');
check(document.body.scrollWidth<=window.innerWidth,'page overflow');
find('[data-track="NFL"]').click();
put('#q','report_missing_count');
check(find('.match').textContent==='report_missing_count','field search');
find('#reset').click();
put('#agent','personnel');
check(find('#role').textContent.toLowerCase().includes('personnel'),'agent handoff');
find('#reset').click();
find('#registry').click();
check(find('#aux').textContent.includes('nfl.integrated_context'),'defaults');
find('#close').click();
find('[data-stage="1"]').click();
put('#market','ATS');
find('.item').click();
find('[data-jump]').click();
find('#reset').click();
put('#q','#214');
check(find('#detail').textContent.includes('#214'),'review lookup');
document.body.setAttribute('data-tested','pass');
} catch(ex) {document.body.setAttribute('data-tested',ex.message)}
</script>
"""

def smoke(folder):
    chrome = shutil.which('google-chrome') or shutil.which('chromium')
    if not chrome:
        raise RuntimeError('Chrome required for UI checks')
    folder.mkdir(parents=True,exist_ok=True)
    html=(folder/'feature-map.html').resolve()
    subprocess.run([sys.executable,'scripts/feature_map.py','--html',str(html)],check=True)
    with tempfile.TemporaryDirectory() as tmp:
        test=Path(tmp)/'probe.html'
        test.write_text(html.read_text().replace('</body>',probe+'</body>'))
        for width,height in [(1360,940),(390,844)]:
            args=[chrome,'--headless','--disable-gpu','--disable-background-networking',
                  '--no-first-run','--hide-scrollbars',f'--window-size={width},{height}',
                  '--user-data-dir='+tmp+'/profile']
            data=subprocess.check_output([*args,'--dump-dom',test.as_uri()],text=True,timeout=40)
            if '<body data-tested="pass">' not in data:
                raise ValueError(data.split('<body',1)[-1][:150])
            subprocess.run([*args,'--screenshot='+str((folder/f'map-{width}.png').resolve()),html.as_uri()],
                           check=True,timeout=40)
            print(width,'navigation passed')

if __name__=='__main__':
    smoke(Path(sys.argv[1]))
