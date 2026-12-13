#!/usr/bin/env python3
"""RADAR-GHA-02: isolierter Test des Upload-Schritts aus inca.yml.

Fuehrt den Shellblock aus `git show <SHA>:.github/workflows/inca.yml` gegen einen
lokalen sshd aus. Dazwischen liegt ein TCP-Proxy fuer Unterbrechungen. Keine
externen Verbindungen, nur synthetische Zugangsdaten und Testschluessel.
Start als root (Testbenutzer und sshd); der Block laeuft als aufrufender Benutzer.
"""
import hashlib, json, os, pwd, secrets, shutil, socket, subprocess, sys, tempfile, threading, time
import yaml

SHA = os.environ["TESTED_SHA"]
USER, PROXY_PORT, SSHD_PORT = "radartest", 2121, 2200
HOME = f"/home/{USER}"
TARGET = f"{HOME}/eigermaker.ch/radar"
PASSWORD = "T-" + secrets.token_hex(12)
W = tempfile.mkdtemp(prefix="gha02-"); os.chmod(W, 0o755)
ONLY = sys.argv[1:]

def sh(*a, **k): return subprocess.run(a, check=True, capture_output=True, text=True, **k).stdout

# ---------- Originalblock ----------
wf = yaml.safe_load(sh("git", "-c", "safe.directory=*", "show", f"{SHA}:.github/workflows/inca.yml"))
BLOCK = [s for s in wf["jobs"]["build-and-deploy"]["steps"] if s.get("name") == "Per SFTP auf METAhost laden"][0]["run"]
STEP = f"{W}/upload.sh"; open(STEP, "w").write(BLOCK); os.chmod(STEP, 0o644)
print(f"Geprueft: Commit {SHA}, Upload-Block sha256={hashlib.sha256(BLOCK.encode()).hexdigest()}")
sh("bash", "-n", STEP); print("bash -n: ok")

# ---------- Proxy ----------
class Net:
    def __init__(s):
        s.socks, s.lock = [], threading.Lock(); s.reset()
        l = s.l = socket.socket(); l.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        l.bind(("127.0.0.1", PROXY_PORT)); l.listen(50)
        threading.Thread(target=s.accept, daemon=True).start()
    def reset(s, mode="pass", limit=0):
        s.mode, s.limit, s.up, s.accepted, s.tripped = mode, limit, 0, 0, False
    def accept(s):
        while True:
            c, _ = s.l.accept(); s.accepted += 1
            if s.mode == "down" or (s.mode == "outage" and s.tripped):
                c.close(); continue
            d = socket.create_connection(("127.0.0.1", SSHD_PORT)); s.socks += [c, d]
            st = {"up": 0}
            threading.Thread(target=s.pump, args=(c, d, st, True), daemon=True).start()
            threading.Thread(target=s.pump, args=(d, c, st, False), daemon=True).start()
    def kill(s):
        for x in s.socks:
            try: x.shutdown(socket.SHUT_RDWR)
            except OSError: pass
        s.socks.clear()
    def pump(s, a, b, st, up):
        try:
            while True:
                data = a.recv(8192)
                if not data: break
                if up:
                    st["up"] += len(data); s.up += len(data)
                    if s.mode == "outage" and s.up > s.limit and not s.tripped:
                        s.tripped = True; s.kill(); break
                    if s.mode == "cut_once" and s.up > s.limit and not s.tripped:
                        s.tripped = True; s.kill(); break
                if s.mode == "stall" and st["up"] > s.limit:
                    s.tripped = True; time.sleep(3600)
                b.sendall(data)
        except OSError: pass
        finally:
            for x in (a, b):
                try: x.shutdown(socket.SHUT_RDWR)
                except OSError: pass

# ---------- Server ----------
subprocess.run(["userdel", "-r", USER], capture_output=True)
sh("useradd", "-m", "-s", "/bin/bash", USER)
subprocess.run(["chpasswd"], input=f"{USER}:{PASSWORD}\n", text=True, check=True)
for n in ("hostkey", "wrongkey"): sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{W}/{n}")
os.makedirs("/run/sshd", exist_ok=True)
open(f"{W}/sshd_config", "w").write(f"Port {SSHD_PORT}\nListenAddress 127.0.0.1\nHostKey {W}/hostkey\n"
    f"PasswordAuthentication yes\nUsePAM yes\nSubsystem sftp internal-sftp\nPidFile {W}/sshd.pid\nMaxStartups 100\n")
sh("/usr/sbin/sshd", "-f", f"{W}/sshd_config", "-E", f"{W}/sshd.log"); time.sleep(1)
net = Net()
def khline(k): return f"[127.0.0.1]:{PROXY_PORT} " + " ".join(open(f"{W}/{k}.pub").read().split()[:2])

# ---------- Daten ----------
def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "wb").write(data)
def own(): sh("chown", "-R", "-h", f"{USER}:{USER}", HOME)
def fresh_server(target=True):
    for n in ("eigermaker.ch", "anderes", "waechter.txt"):
        p = f"{HOME}/{n}"
        if os.path.islink(p) or os.path.isfile(p): os.remove(p)
        elif os.path.isdir(p): shutil.rmtree(p)
    write(f"{HOME}/waechter.txt", b"waechter-home")
    write(f"{HOME}/eigermaker.ch/index.html", b"waechter-domain")
    write(f"{HOME}/eigermaker.ch/radar-test/n.txt", b"waechter-nachbar")
    write(f"{HOME}/anderes/f.txt", b"waechter-anderes")
    if target: os.makedirs(TARGET, exist_ok=True)
    own()
SITE = f"{W}/run/site"
def make_site(stamp, size=2000, big=0, pad=""):
    """Namensschema wie build.py: f_*, h_*, r_* sowie frames.json."""
    shutil.rmtree(f"{W}/run", ignore_errors=True)
    files = [f"r_{stamp}a.png", f"r_{stamp}b.png", f"f_{stamp}a.png", f"h_{stamp}a.png"]
    for i, n in enumerate(files): write(f"{SITE}/{n}", os.urandom(big or size + i))
    write(f"{SITE}/index.html", b"<html>radar</html>")
    write(f"{SITE}/frames.json", json.dumps({"stamp": stamp + pad, "files": files}).encode())
    sh("chmod", "-R", "a+rX", f"{W}/run")
def tree(root, skip=None):
    out = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if os.path.join(d, x) != skip and x != ".ssh"]
        for n in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
            p = os.path.join(d, n)
            out[os.path.relpath(p, root)] = "link:" + os.readlink(p) if os.path.islink(p) else hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out
def outside(): return {k: v for k, v in tree(HOME, skip=TARGET).items() if not k.startswith(".")}
def published_ok():
    want = tree(SITE); got = tree(TARGET) if os.path.isdir(TARGET) else {}
    return got == want
def consistency():
    """Was sieht ein Besucher: verweist frames.json auf fehlende/unvollstaendige Dateien?"""
    try: m = json.load(open(f"{TARGET}/frames.json"))
    except Exception as e: return f"frames.json nicht lesbar ({type(e).__name__})"
    bad = []
    for n in m["files"]:
        p, q = f"{TARGET}/{n}", f"{SITE}/{n}"
        if not os.path.exists(p): bad.append("fehlt")
        elif os.path.exists(q) and os.path.getsize(p) != os.path.getsize(q): bad.append("unvollstaendig")
    new = m["stamp"] == json.load(open(f"{SITE}/frames.json"))["stamp"]
    return f"frames.json={'NEU' if new else 'ALT'}, Verweise={len(m['files'])}, fehlend={bad.count('fehlt')}, unvollstaendig={bad.count('unvollstaendig')}"

# ---------- Lauf ----------
LOGS = []
def upload(**over):
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C.UTF-8", "RUNNER_TEMP": f"{W}/run",
           "FTP_SERVER": "127.0.0.1", "FTP_USERNAME": USER, "FTP_PASSWORD": PASSWORD,
           "FTP_SERVER_DIR": "eigermaker.ch/radar", "SFTP_PORT": "", "SFTP_KNOWN_HOSTS": khline("hostkey")}
    env["HOME"] = pwd.getpwnam(os.environ.get("SUDO_USER") or "root").pw_dir   # wie auf dem Runner gesetzt
    env.update(over)
    cmd = ["env", "-i"] + [f"{k}={v}" for k, v in env.items()] + ["bash", "-e", STEP]
    su = os.environ.get("SUDO_USER")
    if su and su != "root":
        os.chmod(f"{W}/run", 0o777); cmd = ["sudo", "-u", su] + cmd
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=f"{W}/run", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600, errors="replace")
        rc, out = p.returncode, p.stdout
    except subprocess.TimeoutExpired as e:
        rc, out = "STEP-LIMIT", str(e.stdout)
    net.kill(); LOGS.append(out)
    return rc, out, round(time.time() - t)
RESULTS = []
def note(out):
    l = [x for x in out.splitlines() if "::error" in x or x.startswith("Diagnose") or "vollstaendig (" in x]
    return l[-1].replace("::error::", "")[:90] if l else "-"
def report(case, expected, rc, secs, ok, detail):
    RESULTS.append(ok)
    print(f"{'PASS' if ok else 'FAIL'} | {case} | erwartet: {expected} | Exit {rc} | {secs}s | {detail}", flush=True)
def want(group): return not ONLY or group in ONLY

if want("basis"):
    fresh_server(); make_site("T1"); g = outside()
    rc, out, s = upload()
    report("leeres Erstziel", "Upload", rc, s, rc == 0 and published_ok() and g == outside(), f"Ziel=Quelle:{published_ok()} Waechter:{g == outside()}")
    make_site("T2"); rc, out, s = upload()
    report("Update (neue Namen)", "Upload, alte geloescht", rc, s, rc == 0 and published_ok() and g == outside(), f"Ziel=Quelle:{published_ok()} Waechter:{g == outside()}")
    rc, out, s = upload()
    n = out.count("Transferring file")
    report("Wiederholung ohne Aenderung", "Erfolg", rc, s, rc == 0 and published_ok(), f"mirror-Uebertragungen: {n}")
    before = os.path.getsize(f"{SITE}/frames.json")
    m = json.load(open(f"{SITE}/frames.json")); m["stamp"] = "T9"; write(f"{SITE}/frames.json", json.dumps(m).encode())
    rc, out, s = upload()
    report("frames.json gleich gross, neuer Inhalt", "neuer Inhalt auf Ziel", rc, s, rc == 0 and published_ok() and os.path.getsize(f"{SITE}/frames.json") == before, f"Groesse {before}={os.path.getsize(f'{SITE}/frames.json')} Ziel=Quelle:{published_ok()}")

if want("ziel"):
    for v in ["", "   ", ".", "..", "/", "~", "/eigermaker.ch/radar", "../radar", "eigermaker.ch", "eigermaker.ch/radar-test",
              "eigermaker.ch/radar/..", "eigermaker.ch//radar", "eigermaker.ch/radar\nrm x", "eigermaker.ch/radar;rm x"]:
        fresh_server(); make_site("T1"); net.reset(); a = tree(HOME)
        rc, out, s = upload(FTP_SERVER_DIR=v)
        report(f"Zielwert {v!r}", "Abbruch, 0 Verbindungen", rc, s, rc == 1 and net.accepted == 0 and a == tree(HOME), f"Verbindungen={net.accepted}")
    def pfad(case, prep):
        fresh_server(); prep(); own(); make_site("T1"); a = tree(HOME)
        rc, out, s = upload()
        report(case, "Abbruch, nichts veraendert", rc, s, rc == 1 and a == tree(HOME), note(out))
    def p1(): os.rmdir(TARGET)
    def p2(): os.rmdir(TARGET); os.symlink(f"{HOME}/anderes", TARGET)
    def p3(): os.rmdir(TARGET); os.symlink(HOME, TARGET)
    def p4(): os.rename(f"{HOME}/eigermaker.ch", f"{HOME}/anderes/d"); os.symlink("anderes/d", f"{HOME}/eigermaker.ch")
    pfad("Zielpfad fehlt", p1); pfad("Symlink Ziel -> ausserhalb", p2); pfad("Symlink Ziel -> Home", p3); pfad("Symlink Elternordner", p4)
    fresh_server(); os.symlink(f"{HOME}/anderes", f"{TARGET}/ld"); os.symlink(f"{HOME}/waechter.txt", f"{TARGET}/lf"); own(); make_site("T1"); g = outside()
    rc, out, s = upload()
    report("Links im Ziel nach aussen", "ausserhalb unveraendert", rc, s, g == outside(), f"Waechter:{g == outside()} Ziel=Quelle:{published_ok()}")

if want("zugang"):
    for label, v in [("Hostschluessel fehlt (leer)", ""), ("Hostschluessel nur Leerraum", " \n\t ")]:
        fresh_server(); make_site("T1"); net.reset(); a = tree(HOME)
        rc, out, s = upload(SFTP_KNOWN_HOSTS=v)
        report(label, "Abbruch, 0 Verbindungen", rc, s, rc == 1 and net.accepted == 0 and a == tree(HOME), f"Verbindungen={net.accepted}; {note(out)}")
    for label, over in [("Hostschluessel falsch", {"SFTP_KNOWN_HOSTS": khline("wrongkey")}),
                        ("Hostschluessel unbrauchbar", {"SFTP_KNOWN_HOSTS": "kein schluessel"}),
                        ("Passwort falsch", {"FTP_PASSWORD": "falsch-" + secrets.token_hex(4)})]:
        fresh_server(); make_site("T1"); net.reset(); a = tree(HOME)
        rc, out, s = upload(**over)
        report(label, "Abbruch, nichts veraendert", rc, s, rc == 1 and a == tree(HOME), f"Verbindungen={net.accepted}; {note(out)}")

def old_then_new(pad="", big=0):
    net.reset(); fresh_server(); make_site("T1", big=big); rc, _, _ = upload(); assert rc == 0, "Vorbereitung"
    make_site("T2", big=big, pad=pad); return outside()

if want("netz"):
    for label, pad in [("frames.json andere Groesse", "-laenger"), ("frames.json gleiche Groesse", "")]:
        for limit in (700_000,):
            g = old_then_new(pad=pad, big=400_000); net.reset("outage", limit)
            rc, out, s = upload()
            report(f"Ausfall nach {limit//1000} kB, {label}", "Fehler, Waechter unveraendert", rc, s, rc == 1 and g == outside(), f"{consistency()}; {note(out)}")
    g = old_then_new(big=400_000); net.reset("cut_once", 700_000)
    rc, out, s = upload()
    report("einmaliger Verbindungsabbruch", "Wiederaufnahme, Erfolg", rc, s, rc == 0 and net.tripped and published_ok() and g == outside(), f"getrennt={net.tripped} Ziel=Quelle:{published_ok()}; {note(out)}")

if want("zeit"):
    g = old_then_new(); a = tree(HOME); net.reset("down")
    rc, out, s = upload()
    report("Netz von Beginn an unterbrochen", "Fehler < 600s, unveraendert", rc, s, rc == 1 and s < 600 and a == tree(HOME), note(out))
    g = old_then_new(pad="-laenger", big=400_000); net.reset("stall", 60_000)
    rc, out, s = upload()
    report("Uebertragung haengt (Zeitbudget 480s)", "Fehler < 600s", rc, s, rc == 1 and s < 600 and g == outside(), f"{consistency()}; {note(out)}")

hits = sum(x.count(PASSWORD) for x in LOGS)
report("Testpasswort in Logs", "0 Treffer", 0 if not hits else 1, 0, hits == 0, f"Treffer={hits} in {len(LOGS)} Laeufen; Benutzername in Logs: {sum(x.count(USER) for x in LOGS)}")
net.kill()
os.kill(int(open(f"{W}/sshd.pid").read()), 15)
subprocess.run(["userdel", "-r", USER], capture_output=True)
print(f"\nErgebnis: {sum(RESULTS)}/{len(RESULTS)} PASS")
sys.exit(0 if all(RESULTS) else 1)
