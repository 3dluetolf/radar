#!/usr/bin/env python3
"""
RUECKFALLFASSUNG des Hochladens. Nicht aktiv; Anleitung: docs/HOCHLADEN.md, Abschnitt «Rueckfall».

Fuer den Fall, dass veroeffentlichen.py oder seine Bibliothek versagt. Braucht nur Python und das Programm «sftp»,
beide auf dem GitHub-Rechner schon vorhanden (kein apt, kein lftp, kein sshpass).
Einfacher als das Hauptprogramm, aber mit denselben Grenzen: Hostschluessel wird zwingend geprueft, das Passwort steht
nie in einem Befehl, es wird NICHTS geloescht, und frames.json wird zuletzt durch Umbenennen ersetzt.
Fehlt gegenueber dem Hauptprogramm: Zielnachweis ueber die Webadresse, genaue Fehlerkategorien, Bereinigung.
"""
import hashlib, json, os, subprocess, sys, tempfile, time

E, Q = os.environ, os.environ.get("INCA_SITE", "site")
ZIEL = "eigermaker.ch/radar"
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()


def sftp(tmp, befehle):
    """Eine Sitzung. Der erste Fehler beendet sie (sftp -b); Zeilen mit «-» davor duerfen fehlschlagen."""
    port = E.get("SFTP_PORT", "").strip() or "2121"
    r = subprocess.run(["sftp", "-q", "-F", "/dev/null", "-P", port, "-oBatchMode=no", "-oStrictHostKeyChecking=yes",
                        f"-oUserKnownHostsFile={tmp}/bekannt", "-oGlobalKnownHostsFile=/dev/null", "-oUpdateHostKeys=no",
                        "-oHostKeyAlgorithms=ssh-ed25519", "-oPreferredAuthentications=password,keyboard-interactive",
                        "-oPubkeyAuthentication=no", "-oNumberOfPasswordPrompts=1", "-oConnectTimeout=20",
                        "-oServerAliveInterval=10", "-oServerAliveCountMax=2", "-b", "-",
                        f"{E['FTP_USERNAME']}@{E['FTP_SERVER']}"],
                       input="\n".join([f'cd "{ZIEL}"'] + befehle) + "\n", capture_output=True, text=True, timeout=150,
                       env={**E, "SSH_ASKPASS": f"{tmp}/passwort.sh", "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": ":0"})
    if r.returncode:
        raise RuntimeError("Sitzung abgebrochen")
    return r.stdout.splitlines()


def lauf(tmp):
    m = json.load(open(f"{Q}/frames.json"))
    bilder = sorted({f["file"] for f in m["frames"]} | set((m.get("hail") or {}).get("files", {}).values()))
    feste = sorted(m["dateien"], key=lambda n: (n in ("index.html", "sw.js"), n))
    zeilen = sftp(tmp, ["-mkdir g", "-mkdir fonts", 'get "frames.json" "%s/alt.json"' % tmp, "ls -1 g"])
    da = {os.path.basename(z.strip()) for z in zeilen}
    neu = [b for b in bilder if os.path.basename(b) not in da] + feste + ["frames.json"]
    zurueck = tempfile.mkdtemp(dir=tmp)
    sftp(tmp, [b for i, n in enumerate(neu) for b in (f'put "{Q}/{n}" "{n}.neu"', f'get "{n}.neu" "{zurueck}/{i}"')])
    if any(sha(f"{zurueck}/{i}") != sha(f"{Q}/{n}") for i, n in enumerate(neu)):
        raise RuntimeError("Zurueckgelesenes weicht ab")
    sftp(tmp, [f'rename "{n}.neu" "{n}"' for n in neu])             # frames.json steht zuletzt
    print(f"Rueckfallfassung: veroeffentlicht, {len(neu)} Dateien")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        with open(f"{tmp}/bekannt", "w") as f:
            f.write(E.get("SFTP_KNOWN_HOSTS", "").strip() + "\n")
        with open(f"{tmp}/passwort.sh", "w") as f:                  # gibt nur die Umgebungsvariable weiter
            f.write('#!/bin/sh\nprintf "%s\\n" "$FTP_PASSWORD"\n')
        os.chmod(f"{tmp}/passwort.sh", 0o700)
        for versuch in range(1, 4):
            try:
                lauf(tmp)
                sys.exit(0)
            except Exception as e:                                  # keine Einzelheiten, das Protokoll ist oeffentlich
                print(f"Versuch {versuch} fehlgeschlagen ({type(e).__name__}); der bisherige Stand bleibt", flush=True)
                if versuch < 3:
                    time.sleep(float(E.get("RADAR_PAUSE", "20")))
        print("::error::Rueckfallfassung: nicht veroeffentlicht")
        sys.exit(1)
