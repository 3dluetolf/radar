# Baut den Testordner seite/: die echte Seite des Zweigs (nur Buildnummer und eine Testhilfe ergaenzt), Regen vom 28.06.2021.
import sys, os, json, shutil, datetime as dt
R = os.environ['REPO']; sys.path.insert(0, R); sys.dont_write_bytecode = True
import inca_core as c
os.makedirs('seite', exist_ok=True)
for f in ['places.js', 'fplaces.js', 'peaks.js', 'logo.png', 'manifest.json', 'icon-192.png', 'apple-touch-icon.png', 'geo_bg.json']:
    shutil.copy(f'{R}/{f}', 'seite/')
h = open(f'{R}/index.html', encoding='utf-8').read().replace('__BUILDNUM__', 'MUSTER')
alt = 'function setPlayIcon(){'; assert alt in h
h = h.replace(alt, 'window.__m={show:function(i){pause();show(i)}};' + alt, 1)
open('seite/index.html', 'w', encoding='utf-8').write(h)
shutil.copy(f'{R}/sw.js', 'seite/sw.js')
out = c.render_nowcast(f'{R}/RP_INCA_202106280700.nc', 'seite', step_min=10, max_min=360)
for when, fn, mx in out:
    c.to_mercator_png('seite/' + fn)
def manifest(name, bis):
    idx = [i for i, (w, _, _) in enumerate(out) if w.strftime('%H:%M') == bis][0]
    lo = max(0, idx - 12); teil = out[lo:lo + 13]
    fr = [{'time': w.isoformat(), 'file': fn, 'kind': 'radar' if lo + k <= idx else 'forecast', 'max': mx} for k, (w, fn, mx) in enumerate(teil)]
    json.dump({'bounds': c.BOUNDS_MERC, 'now': fr[idx - lo]['time'], 'v': int(out[idx][0].timestamp()),
               'hail': {'max': 0, 'files': {}, 'cells_by_t': {}}, 'frames': fr, 'zeige': idx - lo}, open(f'seite/frames-{name}.json', 'w'))
for n, t in [('schweiz', '13:00'), ('oberland', '12:20'), ('interlaken', '12:20'), ('ausland', '07:10'), ('weit', '13:00'), ('freiburg', '13:00'), ('innsbruck', '13:00'), ('berlin', '13:00')]:
    manifest(n, t)
print(len(out), 'Bilder')
