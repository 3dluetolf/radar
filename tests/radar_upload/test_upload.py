#!/usr/bin/env python3
"""Tests zu veroeffentlichen.py und rueckfall/. Nur 127.0.0.1, erfundene Daten und Zugangsdaten.
Braucht root (legt den Benutzer radartest und /srv/pm an), openssh-server und die Pakete aus requirements-upload.txt.
Nur in einer Wegwerf-Umgebung starten:  python3 tests/radar_upload/test_upload.py [Nummern …]"""
import functools, hashlib, http.server, json, os, random, re, shutil, signal, socket, stat, subprocess, sys, threading, time
import paramiko

HIER = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(os.path.dirname(HIER))
W, PW, NUTZER = "/srv/pm", 'Te$t "p\\w\' ;x', "radartest"
R = f"{W}/heim/eigermaker.ch/radar"; T0 = 1797900000
sha = lambda b: hashlib.sha256(b).hexdigest()
sh = lambda *a: subprocess.run(a, check=True, capture_output=True, text=True)
erg, dienste = [], []
netz = {"schneiden": None, "stocken": None, "verzoegern": 0.0, "abweisen": 0}     # Stoerungen des Zwischenrechners
web = {"verboten": None, "umleiten": False}


def ok(name, bed, info=""):
    erg.append((name, bool(bed)))
    print(("BESTANDEN " if bed else "FEHLER    ") + name + (f" · {info}" if info else ""), flush=True)


# ------------------------------------------------------------ Testumgebung

def aufbau():
    subprocess.run(["pkill", "-f", f"sshd -D -f {W}/"]); shutil.rmtree(W, ignore_errors=True)
    subprocess.run(["userdel", NUTZER], capture_output=True)
    sh("useradd", "-M", "-d", "/", "-s", "/usr/sbin/nologin", NUTZER)
    subprocess.run(["chpasswd"], input=f"{NUTZER}:{PW}", text=True, check=True)
    for r in ("heim", "falsch"):
        os.makedirs(f"{W}/{r}/eigermaker.ch/radar"); os.makedirs(f"{W}/{r}/eigermaker.ch/shop")
        for d in ("index.html", "shop/waechter.txt", "radar/fremd.txt", "radar/r_20261222T0000Z.png"):
            open(f"{W}/{r}/eigermaker.ch/{d}", "w").write("waechter " + d)
        # Ausgangslage wie heute: altes Manifest ohne Pruefsummen, Bild im Hauptordner
        json.dump({"v": T0 - 300, "frames": [{"file": "r_20261222T0000Z.png", "time": "t0", "kind": "radar"}]}, open(f"{W}/{r}/eigermaker.ch/radar/frames.json", "w"))
        sh("chown", "-R", NUTZER, f"{W}/{r}/eigermaker.ch")
    os.makedirs("/run/sshd", exist_ok=True)
    for k in "ab": sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{W}/hk_{k}")
    for name, port, key, root, extra in (("normal", 22021, "a", "heim", ""), ("ohne", 22022, "a", "heim", " -P posix-rename"),
                                         ("falsch", 22023, "a", "falsch", ""), ("andererkey", 22024, "b", "heim", "")):
        open(f"{W}/{name}.conf", "w").write(f"Port {port}\nListenAddress 127.0.0.1\nHostKey {W}/hk_{key}\nPidFile none\nUsePAM no\n"
            f"PasswordAuthentication yes\nMaxStartups 100\nLogLevel VERBOSE\nSubsystem sftp internal-sftp\nChrootDirectory {W}/{root}\nForceCommand internal-sftp{extra}\n")
        dienste.append(subprocess.Popen(["/usr/sbin/sshd", "-D", "-f", f"{W}/{name}.conf", "-E", f"{W}/{name}.log"], stdin=subprocess.DEVNULL))
    class H(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if web["verboten"] and self.path.startswith(web["verboten"]): return self.send_error(403)
            if web["umleiten"]: self.send_response(302); self.send_header("Location", "http://127.0.0.1:22080/index.html"); return self.end_headers()
            super().do_GET()
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 22080), functools.partial(H, directory=f"{W}/heim/eigermaker.ch"))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    threading.Thread(target=zwischenrechner, daemon=True).start(); threading.Thread(target=auflegender_server, daemon=True).start(); time.sleep(1)


def zwischenrechner():
    """Port 22030 -> 22021. Kann nach n Bytes zum Server trennen oder verstummen, verzoegern oder Verbindungen abweisen."""
    s = socket.create_server(("127.0.0.1", 22030))
    def kopiere(von, nach, zaehlt):
        n = 0; frist = time.time
        import queue; q = queue.Queue()
        def sender():
            while True:
                t, d = q.get()
                if d is None: break
                time.sleep(max(0, t - frist()))
                try: nach.sendall(d)
                except OSError: break
            for x in (von, nach):
                try: x.shutdown(socket.SHUT_RDWR)
                except OSError: pass
        threading.Thread(target=sender, daemon=True).start()
        while True:
            try: d = von.recv(4096)
            except OSError: d = b""
            if not d: break
            n += len(d)
            if zaehlt and netz["schneiden"] and n >= netz["schneiden"]:
                q.put((0, d[: len(d) // 2])); break
            if zaehlt and netz["stocken"] and n >= netz["stocken"]:
                time.sleep(3600)
            q.put((frist() + netz["verzoegern"], d))
        q.put((0, None))
    while True:
        a, _ = s.accept()
        if netz["abweisen"] > 0: netz["abweisen"] -= 1; a.close(); continue
        a.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        b = socket.create_connection(("127.0.0.1", 22021)); b.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=kopiere, args=(a, b, True), daemon=True).start(); threading.Thread(target=kopiere, args=(b, a, False), daemon=True).start()


def auflegender_server():
    """Port 22026: richtiger Hostschluessel, legt aber mitten in der Anmeldung auf."""
    s = socket.create_server(("127.0.0.1", 22026)); key = paramiko.Ed25519Key(filename=f"{W}/hk_a")
    while True:
        a, _ = s.accept()
        t = paramiko.Transport(a); t.add_server_key(key)
        class S(paramiko.ServerInterface):
            def check_auth_password(self, u, p, t=t): t.sock.close(); return paramiko.AUTH_FAILED
        try: t.start_server(server=S())
        except Exception: pass


def bau(nr, v, code=None, ordner=None, bilder=12, groesse=30000):
    """Erfundener Bau: je zur Haelfte Radar (gleitend, unveraendert) und Vorhersage (gleiche Zeiten, je Bau neuer Inhalt)."""
    q = ordner or f"{W}/bau{nr}"; shutil.rmtree(q, ignore_errors=True); os.makedirs(q + "/g"); os.makedirs(q + "/fonts"); fr = []; h = bilder // 2
    for i in range(bilder):
        art, z = ("r", nr + i) if i < h else ("f", 90 + i)
        d = random.Random(f"{art}{z}{'' if art == 'r' else nr}").randbytes(groesse)
        n = f"g/{art}_20261222T{z // 12 % 24:02d}{z % 12 * 5:02d}Z_{sha(d)}.png"; open(f"{q}/{n}", "wb").write(d)
        fr.append({"time": f"t{z}", "file": n, "kind": "radar" if art == "r" else "forecast"})
    d = b"hagel%d" % nr; hn = f"g/h_20261222T0000Z_{sha(d)}.png"; open(f"{q}/{hn}", "wb").write(d)
    code = code or f"code{nr:04d}"
    fest = {"places.js": b"orte", ".htaccess": b"# regeln", "fonts/a.ttf": b"schrift", "preview.png": b"vorschau%d" % nr, "index.html": b"seite " + code.encode(), "sw.js": b"sw " + code.encode()}
    for n, d in fest.items(): open(f"{q}/{n}", "wb").write(d)
    json.dump({"v": v, "code": code, "frames": fr, "hail": {"max": 0, "files": {"t0": hn}}, "dateien": {n: sha(d) for n, d in fest.items()}}, open(q + "/frames.json", "w"))
    return q


def umgebung(q, port=22021, key="a", budget=200, pw=PW, eintrag=None, **mehr):
    k = " ".join(open(f"{W}/hk_{key}.pub").read().split()[:2])
    basis = {a: b for a, b in os.environ.items() if a in ("PATH", "HOME", "LANG", "PYTHONPATH", "VIRTUAL_ENV")}
    return {**basis, "FTP_SERVER": "127.0.0.1", "SFTP_PORT": str(port), "FTP_USERNAME": NUTZER, "FTP_PASSWORD": pw, "INCA_SITE": q,
            "SFTP_KNOWN_HOSTS": f"[127.0.0.1]:{port} {k}" if eintrag is None else eintrag.replace("KEY", k), "RADAR_TEST_WEB": "http://127.0.0.1:22080",
            "RADAR_BUDGET": str(budget), "RADAR_PAUSE": "1", "RADAR_BEREINIGEN_AB": "1", **{a: str(b) for a, b in mehr.items()}}


ausgaben = []
def lauf(q, modus="normal", programm=None, **k):
    e = umgebung(q, **k); p0 = programm or ("tests/radar_upload/treiber.py" if "TEST_ABBRUCH" in e else "veroeffentlichen.py")
    t = time.time(); p = subprocess.run([sys.executable, f"{REPO}/{p0}"] + ([modus] if not programm else []), env=e, capture_output=True, text=True)
    a = (p.stdout + p.stderr).strip(); ausgaben.append(a)
    return p.returncode, a, time.time() - t


def pruefe():
    """Liest wie ein Besucher: Manifest lesbar, jedes genannte Bild da und sein Inhalt = Name. Rueckgabe: v oder Fehlertext."""
    try: m = json.load(open(f"{R}/frames.json"))
    except Exception as x: return f"Manifest unlesbar {type(x).__name__}"
    for n in [f["file"] for f in m["frames"]] + list((m.get("hail") or {}).get("files", {}).values()):
        try: d = open(f"{R}/{n}", "rb").read()
        except FileNotFoundError: return "fehlt " + n
        if n.startswith("g/") and sha(d) not in n: return "falscher Inhalt " + n
    return m["v"]


def seite_passt(q):
    m = json.load(open(q + "/frames.json"))
    return all(sha(open(f"{R}/{n}", "rb").read()) == h for n, h in m["dateien"].items())

baum = lambda p: {os.path.relpath(os.path.join(a, x), p): sha(open(os.path.join(a, x), "rb").read()) for a, _, c in os.walk(p) for x in c if not os.path.islink(os.path.join(a, x))}
def kopie(name): shutil.rmtree(f"{W}/k_{name}", ignore_errors=True); shutil.copytree(R, f"{W}/k_{name}", symlinks=True)
def zurueck(name="eins"): shutil.rmtree(R); shutil.copytree(f"{W}/k_{name}", R, symlinks=True); sh("chown", "-hR", NUTZER, R)
def altern(*ordner, s=99999):
    for o in ordner:
        for x in os.listdir(f"{R}/{o}"): os.utime(f"{R}/{o}/{x}", (time.time() - s,) * 2, follow_symlinks=False)
letzte = lambda a: a.splitlines()[-1] if a else ""


# ------------------------------------------------------------ Faelle

def t01():
    rc, a, _ = lauf(b1); ok("01 Erster Lauf ueber dem heutigen Stand; alte Dateien bleiben liegen", rc == 0 and pruefe() == T0 and seite_passt(b1) and os.path.exists(f"{R}/r_20261222T0000Z.png") and os.path.exists(f"{R}/m/{T0 - 300}.json"), a.splitlines()[0]); kopie("eins")
def t02():
    zurueck(); rc, a, _ = lauf(b1); ok("02 Wiederholung ohne Aenderung uebertraegt nichts", rc == 0 and "uebertragen 0 Dateien" in a and pruefe() == T0, a.splitlines()[0])
def abbruch(nr, halb, name):
    n = schlecht = alt = neu = wied = 0
    while True:
        n += 1; zurueck(); rc, a, _ = lauf(b2, TEST_ABBRUCH=n, **({"TEST_HALB": 1} if halb else {})); s = pruefe()
        if rc == 0: n -= 1; break
        alt += s == T0; neu += s == T0 + 300; schlecht += s not in (T0, T0 + 300)
        rc, a, _ = lauf(b2); wied += rc == 0 and pruefe() == T0 + 300 and seite_passt(b2) and not [x for x in baum(R) if x.endswith(".neu")]
    ok(f"{nr} {name}", n > 25 and schlecht == 0 and wied == n, f"{n} Stellen, danach alter Stand {alt}, neuer Stand {neu}, uneinheitlich {schlecht}, Wiederholung gelungen {wied}")
def t03(): abbruch("03", False, "Abbruch vor jedem Schreibschritt")
def t04(): abbruch("04", True, "Abbruch vor jedem Schreibschritt, mit halber Datei")
def t05():
    zurueck(); stop, les = [False], []
    def leser():
        while not stop[0]: les.append(pruefe())
    th = threading.Thread(target=leser); th.start(); gut = sum(lauf(bau(10 + i, T0 + 1000 + i))[0] == 0 for i in range(10)); stop[0] = True; th.join()
    f = [x for x in les if isinstance(x, str)]; ok("05 Leser waehrend 10 Veroeffentlichungen", gut == 10 and not f, f"{len(les)} Lesungen, uneinheitlich {len(f)}, verschiedene Staende {len(set(les))}")
def t06():
    zurueck(); rc, a, _ = lauf(b2, port=22022); ok("06 Server ohne posix-rename: Abbruch, Stand bleibt", rc == 1 and pruefe() == T0 and "UMBENENNEN" in a and "Versuch 2" not in a, letzte(a))
def t07():
    zurueck(); vor, vf = baum(f"{W}/heim"), baum(f"{W}/falsch"); rc, a, _ = lauf(b2, port=22023)
    ok("07 Falsches Anmeldeverzeichnis mit gleichnamigem Ordner", rc == 1 and "ZIEL" in a and baum(f"{W}/falsch") == vf and baum(f"{W}/heim") == vor, letzte(a))
def t08():
    zurueck(); vor = baum(f"{W}/heim"); log = lambda: len(re.findall("assword", open(f"{W}/andererkey.log").read())); v0 = log(); rc, a, _ = lauf(b2, port=22024)
    ok("08 Falscher Hostschluessel: keine Anmeldung versucht", rc == 1 and "HOSTSCHLUESSEL" in a and "Versuch 2" not in a and log() == v0 and baum(f"{W}/heim") == vor, letzte(a))
def t09():
    faelle = {"leer": "", "zwei Zeilen": "[127.0.0.1]:22021 KEY\n[127.0.0.1]:22021 KEY", "falscher Port": "[127.0.0.1]:22 KEY", "ohne Port": "127.0.0.1 KEY", "anderer Host": "[127.0.0.2]:22021 KEY", "falscher Typ": "[127.0.0.1]:22021 ssh-rsa AAAA", "kaputter Schluessel": "[127.0.0.1]:22021 ssh-ed25519 AAAA", "Stern": "* KEY"}
    n0 = open(f"{W}/normal.log").read().count("Connection from"); schlecht = [k for k, x in faelle.items() if (r := lauf(b2, eintrag=x))[0] != 1 or "HOSTEINTRAG" not in r[1]]
    ok("09 Unpassender Hosteintrag: gar keine Verbindung", not schlecht and open(f"{W}/normal.log").read().count("Connection from") == n0, f"{len(faelle)} Formen, durchgelassen {schlecht}")
def t10():
    zurueck(); rc, a, _ = lauf(b2, port=22099); rc2, a2, _ = lauf(b2, FTP_SERVER="gibt-es-nicht.invalid", eintrag="[gibt-es-nicht.invalid]:22021 KEY")
    ok("10 Port zu bzw. Name unbekannt: mehrere Versuche, dann Schluss", rc == rc2 == 1 and "NETZ" in a and "Versuch 4" in a and "DNS" in a2 and pruefe() == T0, letzte(a) + " | " + letzte(a2))
def t11():
    zurueck(); opfer = [x for x in sorted(os.listdir(b2 + "/g")) if x.startswith("f_")][0]; open(f"{R}/g/{opfer}", "wb").write(b"\0" * 30000); sh("chown", NUTZER, f"{R}/g/{opfer}")
    rc, a, _ = lauf(b2); ok("11 Gleich grosse, beschaedigte Datei wird ersetzt", rc == 0 and pruefe() == T0 + 300)
def t12():
    zurueck(); lauf(b2); rc, a, _ = lauf(b1); ok("12 Aelterer Bau nach neuerem", rc == 1 and "AELTER" in a and pruefe() == T0 + 300, letzte(a))
def t13():
    s = socket.create_server(("127.0.0.1", 22025)); h = []; threading.Thread(target=lambda: [h.append(s.accept()) for _ in range(50)], daemon=True).start()
    rc, a, d = lauf(b2, port=22025, budget=30); s.close(); ok("13 Schweigender Server: Budget 30 s eingehalten", rc == 1 and d <= 37 and "SSH" in a, f"{d:.1f} s; {letzte(a)}")
def ablage():
    zurueck(); lauf(b2); lauf(b3); altern("g", "m"); open(f"{R}/g/fremd.png", "w").write("x"); os.symlink("/eigermaker.ch/shop", f"{R}/g/verweis")
    os.symlink("/eigermaker.ch/shop/waechter.txt", f"{R}/g/r_20261222T0000Z_{'0' * 64}.png"); altern("g")
def t14():
    ablage(); v = baum(R); rc, a, _ = lauf(b3); n = baum(R); ok("14 Ohne Freigabe nur Trockenlauf", rc == 0 and set(v) == set(n) and "Trockenlauf" in a, letzte(a)); kopie("ablage")
def t15():
    ablage(); v = set(os.listdir(R + "/g")); fr = {f["file"][2:] for f in json.load(open(b3 + "/frames.json"))["frames"]}; rc, a, _ = lauf(b3, RADAR_LOESCHEN="ja"); n = set(os.listdir(R + "/g"))
    ok("15 Bereinigung: nur eigene, abgelaufene Bilder; Links und Fremdes bleiben", rc == 0 and pruefe() == T0 + 600 and n - fr - {x for x in n if x.startswith("h_")} == {"fremd.png", "verweis", f"r_20261222T0000Z_{'0' * 64}.png"} and len(n) < len(v), f"{len(v)} -> {len(n)}; {letzte(a)}")
def t16():
    n = schlecht = 0; ablage(); kopie("ablage"); erste = None
    for k in range(1, 60):
        zurueck("ablage"); rc, a, _ = lauf(b3, RADAR_LOESCHEN="ja", TEST_ABBRUCH=k); schlecht += pruefe() != T0 + 600; n += "Ablage:" in a and rc == 3
        if rc == 0: break
    ok("16 Abbruch an jeder Loeschstelle", rc == 0 and n > 10 and schlecht == 0, f"{n} Stellen, uneinheitlich {schlecht}")
def t17():
    zurueck(); vor = baum(f"{W}/heim"); rc, a, _ = lauf(b2, pw="falsch"); ok("17 Falsches Passwort: genau ein Versuch, nichts veraendert", rc == 1 and "ANMELDUNG" in a and "Versuch 2" not in a and baum(f"{W}/heim") == vor, letzte(a))
def t18():
    zurueck(); lauf(b2); lauf(b3); altern("g", "m"); m2 = f"{R}/m/{T0 + 300}.json"; os.utime(m2); g = {x[2:] for x in map(lambda f: f["file"], json.load(open(b2 + "/frames.json"))["frames"])}
    rc, a, _ = lauf(b3, RADAR_LOESCHEN="ja"); da = set(os.listdir(R + "/g")); teil1 = rc == 0 and g <= da
    altern("g"); open(m2, "w").write("{kaputt"); os.remove(f"{R}/m/{T0}.json") if os.path.exists(f"{R}/m/{T0}.json") else 0; v = set(os.listdir(R + "/g")); rc, a, _ = lauf(bau(4, T0 + 900), RADAR_LOESCHEN="ja")
    ok("18 Bilder eines noch aufgehobenen Manifests bleiben; unlesbares Manifest: nichts geloescht", teil1 and rc == 0 and v <= set(os.listdir(R + "/g")) and "ausgelassen (JSONDecodeError)" in a, letzte(a))
def t19():
    zurueck(); k = dict(port=22030); netz["schneiden"] = None; gesamt = 200000; werte = [3000 + i * gesamt // 60 for i in range(60)]; schlecht = alt = neu = wied = fehl = 0; arten = set()
    for x in werte:
        zurueck(); netz["schneiden"] = x; rc, a, _ = lauf(b2, budget=61, RADAR_PAUSE=0, **k); s = pruefe(); netz["schneiden"] = None
        schlecht += s not in (T0, T0 + 300); alt += s == T0; neu += s == T0 + 300; arten |= set(re.findall(r": ([A-Z]+) -", a)); fehl += rc != 0
        rc, a, _ = lauf(b2, **k); wied += rc == 0 and pruefe() == T0 + 300 and seite_passt(b2)
    ok("19 Verbindung reisst mitten in der Uebertragung ab", schlecht == 0 and wied == len(werte) and arten <= {"UEBERTRAGUNG", "SSH"} and arten, f"{len(werte)} Stellen (je Verbindung nach n Bytes); Lauf trotzdem gelungen {len(werte) - fehl}, danach alter Stand {alt}, neuer Stand {neu}, uneinheitlich {schlecht}, Wiederholung gelungen {wied}, Kategorien {sorted(arten)}")
def t20():
    dauer = []; schlecht = 0
    for x in (2000, 60000, 120000, 190000):
        zurueck(); netz["stocken"] = x; rc, a, d = lauf(b2, port=22030, budget=30); netz["stocken"] = None; dauer.append(round(d, 1)); s = pruefe(); schlecht += (rc, s) not in ((1, T0), (0, T0 + 300))   # spaet verstummt: der zweite Versuch darf gelingen
    ok("20 Server verstummt mitten in der Arbeit: Budget 30 s eingehalten", schlecht == 0 and max(dauer) <= 37, f"Dauer {dauer} s")
def t21():
    z = random.Random(5); schlecht = getoetet = 0; stellen = 60; zurueck(); _, _, voll = lauf(b2)
    for _ in range(stellen):
        zurueck(); p = subprocess.Popen([sys.executable, f"{REPO}/veroeffentlichen.py"], env=umgebung(b2), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(z.uniform(0.25, voll)); getoetet += p.poll() is None; p.kill(); p.wait(); schlecht += pruefe() not in (T0, T0 + 300)
        rc, _, _ = lauf(b2); schlecht += rc != 0 or pruefe() != T0 + 300 or not seite_passt(b2)
    ok("21 Programm zu zufaelligen Zeiten abgeschossen", schlecht == 0 and getoetet > stellen // 3, f"{getoetet} von {stellen} mitten im Lauf, uneinheitlich {schlecht}")
def t22():
    gut = 0
    for d in ("g", "m", "fonts"):
        zurueck(); shutil.rmtree(f"{R}/{d}"); os.symlink("/eigermaker.ch/shop", f"{R}/{d}"); vor = baum(f"{W}/heim/eigermaker.ch/shop"); rc, a, _ = lauf(b2); gut += rc == 1 and "ZIEL" in a and baum(f"{W}/heim/eigermaker.ch/shop") == vor
    ok("22 g/, m/ oder fonts/ ist ein Link auf einen anderen Ordner: abgelehnt", gut == 3, f"{gut} von 3")
def t23():
    zurueck(); rc, a, _ = lauf(b2, port=22026); ok("23 Server legt bei der Anmeldung auf: als SSH gemeldet und wiederholt", rc == 1 and "SSH" in a and "ANMELDUNG" not in a and "Versuch 4" in a and pruefe() == T0, letzte(a))
def t24():
    zurueck(); ziel = f"{W}/heim/eigermaker.ch/shop/waechter.txt"
    for d in ("", "g/", "m/"): os.symlink("/eigermaker.ch/shop/waechter.txt", f"{R}/{d}radar-upload.neu")
    rc, a, _ = lauf(b2); ok("24 Zwischenname ist ein Link auf eine fremde Datei: Fremdes bleibt heil", rc == 0 and open(ziel).read() == "waechter shop/waechter.txt" and pruefe() == T0 + 300)
def t25():
    zurueck(); neu = bau(5, T0 + 300, code="codeNEU1"); alt = bau(6, T0 + 600, code="code0001"); n = 0
    while open(f"{R}/index.html").read() != "seite codeNEU1": n += 1; zurueck(); lauf(neu, TEST_ABBRUCH=n); assert n < 80
    zwischen = pruefe(); rc, a, _ = lauf(alt); ok("25 Abbruch nach neuer Seite, dann Bau mit altem Code: Seite stimmt wieder", zwischen == T0 and rc == 0 and seite_passt(alt) and pruefe() == T0 + 600)
def t26():
    gut = 0
    for x in ("{halb", "[]", "", '{"v":"x","frames":[]}', '{"frames":[{}]}'):
        zurueck(); open(f"{R}/frames.json", "w").write(x); rc, a, _ = lauf(b2); gut += rc == 0 and pruefe() == T0 + 300
    ok("26 Manifest auf dem Server unlesbar: wird repariert statt fuer immer blockiert", gut == 5, f"{gut} von 5")
def t27():
    gut = []
    for art, wert, muster in (("verboten", "/radar/g/", "WEB"), ("verboten", "/", "WEB"), ("umleiten", True, "WEB")):
        zurueck(); web[art] = wert; rc, a, _ = lauf(b2); gut.append(rc == 1 and muster in a and pruefe() == T0); web.update(verboten=None, umleiten=False)
    ok("27 Webseite sperrt g/, sperrt alles oder leitet um: nicht umgeschaltet", all(gut), f"{sum(gut)} von 3")
def t28():
    zurueck(); lauf(b2); lauf(b3); rc, a, _ = lauf(b3, "zurueck"); s1 = pruefe(); offen = json.load(open(f"{R}/frames.json"))["code"] == "code0003"; rc2, _, _ = lauf(b3); s2 = pruefe()
    nur2 = [f["file"] for f in json.load(open(b2 + "/frames.json"))["frames"] if f["file"].startswith("g/f_")][0]; open(f"{R}/{nur2}", "wb").write(b"x"); sh("chown", NUTZER, f"{R}/{nur2}")
    rc3, _, _ = lauf(b3, "zurueck"); s3 = pruefe(); rc4, _, _ = lauf(b3)
    ok("28 Zurueck auf vorherigen Stand, danach wieder normal; beschaedigter Stand wird uebersprungen", (rc, rc2, rc3, rc4) == (0,) * 4 and (s1, s2, s3) == (T0 + 300, T0 + 600, T0) and offen and pruefe() == T0 + 600 and seite_passt(b3), f"Staende {[x - T0 for x in (s1, s2, s3)]}")
def t29():
    zurueck(); vor = baum(f"{W}/heim"); rc, a, _ = lauf(b2, "probe"); sauber = baum(f"{W}/heim") == vor and not os.path.exists(f"{W}/heim/eigermaker.ch/radar-probe")
    rc2, a2, _ = lauf(b2, "probe", port=22022); sauber2 = baum(f"{W}/heim") == vor and not os.path.exists(f"{W}/heim/eigermaker.ch/radar-probe")
    rc3, a3, _ = lauf(b2, "probe", port=22023); ok("29 Probe: radar unveraendert, nichts bleibt liegen, fehlendes posix-rename und falscher Ordner erkannt", rc == 0 and sauber and rc2 == 1 and "UMBENENNEN" in a2 and sauber2 and rc3 == 1 and "ZIEL" in a3, a.replace("\n", " | "))
RF = "rueckfall/rueckfall_hochladen.py"
def t30():
    zurueck(); vor = set(baum(f"{W}/heim")); rc, a, _ = lauf(b2, programm=RF, RADAR_PAUSE=0); s = pruefe(); teil = rc == 0 and s == T0 + 300 and seite_passt(b2) and vor <= set(baum(f"{W}/heim"))
    rc2, a2, _ = lauf(b3); ok("30 Rueckfallfassung veroeffentlicht, loescht nichts; Hauptprogramm macht danach normal weiter", teil and rc2 == 0 and pruefe() == T0 + 600 and seite_passt(b3), letzte(a))
def t31():
    zurueck(); vor = baum(f"{W}/heim"); log = lambda: len(re.findall("assword", open(f"{W}/andererkey.log").read())); v0 = log(); rc, a, _ = lauf(b2, port=22024, programm=RF, RADAR_PAUSE=0); rc2, _, _ = lauf(b2, eintrag="", programm=RF, RADAR_PAUSE=0); rc3, _, _ = lauf(b2, port=22022, programm=RF, RADAR_PAUSE=0)
    ok("31 Rueckfallfassung: falscher oder fehlender Hostschluessel und fehlendes posix-rename werden abgelehnt", (rc, rc2, rc3) == (1, 1, 1) and log() == v0 and pruefe() == T0)
def t32():
    z = random.Random(6); schlecht = getoetet = 0; zurueck(); _, _, voll = lauf(b2, programm=RF)
    for _ in range(25):
        zurueck(); p = subprocess.Popen([sys.executable, f"{REPO}/{RF}"], env=umgebung(b2), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(z.uniform(0.1, voll)); getoetet += p.poll() is None
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        p.wait(); time.sleep(0.05); schlecht += pruefe() not in (T0, T0 + 300)
    ok("32 Rueckfallfassung zu zufaelligen Zeiten abgeschossen", schlecht == 0 and getoetet > 8, f"{getoetet} von 25 mitten im Lauf, uneinheitlich {schlecht}")
def t33():
    zurueck(); n0 = open(f"{W}/normal.log").read().count("Connection from"); schlecht = []
    def fall(name, tun):
        q = bau(7, T0 + 700); tun(q); rc, a, _ = lauf(q)
        if rc != 1 or "BAU" not in a: schlecht.append(name)
    g = lambda q: f"{q}/g/" + sorted(os.listdir(q + "/g"))[0]
    fall("Bild fehlt", lambda q: os.remove(g(q))); fall("Bild veraendert", lambda q: open(g(q), "ab").write(b"x")); fall("fremde Datei", lambda q: open(q + "/fremd", "w").write("x"))
    fall("feste Datei veraendert", lambda q: open(q + "/index.html", "a").write("x")); fall("kein Manifest", lambda q: os.remove(q + "/frames.json")); fall("Name mit Pfad", lambda q: open(q + "/frames.json", "w").write(open(q + "/frames.json").read().replace("places.js", "../places.js")))
    ok("33 Unvollstaendiger Bau: gar keine Verbindung", not schlecht and open(f"{W}/normal.log").read().count("Connection from") == n0, f"6 Formen, durchgelassen {schlecht}")
def t34():
    zurueck(); netz["abweisen"] = 2; rc, a, _ = lauf(b2, port=22030); netz["abweisen"] = 0; ok("34 Server weist zweimal ab, dann nicht mehr: dritter Versuch gelingt", rc == 0 and "Versuch 2" in a and pruefe() == T0 + 300 and "::error::" not in a, a.replace("\n", " | "))
def t35():
    funde = []
    for prog in ("veroeffentlichen.py", RF):
        zurueck(); p = subprocess.Popen([sys.executable, f"{REPO}/{prog}"], env=umgebung(b2), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        n = 0
        while p.poll() is None:
            for d in os.listdir("/proc"):
                if d.isdigit():
                    try: z = open(f"/proc/{d}/cmdline", "rb").read()
                    except OSError: continue
                    n += 1
                    if PW.encode() in z or b"Te$t" in z: funde.append(prog)
    ok("35 Passwort in keinem Prozessargument", not funde and n > 100, f"{n} Prozesszeilen gelesen")
def t36():
    zurueck(); os.chmod(R, 0o555); rc, a, _ = lauf(b2); os.chmod(R, 0o755); ok("36 Server verweigert das Schreiben: SERVER, ein Versuch, Stand bleibt", rc == 1 and "SERVER" in a and "Versuch 2" not in a and pruefe() == T0, letzte(a))
def t37():
    """Messung, keine Abnahme: 90 Bilder zu 40 kB bei 100 ms Umlaufzeit."""
    zurueck(); netz["verzoegern"] = 0.05; x, y = bau(8, T0 + 2000, bilder=90, groesse=40000), bau(9, T0 + 2300, bilder=90, groesse=40000); r1, a1, _ = lauf(x, port=22030, budget=420); r2, a2, _ = lauf(y, port=22030, budget=420); netz["verzoegern"] = 0.0
    ok("37 Zeitbedarf bei 100 ms Umlaufzeit", r1 == r2 == 0 and pruefe() == T0 + 2300, a1.splitlines()[0] + " | " + a2.splitlines()[0])
def t39():
    """Zwei echte Bauten nacheinander, 100 ms Umlaufzeit (Messung). ECHTE_BAUTEN=ordner1,ordner2"""
    o = [x for x in os.environ.get("ECHTE_BAUTEN", "").split(",") if x]
    if not o: print("NICHT AUSGEFUEHRT 39 Echte Bauten: keine angegeben"); return
    zurueck(); netz["verzoegern"] = 0.05; e = [lauf(q, port=22030, budget=420) for q in o]; netz["verzoegern"] = 0.0
    ok("39 Echte Bauten nacheinander bei 100 ms Umlaufzeit", all(x[0] == 0 for x in e) and pruefe() == json.load(open(o[-1] + "/frames.json"))["v"] and seite_passt(o[-1]), " | ".join(x[1].splitlines()[0] for x in e))
def t38():
    platte = f"{W}/platte.img"; zurueck(); sh("truncate", "-s", "3M", platte); sh("mkfs.ext4", "-q", "-O", "^has_journal", platte); g = f"{R}/g"
    if subprocess.run(["mount", "-o", "loop", platte, g], capture_output=True).returncode: print("NICHT AUSGEFUEHRT 38 Speicher voll (kein loop-Geraet)"); return
    try:
        for x in os.listdir(f"{W}/k_eins/g"): shutil.copy(f"{W}/k_eins/g/{x}", g)
        open(f"{g}/fuell", "wb").write(b"0" * (shutil.disk_usage(g).free - 60000)); sh("chown", "-R", NUTZER, g); rc, a, _ = lauf(b2, budget=61); s = pruefe()
    finally: subprocess.run(["umount", g])
    ok("38 Speicher auf dem Server voll: Stand bleibt", rc == 1 and s == T0, letzte(a))


if __name__ == "__main__":
    nur = set(sys.argv[1:]); aufbau(); b1, b2, b3 = bau(1, T0), bau(2, T0 + 300), bau(3, T0 + 600); wf = baum(f"{W}/heim"); wf.pop("eigermaker.ch/radar/frames.json")
    try:
        for name, f in sorted(x for x in globals().items() if re.fullmatch(r"t\d\d", x[0])):
            if name == "t01" or not nur or name[1:] in nur:
                try: f()
                except Exception as x: ok(f"{name[1:]} Testfehler", False, repr(x))
        jetzt = baum(f"{W}/heim"); ok("98 Alle Waechterdateien ausserhalb und im Ordner radar unveraendert", all(jetzt.get(k) == x for k, x in wf.items()), f"{len(wf)} Dateien")
        ok("99 Passwort in keiner Ausgabe", not [a for a in ausgaben if PW in a or PW[:6] in a or "Traceback" in a], f"{len(ausgaben)} Ausgaben geprueft")
    finally:
        for d in dienste: d.terminate()
    print(f"\n{sum(b for _, b in erg)} von {len(erg)} bestanden"); sys.stdout.flush(); os._exit(0 if all(b for _, b in erg) else 1)
