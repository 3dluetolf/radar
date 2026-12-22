# Bildschirmfotos der Testseite. Alles wird lokal beantwortet, nichts geht ins Netz.
import json, os, sys, re, datetime as dt
from playwright.sync_api import sync_playwright
P = os.environ['PKG']; S = os.path.abspath('seite')
K = sys.argv[1]                     # Ordner mit karte/{z}/{x}/{y}.webp
ZIEL = os.path.abspath('fotos'); os.makedirs(ZIEL, exist_ok=True)
ANS = {'schweiz': (46.80, 8.23, 8, 7), 'oberland': (46.62, 7.95, 10, 10), 'interlaken': (46.686, 7.863, 13, 13), 'ausland': (47.95, 7.90, 9, 9),
       'freiburg': (47.995, 7.850, 13, 13), 'innsbruck': (47.268, 11.393, 13, 13), 'berlin': (52.520, 13.405, 11, 11)}
FONT = ''.join("@font-face{font-family:'Montserrat';font-weight:%s;src:url(http://muster.local/font/%s.woff2) format('woff2')}" % (w, w) for w in (400, 500, 600, 700, 800))
TYP = {'html': 'text/html', 'js': 'application/javascript', 'css': 'text/css', 'png': 'image/png', 'json': 'application/json', 'woff2': 'font/woff2', 'webp': 'image/webp'}
PC = dict(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
HANDY = dict(viewport={'width': 390, 'height': 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
             user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1')
FAELLE = [(n, 'computer', PC, a, a[2]) for n, a in ANS.items()] + [(n, 'handy', HANDY, a, a[3]) for n, a in ANS.items()]
for w, h_ in ((1920, 1080), (2560, 1440)):      # ganz hinausgezoomt (Stufe 6)
    FAELLE.append(('weit', str(w), dict(viewport={'width': w, 'height': h_}, device_scale_factor=1), (46.83, 8.23, 6, 6), 6))
def datei(route, p):
    if not os.path.isfile(p): return route.fulfill(status=404, body='')
    route.fulfill(status=200, body=open(p, 'rb').read(), content_type=TYP.get(p.rsplit('.', 1)[-1], 'application/octet-stream'))
with sync_playwright() as pw:
    b = pw.chromium.launch(args=['--no-sandbox'])
    for name, geraet, opt, a, zoom in FAELLE:
        mf = json.load(open(f'{S}/frames-{name}.json')); fehlt = []; aussen = []; geladen = []
        ctx = b.new_context(locale='de-CH', timezone_id='Europe/Zurich', service_workers='block', **opt)
        ctx.add_init_script("localStorage.setItem('discAck',JSON.stringify({v:'2026-07',t:%d}));localStorage.setItem('installHintDismissed','1');" % (dt.datetime.fromisoformat(mf['now']).timestamp() * 1000 + 60000))
        pg = ctx.new_page(); pg.clock.set_fixed_time(dt.datetime.fromisoformat(mf['now']) + dt.timedelta(minutes=4))
        fehler = []; pg.on('pageerror', lambda e: fehler.append(str(e)))
        def h(route):
            u = route.request.url.split('?')[0]
            if 'leaflet' in u and u.endswith(('.js', '.css')): return datei(route, f'{P}/leaflet/package/dist/leaflet.' + u.rsplit('.', 1)[-1])
            if 'fonts.googleapis' in u: return route.fulfill(status=200, body=FONT, content_type='text/css')
            if not u.startswith('http://muster.local/'): aussen.append(u); return route.abort()
            r = u[len('http://muster.local/'):] or 'index.html'
            if r == 'frames.json': return datei(route, f'{S}/frames-{name}.json')
            if r.startswith('font/'): return datei(route, f'{P}/fontsource-montserrat/package/files/montserrat-latin-{r[5:8]}-normal.woff2')
            if r.startswith('karte/'):
                (geladen if os.path.isfile(f'{K}/{r}') else fehlt).append(r)
                return datei(route, f'{K}/{r}')
            datei(route, f'{S}/{r}')
        pg.route('**/*', h)
        pg.goto(f'http://muster.local/?c={zoom}/{a[0]}/{a[1]}', wait_until='networkidle')
        pg.add_style_tag(content='.leaflet-tile{opacity:1!important}'); pg.wait_for_timeout(1200)
        pg.evaluate(f"window.__m.show({mf['zeige']})"); pg.wait_for_timeout(900)
        pg.screenshot(path=f'{ZIEL}/{name}-{geraet}.jpg', type='jpeg', quality=78, scale='css')
        z = pg.evaluate("""(()=>{var o=document.getElementById('osm'),r=o.getBoundingClientRect(),
            t=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
            var f=document.getElementById('fsBtn'),k=f.getBoundingClientRect();
            return {knopf_ueberdeckt:f.classList.contains('show')&&!(r.right<=k.left||k.right<=r.left||r.bottom<=k.top||k.bottom<=r.top),
                    osm:[Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height)],obenauf:t===o,
                    carto:document.documentElement.outerHTML.toLowerCase().indexOf('carto')>=0}})()""")
        print(name, geraet, 'geladen:', len(geladen), 'fehlen:', len(fehlt), fehlt[:3], z, '| blockiert:',
              sorted(set(re.sub(r'(https?://[^/]+).*', r'\1', x) for x in aussen)), fehler[:2])
        ctx.close()
    b.close()
