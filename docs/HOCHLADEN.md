# Hochladen auf den Webserver

Stand: 22.12.2026. Programm: [`veroeffentlichen.py`](../veroeffentlichen.py), Tests: [`tests/radar_upload`](../tests/radar_upload).

## Was ein Lauf tut

1. **Bau prüfen**, ohne Netz: Alle Dateien in `site/` passen zu den Prüfsummen im Manifest `frames.json`.
2. **Verbinden:** Der Hostschlüssel muss zu `SFTP_KNOWN_HOSTS` passen (genau eine Zeile). Erst danach geht das Passwort hinaus.
3. **Zielnachweis:** Eine Zufallsdatei im Ordner `radar` muss über `https://eigermaker.ch/radar/` lesbar sein.
4. **Bilder**, dann **feste Dateien** (nur geänderte; `index.html` und `sw.js` zuletzt): unter einem Zwischennamen hochladen, ganz zurücklesen, umbenennen.
5. **Kontrolle:** Alle Bilder sind da, und eines ist über die Webadresse lesbar.
6. **Umschalten:** Das bisherige Manifest kommt nach `m/<v>.json`, dann wird `frames.json` in einem Schritt ersetzt.
7. **Bereinigung**, falls Zeit bleibt.

Bricht der Lauf vor Schritt 6 ab, bleibt der bisherige Stand vollständig stehen. Der nächste Lauf macht weiter.

Zeit: höchstens 420 s, harte Grenze bei 425 s, Schrittgrenze im Workflow 8 Minuten. Höchstens 4 Versuche mit 30, 60 und 90 s Pause.

## Fehlerkategorien

Das Protokoll ist öffentlich. Darum steht dort nur die Kategorie, keine Serveradresse und keine Meldung der Bibliothek.

| Kategorie | Bedeutung | Wiederholung |
|---|---|---|
| `BAU` | `site/` ist unvollständig | nein |
| `HOSTEINTRAG` | `SFTP_KNOWN_HOSTS` fehlt oder passt nicht zu Host, Port und Typ | nein |
| `HOSTSCHLUESSEL` | Der Server zeigt einen anderen Schlüssel. **Nicht einfach übernehmen,** bei METANET nachfragen | nein |
| `ANMELDUNG` | Benutzer oder Passwort abgelehnt | nein |
| `ZIEL` | Der Ordner ist nicht der Webordner, oder `g/`, `m/`, `fonts/` ist ein Link | nein |
| `UMBENENNEN` | Der Server kann eine Datei nicht in einem Schritt ersetzen | nein |
| `SERVER` | Der Server lehnt einen Schritt ab (Rechte, Speicherplatz) | nein |
| `AELTER` | Auf dem Server liegt ein neuerer Stand | nein |
| `DNS`, `NETZ`, `SSH` | Name, Verbindung oder Anmeldung kommt nicht zustande | ja |
| `UEBERTRAGUNG`, `INHALT` | Verbindung reisst ab, Zurückgelesenes weicht ab (auch bei vollem Speicher) | ja |
| `WEB` | Die Webseite antwortet nicht oder mit einem Fehler | ja |
| `ZEIT` | Zeitbudget aufgebraucht | nein |

Ob METANET drosselt oder das Netz gestört ist, lässt sich nicht sicher trennen.

## Aufräumen auf dem Server

Gelöscht werden nur Dateien mit genau passendem Namen in `g/` und `m/`, die kein aufgehobenes Manifest nennt und die älter als 6 Stunden sind, höchstens 200 je Lauf. Ab Werk ist das ein Trockenlauf. Eingeschaltet wird es in `inca.yml` mit `RADAR_LOESCHEN: "ja"`, **nur mit Gregors Ja**. Alte Bilder im Hauptordner bleiben liegen.

## Von Hand starten

GitHub → Actions → «INCA Radar aktualisieren» → «Run workflow» → `modus`:

- `probe`: prüft Anmeldung, Zielnachweis und Ersetzen in einem eigenen Testordner `radar-probe`, der danach wieder weg ist. Der Ordner `radar` wird nicht verändert.
- `zurueck`: setzt den jüngsten früheren Stand wieder ein, dessen Bilder unversehrt sind.

## Rückfall

1. Zuerst den Auslöser bei cron-job.org anhalten, sonst veröffentlicht der nächste Lauf nach 5 Minuten wieder.
2. **Falsche Daten veröffentlicht:** Modus `zurueck`.
3. **Das Programm selbst versagt:** Inhalt von [`rueckfall/inca-rueckfall.yml`](../rueckfall/inca-rueckfall.yml) nach `.github/workflows/inca.yml` übernehmen. Diese Fassung braucht nur das Programm `sftp`, löscht nichts und prüft den Hostschlüssel.

**Den früheren Workflow mit `lftp mirror --delete` nicht zurückholen:** Er löscht `g/` und `m/` und prüft den Hostschlüssel nicht. Die Datei `inca.yml` im Hauptordner des Repositorys ist eine alte Kopie davon.
