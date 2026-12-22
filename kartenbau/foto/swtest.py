# Prueft mit echtem Service Worker auf 127.0.0.1: Kacheln werden geladen, aber nicht in den App-Speicher gelegt.
import os, shutil, threading, functools, http.server, json
from PIL import Image
from playwright.sync_api import sync_playwright
D = os.path.abspath('sw'); shutil.rmtree(D, ignore_errors=True); shutil.copytree('seite', D)
shutil.copy(os.environ['PKG'] + '/leaflet/package/dist/leaflet.js', D + '/leaflet.js'); shutil.copy(os.environ['PKG'] + '/leaflet/package/dist/leaflet.css', D + '/leaflet.css')
h = open(D + '/index.html').read()
for e in ('css', 'js'):
    h = h.replace(f'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.{e}', f'leaflet.{e}')
open(D + '/index.html', 'w').write(h)
shutil.copy(D + '/frames-schweiz.json', D + '/frames.json')
kachel = D + '/dummy.webp'; Image.new('RGB', (256, 256), '#dfe5d8').save(kachel)
class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
    def translate_path(self, p):
        return kachel if '/karte/' in p else super().translate_path(p)
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8765), functools.partial(H, directory=D))
threading.Thread(target=srv.serve_forever, daemon=True).start()
with sync_playwright() as pw:
    b = pw.chromium.launch(args=['--no-sandbox']); c = b.new_context(); 
    c.route(lambda u: not u.startswith('http://127.0.0.1'), lambda r: r.abort())
    pg = c.new_page(); n = []
    pg.on('request', lambda r: n.append(r.url) if '/karte/' in r.url else None)
    for _ in range(2):
        pg.goto('http://127.0.0.1:8765/', wait_until='load'); pg.wait_for_timeout(2500)
    r = pg.evaluate("""async()=>{var o=[];for(const k of await caches.keys()){for(const q of await (await caches.open(k)).keys())o.push(q.url)}
        return {gesteuert:!!navigator.serviceWorker.controller,gespeichert:o.length,karte:o.filter(u=>u.indexOf('/karte/')>=0).length,seite:o.some(u=>u.endsWith('.js'))}}""")
    print('Kachelanfragen:', len(n), r)
    b.close()
srv.shutdown()
