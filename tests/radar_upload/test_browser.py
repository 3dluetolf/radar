#!/usr/bin/env python3
"""Browsertests zu index.html und sw.js. Nur 127.0.0.1; alles andere wird blockiert (Leaflet kommt aus einem lokalen Ordner).
Aufruf: test_browser.py <site-neu> <site-alt> <leaflet/dist> [chromium firefox webkit]
<site-neu>: von build.py dieses Zweigs, <site-alt>: von build.py aus main (heutiger Stand)."""
import functools, hashlib, http.server, json, os, re, shutil, sys, tempfile, threading, time
from playwright.sync_api import sync_playwright

NEU, ALT, LEAFLET = sys.argv[1:4]; BROWSER = sys.argv[4:] or ["chromium"]
W = tempfile.mkdtemp(); erg = []; log = []; aktuell = []; sha = lambda b: hashlib.sha256(b).hexdigest()


def ok(name, bed, info=""):
    if not bed and aktuell and aktuell[0].fehler: info += f" · Seitenfehler {aktuell[0].fehler[:2]}"
    erg.append(bool(bed)); print(("BESTANDEN " if bed else "FEHLER    ") + name + (f" · {info}" if info else ""), flush=True)


class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
    def end_headers(self):
        if self.path.split("?")[0].endswith((".html", ".js", "/")): self.send_header("Cache-Control", "no-cache")
        super().end_headers()
    def do_GET(self): log.append(self.path); super().do_GET()


http.server.ThreadingHTTPServer.handle_error = lambda *a: None      # Browser bricht beim Schliessen Abrufe ab
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=W)); threading.Thread(target=s.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{s.server_port}/"


def lege(quelle, teile=("alles",)):
    for o, _, ds in os.walk(quelle):
        for d in ds:
            n = os.path.relpath(os.path.join(o, d), quelle)
            if teile == ("alles",) or n in teile or (("bilder" in teile) and n.endswith(".png")):
                os.makedirs(os.path.dirname(f"{W}/{n}"), exist_ok=True); shutil.copy(os.path.join(o, d), f"{W}/{n}.neu"); os.replace(f"{W}/{n}.neu", f"{W}/{n}")

def leer():
    for x in os.listdir(W): shutil.rmtree(f"{W}/{x}") if os.path.isdir(f"{W}/{x}") else os.remove(f"{W}/{x}")

manifest = lambda q=W: json.load(open(f"{q}/frames.json"))
def schreibe(m): json.dump(m, open(f"{W}/f.neu", "w")); os.replace(f"{W}/f.neu", f"{W}/frames.json")

def neue_prognose(m, nr):
    """Datenlauf mit gleichen Zeiten: die letzten drei Bilder bekommen neuen Inhalt und damit neue Namen."""
    m = json.loads(json.dumps(m)); m["v"] += 300
    for f in m["frames"][-3:]:
        d = open(f"{W}/{f['file']}", "rb").read() + b"\0" * nr; n = f["file"].rsplit("_", 1)[0] + f"_{sha(d)}.png"; open(f"{W}/{n}", "wb").write(d); f["file"] = n
    return m


def seite(b, sw="block", uhr=True):
    ctx = b.new_context(viewport={"width": 420, "height": 860}, service_workers=sw) if b.browser_type.name == "chromium" else b.new_context(viewport={"width": 420, "height": 860})
    def weg(r):
        u = r.request.url
        if u.startswith(URL): return r.continue_()
        if "/leaflet/1.9.4/" in u: return r.fulfill(path=os.path.join(LEAFLET, "leaflet.css" if ".css" in u else "leaflet.js"))
        r.abort()
    if sw == "block": ctx.route("**/*", weg)
    else: ctx.route(lambda u: not u.startswith(URL), weg)
    ctx.add_init_script("try{localStorage.setItem('discAck',JSON.stringify({v:'2026-07',t:Date.now()+3e9}))}catch(e){}" + ("" if sw != "block" else "if(navigator.serviceWorker)navigator.serviceWorker.register=function(){return Promise.reject()};"))
    p = ctx.new_page(); p.ladungen = 0; p.fehler = []; aktuell[:] = [p]
    p.on("domcontentloaded", lambda *_: setattr(p, "ladungen", p.ladungen + p.url.startswith(URL))); p.on("pageerror", lambda e: p.fehler.append(str(e)[:120]))
    return ctx, p

# sichtbares Radarbild und Uhrzeit, wie ein Besucher sie sieht
SICHT = "() => [...document.querySelectorAll('img.leaflet-image-layer')].filter(i => +i.style.opacity > 0).map(i => i.src.split('/').slice(-1)[0].split('?')[0])"
STELLE = "(n) => { const s = document.querySelector('.js-slider'); s.value = n; s.oninput.call(s); }"      # Zeitschieber von Hand
IDX = "() => +document.querySelector('.js-slider').value"
def gezeigt(p, sek=12, genug=None):
    """Welche Bilder werden in den naechsten Sekunden gezeigt, und bei welchen Zeitschritten?"""
    b, i, t = set(), set(), time.time()
    while time.time() - t < sek and not (genug and len(i) >= genug): b |= set(p.evaluate(SICHT)); i.add(p.evaluate(IDX)); p.wait_for_timeout(60)
    return b, i
def bis(f, sek=15):
    t = time.time()
    while time.time() - t < sek:
        if f(): return True
        time.sleep(0.1)
    return False
def aufwecken(p):
    """Wie die Rueckkehr aus dem Hintergrund nach ueber einer Minute: loest das Nachladen aus."""
    p.evaluate("() => { const e = Date.now; if (!window._v) { window._v = 0; Date.now = () => e() + window._v; } window._v += 61000; window.dispatchEvent(new Event('focus')); }"); p.wait_for_timeout(1500)


def reihe(b, name):
    N = lambda t: f"{name} {t}"
    # B1
    leer(); lege(NEU); ctx, p = seite(b); p.goto(URL); m = manifest(); alle = {f["file"][2:] for f in m["frames"]}
    da = bis(lambda: p.evaluate(SICHT)); bilder, i = gezeigt(p, 15); geholt = {x.split("/")[-1].split("?")[0] for x in log if "/g/" in x}
    ok(N("B1 Neue Seite, neues Manifest: Bilder geladen, Animation laeuft"), da and bilder <= alle and len(bilder) > 3 and alle <= geholt and not p.fehler and p.ladungen == 1, f"{len(alle)} Bilder geholt, {len(i)} Zeitschritte gesehen"); p.screenshot(path=f"{os.environ.get('BILDER', '/tmp')}/browser_{name}.png")
    # B4
    schreibe(neue_prognose(m, 1)); neu = {f["file"][2:] for f in manifest()["frames"]} - alle; aufwecken(p)
    p.evaluate(STELLE, len(m["frames"]) - 1); k = bis(lambda: set(p.evaluate(SICHT)) & neu)
    ok(N("B2 Neu gerechnete Prognose mit gleichen Zeiten wird uebernommen"), k and p.ladungen == 1, "sichtbar ist das neue Bild"); ctx.close()
    # fehlendes Bild, Manifest unveraendert: Animation darf nicht haengen bleiben, Abfrage gedrosselt
    leer(); lege(NEU); m = manifest(); nr = max(i for i, f in enumerate(m["frames"]) if f["kind"] == "radar") - 1; weg = m["frames"][nr]["file"]; os.rename(f"{W}/{weg}", f"{W}/versteckt"); ctx, p = seite(b); n0 = len(log); p.goto(URL); bis(lambda: p.evaluate(SICHT))
    bilder, i = gezeigt(p, 25); abfragen = len([x for x in log[n0:] if x.startswith("/frames.json")]); laeuft = max(i) > nr
    os.rename(f"{W}/versteckt", f"{W}/{weg}"); p.evaluate(STELLE, nr); geheilt = bis(lambda: weg[2:] in p.evaluate(SICHT))
    ok(N("B3 Ein Bild fehlt: Animation laeuft weiter, hoechstens eine Zusatzabfrage, Bild erscheint spaeter von selbst"), laeuft and abfragen == 2 and geheilt and p.ladungen == 1 and not p.fehler, f"Abfragen des Manifests {abfragen}"); ctx.close()
    # Bild inzwischen abgeloest: Seite holt sofort das neue Manifest
    leer(); lege(NEU); m = manifest(); neu_m = neue_prognose(m, 2); ctx, p = seite(b); treffer = []
    def spaeter(r):
        if not treffer: treffer.append(1); schreibe(neu_m); [os.remove(f"{W}/{f['file']}") for f in m["frames"][-3:]]; r.fulfill(json=m)
        else: r.continue_()
    p.route(re.compile(r"/frames\.json"), spaeter); p.goto(URL); neu = {f["file"][2:] for f in neu_m["frames"][-3:]}; ok1 = bis(lambda: p.evaluate("1") and len([x for x in log if any(n in x for n in neu)]) >= 3, 10)
    ok(N("B4 Bilder schon aufgeraeumt: Seite holt sofort das neue Manifest"), ok1 and treffer and p.ladungen == 1); ctx.close()
    # heutige Seite offen, dann neuer Stand vollstaendig
    leer(); lege(ALT); ctx, p = seite(b); p.goto(URL); a = bis(lambda: p.evaluate(SICHT)); lege(NEU); aufwecken(p); g = bis(lambda: p.ladungen >= 2 and p.evaluate(SICHT) and p.evaluate(SICHT)[0] in {f["file"][2:] for f in manifest()["frames"]}); p.wait_for_timeout(2500)
    ok(N("B5 Heutige Seite ist offen, neuer Stand kommt: laedt sich genau einmal neu und zeigt die neuen Bilder"), a and g and p.ladungen == 2 and not p.fehler, f"Ladungen {p.ladungen}"); ctx.close()
    # heutige Seite liest neues Manifest (Umschalten knapp nach dem Laden der Seite, Codeversion gleichgesetzt)
    leer(); lege(NEU); shutil.copy(f"{ALT}/index.html", f"{W}/index.html"); m = manifest(); m["code"] = manifest(ALT)["code"]; schreibe(m); ctx, p = seite(b); p.goto(URL); a = bis(lambda: p.evaluate(SICHT)); bilder, _ = gezeigt(p, 6)
    ok(N("B6 Heutige Seite versteht das neue Manifest"), a and bilder <= {f["file"][2:] for f in m["frames"]} and bilder and not p.fehler); ctx.close()
    # neue Seite, noch altes Manifest: Zustand waehrend des ersten Laufs
    leer(); lege(ALT); shutil.copy(f"{NEU}/index.html", f"{W}/index.html"); ctx, p = seite(b); p.goto(URL); p.wait_for_timeout(2500); a = bis(lambda: p.evaluate(SICHT)); bilder, _ = gezeigt(p, 5)
    ok(N("B7 Neue Seite versteht das alte Manifest, keine Neuladeschleife"), a and bilder <= {f["file"] for f in manifest()["frames"]} and bilder and p.ladungen <= 2 and not p.fehler, f"Ladungen {p.ladungen}"); ctx.close()
    # Service Worker
    leer(); lege(NEU); ctx, p = seite(b, sw="allow"); p.goto(URL)
    try: p.wait_for_function("() => navigator.serviceWorker && navigator.serviceWorker.controller", timeout=10000); sw = True
    except Exception: sw = False
    if not sw: print(f"NICHT AUSGEFUEHRT {name} B8: Service Worker in dieser Testumgebung nicht aktiv", flush=True); ctx.close(); return
    p.wait_for_timeout(1000); schreibe(neue_prognose(manifest(), 3)); p.ladungen = 0; p.goto(URL); p.wait_for_timeout(4000); daten = p.ladungen
    f = open(f"{W}/sw.js").read(); nummer = f.split("radar-")[1][:10]; open(f"{W}/sw.js", "w").write(f.replace(nummer, "2701010000")); p.ladungen = 0; p.goto(URL); p.wait_for_timeout(4000); code = p.ladungen; p.ladungen = 0; p.goto(URL); p.wait_for_timeout(3000); danach = p.ladungen
    ok(N("B8 Service Worker: Datenlauf laedt nichts neu, neuer Code genau einmal"), (daten, code, danach) == (1, 2, 1), f"Ladungen je Aufruf: Datenlauf {daten}, neuer Code {code}, danach {danach}")
    ctx.close()


with sync_playwright() as pw:
    for n in BROWSER:
        b = getattr(pw, n).launch(executable_path=os.environ.get("CHROMIUM_PFAD") if n == "chromium" else None); print(f"--- {n} {b.version}")
        try: reihe(b, n)
        except Exception as x: ok(f"{n} Testfehler", False, repr(x)[:400])
        b.close()
print(f"\n{sum(erg)} von {len(erg)} bestanden"); sys.stdout.flush(); os._exit(0 if all(erg) else 1)
