#!/usr/bin/env python3
"""
veroeffentlichen.py - laedt ./site/ per SFTP auf den Webserver und schaltet erst am Schluss um.

Grundsaetze:
  * Bilder heissen nach ihrem Inhalt (g/<Art>_<Zeit>_<SHA-256>.png) und werden nie ueberschrieben.
  * frames.json (das Manifest) nennt alle Bilder. Es wird zuletzt und in EINEM Schritt ersetzt (posix-rename).
    Bricht der Lauf vorher ab, bleibt der bisherige Stand vollstaendig stehen.
  * Es gibt keinen Befehl, der Ordner spiegelt oder loescht. Die Bereinigung loescht nur einzelne, eigene,
    abgelaufene Dateien und ist ab Werk ein Trockenlauf.
  * Ausgegeben wird nur eine Fehlerkategorie, nie eine Meldung der Bibliothek (das Protokoll ist oeffentlich).

Aufruf:  python veroeffentlichen.py            veroeffentlichen
         python veroeffentlichen.py probe      Verbindung und Server pruefen, nur im Testordner radar-probe
         python veroeffentlichen.py zurueck    das vorherige Manifest wieder einsetzen
Umgebung: FTP_SERVER, FTP_USERNAME, FTP_PASSWORD, SFTP_PORT (leer = 2121), SFTP_KNOWN_HOSTS (genau eine Zeile),
          RADAR_LOESCHEN ("ja" = Bereinigung loescht wirklich). Beschreibung: docs/HOCHLADEN.md
"""
import base64, hashlib, io, json, logging, os, re, secrets, socket, stat, sys, threading, time
import urllib.error, urllib.request
import paramiko

logging.getLogger("paramiko").setLevel(logging.CRITICAL + 1)

E = os.environ
HAUPTORDNER = "eigermaker.ch"                                     # relativ zum Anmeldeverzeichnis
WEB = E.get("RADAR_TEST_WEB", "https://eigermaker.ch")            # RADAR_TEST_WEB nur fuer Tests auf 127.0.0.1
QUELLE = E.get("INCA_SITE", "site")
BUDGET = float(E.get("RADAR_BUDGET", "420"))                      # Sekunden fuer alles zusammen
KARENZ = float(E.get("RADAR_KARENZ", str(6 * 3600)))              # so lange bleiben abgeloeste Bilder liegen
PAUSE = float(E.get("RADAR_PAUSE", "30"))                         # Pause vor Versuch 2; danach 2x, 3x
BEREINIGEN_AB = int(E.get("RADAR_BEREINIGEN_AB", "100"))          # vorher lohnt sich das Lesen der Manifeste nicht
SCHRITT = 20.0                                                    # hoechstens so lange auf eine Antwort warten
HOECHSTENS_LOESCHEN = 200
NEU = "radar-upload.neu"                                          # Zwischenname; je Ordner nur einer, sammelt sich nie an

BILD = re.compile(r"g/[rfh]_\d{8}T\d{4}Z_([0-9a-f]{64})\.png")
MANIFEST = re.compile(r"(\d{10})\.json")
FEST = re.compile(r"(?:fonts/)?[A-Za-z0-9_.-]*[A-Za-z0-9]")
FRIST = time.monotonic() + BUDGET


class Abbruch(Exception):
    def __init__(self, kategorie, text, wiederholen=False):
        super().__init__(f"{kategorie} - {text}")
        self.wiederholen = wiederholen


def rest(reserve=0.0):
    """Verbleibende Sekunden, immer groesser als 0. Sonst sauberer Abbruch statt Zeitlimit 0."""
    r = FRIST - time.monotonic() - reserve
    if r <= 0:
        raise Abbruch("ZEIT", "Zeitbudget ausgeschoepft")
    return r


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- Bau pruefen (ohne Netz)

def verweise(m):
    """Alle Bilder, die ein Manifest nennt."""
    return {f["file"] for f in m["frames"]} | set((m.get("hail") or {}).get("files", {}).values())


def bau_laden():
    """Liest ./site/ vollstaendig ein und prueft es gegen das eigene Manifest, bevor etwas uebertragen wird."""
    try:
        roh = open(os.path.join(QUELLE, "frames.json"), "rb").read()
        m = json.loads(roh)
        bilder = {n: open(os.path.join(QUELLE, n), "rb").read() for n in verweise(m)}
        feste = {n: open(os.path.join(QUELLE, n), "rb").read() for n in m["dateien"]}
        da = {os.path.relpath(os.path.join(o, d), QUELLE).replace(os.sep, "/") for o, _, ds in os.walk(QUELLE) for d in ds}
        gut = (isinstance(m["v"], int) and MANIFEST.fullmatch(f"{m['v']}.json") and m["frames"]
               and all(BILD.fullmatch(n) and BILD.fullmatch(n).group(1) == sha(d) for n, d in bilder.items())
               and all(FEST.fullmatch(n) and sha(d) == m["dateien"][n] for n, d in feste.items())
               and "index.html" in feste and da == {"frames.json"} | set(bilder) | set(feste))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        gut = False
    if not gut:
        raise Abbruch("BAU", "site/ ist unvollstaendig oder passt nicht zum Manifest")
    return m, roh, bilder, feste


# ---------------------------------------------------------------- Verbindung

def hosteintrag(host, port):
    """Genau ein Eintrag, genau passend zu Host, Port und Typ. Sonst wird gar nicht erst verbunden."""
    name = host if port == 22 else f"[{host}]:{port}"
    zeilen = [z.split() for z in E.get("SFTP_KNOWN_HOSTS", "").splitlines() if z.strip()]
    if len(zeilen) != 1 or len(zeilen[0]) < 3 or zeilen[0][:2] != [name, "ssh-ed25519"]:
        raise Abbruch("HOSTEINTRAG", "SFTP_KNOWN_HOSTS fehlt oder passt nicht zu Host, Port und Typ")
    try:
        return paramiko.Ed25519Key(data=base64.b64decode(zeilen[0][2], validate=True))
    except Exception:
        raise Abbruch("HOSTEINTRAG", "Schluessel in SFTP_KNOWN_HOSTS nicht lesbar")


def verbinden():
    """Eine Verbindung, eine Anmeldung. Das Passwort geht erst nach bestaetigtem Hostschluessel hinaus."""
    host = E.get("FTP_SERVER", "").strip()
    try:
        port = int(E.get("SFTP_PORT", "").strip() or 2121)
    except ValueError:
        raise Abbruch("HOSTEINTRAG", "SFTP_PORT ist keine Zahl")
    soll = hosteintrag(host, port)
    try:
        s = socket.create_connection((host, port), timeout=min(SCHRITT, rest()))
    except socket.gaierror:
        raise Abbruch("DNS", "Servername nicht aufloesbar", True)
    except OSError:
        raise Abbruch("NETZ", "Verbindung kommt nicht zustande", True)
    t = None
    waechter = threading.Timer(min(3 * SCHRITT, rest()), lambda: t.close() if t else s.close())   # deckt Wartestellen
    waechter.daemon = True                                                                        # ohne eigene Grenze ab
    waechter.start()
    try:
        t = paramiko.Transport(s)
        t.banner_timeout = t.handshake_timeout = t.auth_timeout = t.channel_timeout = min(SCHRITT, rest())
        t.get_security_options().key_types = ("ssh-ed25519",)
        t.start_client(timeout=min(SCHRITT, rest()))
        if t.get_remote_server_key() != soll:
            raise Abbruch("HOSTSCHLUESSEL", "weicht ab, keine Anmeldung")
        try:
            t.auth_password(E.get("FTP_USERNAME", ""), E.get("FTP_PASSWORD", ""))
        except paramiko.AuthenticationException as e:
            # Die Bibliothek meldet auch «Server legt auf» und «keine Antwort» als Anmeldefehler. Eine echte
            # Ablehnung laesst die Verbindung stehen; alles andere darf wiederholt werden.
            if t.is_active() and "timeout" not in str(e).lower():
                raise Abbruch("ANMELDUNG", "vom Server abgelehnt")
            raise Abbruch("SSH", "Verbindung bei der Anmeldung abgebrochen", True)
        c = paramiko.SFTPClient.from_transport(t)
        c.get_channel().settimeout(SCHRITT)
        return t, c
    except Abbruch:
        t.close()
        raise
    except paramiko.ssh_exception.IncompatiblePeer:
        t.close()
        raise Abbruch("HOSTSCHLUESSEL", "Server bietet keinen passenden Schluessel an")
    except Exception:
        (t or s).close()
        raise Abbruch("SSH", "Verbindung vor oder bei der Anmeldung abgebrochen", True)
    finally:
        waechter.cancel()


# ---------------------------------------------------------------- Dateien auf dem Server

def schreibend(c, befehl, *a):
    """Jeder Eingriff auf dem Server laeuft hier durch: erst Restzeit pruefen, dann ausfuehren."""
    c.get_channel().settimeout(min(SCHRITT, rest()))
    return getattr(c, befehl)(*a)


def lesen(c, pfad):
    c.get_channel().settimeout(min(SCHRITT, rest()))
    try:
        with c.open(pfad, "rb") as f:
            f.prefetch(f.stat().st_size, 64)
            return f.read()
    except FileNotFoundError:
        return None


def ersetzen(c, daten, ordner, name):
    """Hochladen unter dem Zwischennamen, ganz zuruecklesen, dann in einem Schritt umbenennen.
    Kann der Server das nicht, wird abgebrochen. Es gibt bewusst keinen Ersatzweg mit direktem Ueberschreiben."""
    schreibend(c, "putfo", io.BytesIO(daten), f"{ordner}/{NEU}", 0, None, False)
    if sha(lesen(c, f"{ordner}/{NEU}") or b"") != sha(daten):
        raise Abbruch("INHALT", "Zurueckgelesenes weicht ab", True)
    try:
        schreibend(c, "posix_rename", f"{ordner}/{NEU}", f"{ordner}/{name}")
    except (TimeoutError, ConnectionError):
        raise
    except OSError:
        if not c.get_channel().get_transport().is_active() or c.get_channel().closed:
            raise
        raise Abbruch("UMBENENNEN", "posix-rename nicht moeglich, bisheriger Stand bleibt")


def ordner_sichern(c, basis, name):
    """Unterordner anlegen, falls er fehlt. Ein Link auf einen anderen Ort wird nicht akzeptiert."""
    p = f"{basis}/{name}"
    try:
        a = c.lstat(p)
    except FileNotFoundError:
        schreibend(c, "mkdir", p)
        a = c.lstat(p)
    if not stat.S_ISDIR(a.st_mode) or c.normalize(p) != p:
        raise Abbruch("ZIEL", "Unterordner ist ein Link oder kein Ordner")


def liste(c, ordner):
    c.get_channel().settimeout(min(SCHRITT, rest()))
    return {a.filename: a for a in c.listdir_attr(ordner)}


def aufraeumen_zwischenname(c, ordner, da):
    if NEU in da:                                                 # Rest eines abgebrochenen Laufs
        schreibend(c, "remove", f"{ordner}/{NEU}")


# ---------------------------------------------------------------- Nachweis ueber die Webadresse

class _KeineUmleitung(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def web_lesen(pfad, hoechstens):
    """Rueckgabe: Inhalt, oder None bei «gibt es nicht». Alles andere ist ein (wiederholbarer) Webfehler."""
    o = urllib.request.build_opener(urllib.request.ProxyHandler({}), _KeineUmleitung())
    try:
        with o.open(f"{WEB}/{pfad}", timeout=min(15, rest())) as r:
            return r.read(hoechstens)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return None
        raise Abbruch("WEB", f"Webseite antwortet mit {e.code}", True)
    except Abbruch:
        raise
    except Exception:
        raise Abbruch("WEB", "Webseite nicht erreichbar", True)


def ziel_nachweisen(c, name):
    """Der SFTP-Ordner ist nur dann der richtige, wenn eine Zufallsdatei daraus ueber die Webadresse sichtbar ist."""
    try:
        basis = c.normalize(f"{HAUPTORDNER}/{name}")
        if not stat.S_ISDIR(c.stat(basis).st_mode):
            raise FileNotFoundError
    except FileNotFoundError:
        raise Abbruch("ZIEL", "Ordner nicht gefunden, nichts veroeffentlicht")
    datei, wert = f"zielnachweis-{secrets.token_hex(8)}.txt", secrets.token_hex(16).encode()
    schreibend(c, "putfo", io.BytesIO(wert), f"{basis}/{datei}", 0, None, False)
    try:
        gelesen = web_lesen(f"{name}/{datei}", 64)
    finally:
        schreibend(c, "remove", f"{basis}/{datei}")
    if gelesen != wert:
        raise Abbruch("ZIEL", "Ordner ist nicht der Ordner der Webseite, nichts veroeffentlicht")
    return basis


# ---------------------------------------------------------------- Veroeffentlichen

def manifest_lesen(c, pfad):
    """(Rohdaten, Manifest) oder (None, None), wenn es fehlt oder unlesbar ist."""
    roh = lesen(c, pfad)
    try:
        m = json.loads(roh)
        verweise(m), int(m["v"])
        return roh, m
    except (TypeError, ValueError, KeyError, AttributeError):
        return None, None


geprueft = set()                                                  # in diesem Programmlauf zurueckgelesene Bilder


def veroeffentlichen(c, neu, roh, bilder, feste):
    basis = ziel_nachweisen(c, "radar")
    da = liste(c, basis)
    alt_roh, alt = manifest_lesen(c, f"{basis}/frames.json")
    if alt and alt["v"] > neu["v"]:
        raise Abbruch("AELTER", "auf dem Server liegt ein neuerer Stand")
    ordner = ["g", "m"] + (["fonts"] if any(n.startswith("fonts/") for n in feste) else [])
    for d in ordner:
        ordner_sichern(c, basis, d)
    inhalt = {"": da, **{d: liste(c, f"{basis}/{d}") for d in ordner}}
    for d, eintraege in inhalt.items():
        aufraeumen_zwischenname(c, f"{basis}/{d}".rstrip("/"), eintraege)

    def eintrag(n):
        d, _, kurz = n.rpartition("/")
        a = inhalt[d].get(kurz)
        return a if a and stat.S_ISREG(a.st_mode) else None

    # 1. Bilder. Was das geltende Manifest dieses Verfahrens nennt, wurde beim Hochladen schon zurueckgelesen.
    bekannt = geprueft | (verweise(alt) if alt and "dateien" in alt else set())
    anzahl = menge = 0
    for n in sorted(bilder):
        a = eintrag(n)
        if a and a.st_size == len(bilder[n]) and (n in bekannt or sha(lesen(c, f"{basis}/{n}") or b"") == sha(bilder[n])):
            geprueft.add(n)
            continue
        ersetzen(c, bilder[n], f"{basis}/g", n[2:])
        geprueft.add(n)
        anzahl += 1
        menge += len(bilder[n])

    # 2. Feste Dateien, nur geaenderte. index.html und sw.js am Schluss, aber VOR dem Manifest: Die laufende App
    #    laedt sich neu, sobald das Manifest eine andere Codeversion nennt, und versucht das nur einmal.
    #    Der alten Pruefsumme wird nur geglaubt, wenn die Datei seit dem letzten Umschalten nicht veraendert wurde
    #    (ein frueherer Lauf kann nach dem Ersetzen einer Datei und vor dem Umschalten abgebrochen sein).
    schalt = da["frames.json"].st_mtime if "frames.json" in da else 0
    for n in sorted(feste, key=lambda n: (n in ("index.html", "sw.js"), n)):
        a, h = eintrag(n), neu["dateien"][n]
        if a and a.st_size == len(feste[n]):
            if alt and a.st_mtime <= schalt and alt.get("dateien", {}).get(n) == h:
                continue
            if sha(lesen(c, f"{basis}/{n}") or b"") == h:
                continue
        d, _, kurz = n.rpartition("/")
        ersetzen(c, feste[n], f"{basis}/{d}".rstrip("/"), kurz)
        anzahl += 1
        menge += len(feste[n])

    # 3. Letzte Kontrolle vor dem Umschalten: alle Bilder da, und g/ ist ueber die Webadresse lesbar.
    jetzt = liste(c, f"{basis}/g")
    if any(n[2:] not in jetzt or jetzt[n[2:]].st_size != len(bilder[n]) for n in bilder):
        raise Abbruch("INHALT", "Bilder fehlen vor dem Umschalten", True)
    probe = neu["frames"][-1]["file"]
    if web_lesen(f"radar/{probe}", len(bilder[probe]) + 1) != bilder[probe]:
        raise Abbruch("ZIEL", "Bild ist ueber die Webadresse nicht lesbar, nicht umgeschaltet")

    # 4. Bisheriges Manifest aufheben (Karenz und Rueckfall), dann umschalten.
    if alt and alt["v"] != neu["v"] and MANIFEST.fullmatch(f"{alt['v']}.json"):
        ersetzen(c, alt_roh, f"{basis}/m", f"{alt['v']}.json")
    ersetzen(c, roh, basis, "frames.json")
    print(f"Veroeffentlicht: Stand {neu['v']}, {len(bilder)} Bilder, davon uebertragen {anzahl} Dateien "
          f"mit {menge / 1e6:.1f} MB, {BUDGET - (FRIST - time.monotonic()):.0f} s", flush=True)

    # 5. Bereinigung. Ein Fehler hier macht die Veroeffentlichung nicht rueckgaengig.
    try:
        rest(60)
        bereinigen(c, basis, set(bilder), jetzt)
    except Exception as e:
        print(f"Bereinigung ausgelassen ({e if isinstance(e, Abbruch) else type(e).__name__})", flush=True)


def bereinigen(c, basis, aktuell, in_g):
    """Loescht nur eigene Bilder in g/ und eigene Manifeste in m/, die niemand mehr nennt und deren Karenz nach der
    Uhr des Servers abgelaufen ist. Ist ein aufgehobenes Manifest unlesbar, wird nichts geloescht."""
    grenze = c.stat(f"{basis}/frames.json").st_mtime - KARENZ
    in_m = liste(c, f"{basis}/m")
    alt = lambda a: stat.S_ISREG(a.st_mode) and a.st_mtime < grenze
    weg_m = [n for n, a in in_m.items() if MANIFEST.fullmatch(n) and alt(a)]
    weg_g = [n for n, a in in_g.items() if BILD.fullmatch("g/" + n) and "g/" + n not in aktuell and alt(a)]
    print(f"Ablage: {len(in_g)} Bilder mit {sum(a.st_size for a in in_g.values()) / 1e6:.0f} MB, {len(in_m)} Manifeste", flush=True)
    if len(weg_m) + len(weg_g) < BEREINIGEN_AB:
        return
    halten = set()
    for n in in_m:
        if MANIFEST.fullmatch(n) and n not in weg_m:
            rest(40)
            halten |= verweise(json.loads(lesen(c, f"{basis}/m/{n}")))
    weg = ([f"m/{n}" for n in weg_m] + [f"g/{n}" for n in weg_g if "g/" + n not in halten])[:HOECHSTENS_LOESCHEN]
    scharf = E.get("RADAR_LOESCHEN", "") == "ja"
    for n in weg if scharf else ():
        rest(20)
        schreibend(c, "remove", f"{basis}/{n}")
    print(f"Bereinigung: {len(weg)} abgelaufene Dateien " + ("geloescht" if scharf else "gefunden (Trockenlauf, nichts geloescht)"), flush=True)


# ---------------------------------------------------------------- Rueckfall und Probe (nur von Hand)

def zurueck(c):
    """Setzt das juengste aufgehobene Manifest wieder ein, dessen Bilder alle noch da und unversehrt sind."""
    basis = ziel_nachweisen(c, "radar")
    _, jetzt = manifest_lesen(c, f"{basis}/frames.json")
    for d in ("g", "m"):
        ordner_sichern(c, basis, d)
    grenze = jetzt["v"] if jetzt else 10 ** 10
    for n in sorted((n for n in liste(c, f"{basis}/m") if MANIFEST.fullmatch(n) and int(n[:10]) < grenze), reverse=True):
        _, m = manifest_lesen(c, f"{basis}/m/{n}")
        if m and all(BILD.fullmatch(b) and sha(lesen(c, f"{basis}/{b}") or b"") == BILD.fullmatch(b).group(1) for b in verweise(m)):
            m.pop("dateien", None)                                # die festen Dateien sind nicht zurueckgesetzt:
            if jetzt and "code" in jetzt:                         # naechster Lauf liest sie nach, und offene Apps
                m["code"] = jetzt["code"]                         # laden sich deswegen nicht neu
            aufraeumen_zwischenname(c, basis, liste(c, basis))
            ersetzen(c, json.dumps(m).encode(), basis, "frames.json")
            print(f"Zurueckgesetzt auf Stand {m['v']}. Der naechste normale Lauf veroeffentlicht wieder den neuesten Stand.", flush=True)
            return
    raise Abbruch("RUECKFALL", "kein vollstaendiger frueherer Stand vorhanden, nichts veraendert")


def probe(c):
    """Prueft im eigenen Testordner, ob der Server alles kann. Der Ordner radar wird nicht veraendert."""
    print("Hostschluessel und Anmeldung: in Ordnung", flush=True)
    try:
        haupt = c.normalize(HAUPTORDNER)
        c.stat(haupt)
    except OSError:
        raise Abbruch("ZIEL", "Hauptordner im Anmeldeverzeichnis nicht gefunden")
    p = f"{haupt}/radar-probe"
    try:
        c.lstat(p)
        raise Abbruch("ZIEL", "Testordner radar-probe gibt es schon, nichts veraendert")
    except FileNotFoundError:
        schreibend(c, "mkdir", p)
    try:
        ziel_nachweisen(c, "radar-probe")
        print("Zielnachweis ueber die Webadresse: in Ordnung", flush=True)
        for inhalt in (b"eins" * 5000, b"zwei" * 5000):           # der zweite Durchgang ersetzt eine bestehende Datei
            ersetzen(c, inhalt, p, "probe.txt")
        if lesen(c, f"{p}/probe.txt") != b"zwei" * 5000:
            raise Abbruch("INHALT", "Ersetzte Datei hat falschen Inhalt")
        print("Hochladen, Zuruecklesen und Ersetzen in einem Schritt: in Ordnung", flush=True)
    finally:
        for n in (NEU, "probe.txt"):
            try:
                schreibend(c, "remove", f"{p}/{n}")
            except FileNotFoundError:
                pass
        schreibend(c, "rmdir", p)
    try:
        l = liste(c, f"{haupt}/radar")
        print(f"Ordner radar: {len(l)} Eintraege, {sum(a.st_size for a in l.values()) / 1e6:.0f} MB ohne Unterordner", flush=True)
    except OSError:
        print("Ordner radar: nicht lesbar", flush=True)


# ---------------------------------------------------------------- Ablauf

def ein_versuch(aufgabe):
    t, c = verbinden()
    try:
        aufgabe(c)
    except Abbruch:
        raise
    except (TimeoutError, ConnectionError, EOFError, paramiko.SSHException):
        raise Abbruch("UEBERTRAGUNG", "Verbindung waehrend der Arbeit abgebrochen", True)
    except OSError:
        if t.is_active() and not c.get_channel().closed:
            raise Abbruch("SERVER", "Server lehnt einen Schritt ab (Rechte oder Speicherplatz?)")
        raise Abbruch("UEBERTRAGUNG", "Verbindung waehrend der Arbeit abgebrochen", True)
    finally:
        t.close()


def harte_grenze():
    print("::error::Hochladen: ZEIT - harte Grenze erreicht, der bisherige Stand bleibt", flush=True)
    os._exit(1)


def main(modus="normal"):
    ende = threading.Timer(BUDGET + 5, harte_grenze)              # eigener Faden: greift auch, wenn ein Aufruf haengt
    ende.daemon = True
    ende.start()
    try:
        if modus == "normal":
            bau = bau_laden()
            aufgabe = lambda c: veroeffentlichen(c, *bau)
        else:
            aufgabe = {"probe": probe, "zurueck": zurueck}[modus]
        for versuch in range(1, 5):
            try:
                ein_versuch(aufgabe)
                return 0
            except Abbruch as e:
                pause = PAUSE * versuch
                nochmal = e.wiederholen and versuch < 4 and FRIST - time.monotonic() > pause + 60 * BUDGET / 420
                print(f"{'' if nochmal else '::error::Hochladen: '}Versuch {versuch}: {e}", flush=True)
                if not nochmal:
                    return 1
                time.sleep(pause)
    except Abbruch as e:
        print(f"::error::Hochladen: {e}", flush=True)
    except Exception as e:                                        # nie Einzelheiten ausgeben, das Protokoll ist oeffentlich
        print(f"::error::Hochladen: PROGRAMM - unerwarteter Fehler ({type(e).__name__})", flush=True)
    return 1


if __name__ == "__main__":
    if len(sys.argv) > 2 or sys.argv[1:] not in ([], ["normal"], ["probe"], ["zurueck"]):
        sys.exit("Aufruf: veroeffentlichen.py [probe|zurueck]")
    sys.exit(main(*sys.argv[1:]))
