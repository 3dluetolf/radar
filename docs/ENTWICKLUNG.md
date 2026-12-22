# Entwicklung: Prüfmuster, Testgeräte und technische Festlegungen

Ergänzt das [README](../README.md) um das, was bisher nur ausserhalb des Repositorys stand. Stand: 14.12.2026, gegen `main` `0e4006e`. Am Gerät wurde dabei nichts geprüft.

## Testgeräte

- Samsung A53, Android, Firefox (Hauptbrowser). Querformat ca. 851×393 CSS-Pixel, DPR ca. 2,75.
- iPad 2024, als App auf dem Homescreen (Chrome).
- Desktop.

Firefox stellt Drehungen und Bedienelemente teils anders dar als Chromium. Solche Fehler am echten Gerät prüfen.

## Prüfungen vor dem Ausliefern

JavaScript (die IIFE aus `index.html`):

```bash
python3 -c "h=open('index.html').read(); open('/tmp/app.js','w').write(h[h.index('(function(){'):h.rindex('})();')+5])"
node --check /tmp/app.js
```

Python:

```bash
python3 -m py_compile build.py inca_core.py
```

Browsertest mit Playwright: Leaflet (1.9.4) lokal statt vom CDN laden, `places.js`, `fplaces.js` und `peaks.js` inline einbetten, `frames.json` nachbilden, `__BUILDNUM__` ersetzen.

Bei Darstellungsfehlern Pixelpositionen im Screenshot messen, nicht schätzen.

## `frames.json`

Erzeugt von `build.py`. Felder: `source`, `bounds`, `now`, `v` (Cache-Buster), `code` (Stand von `index.html` und `sw.js`), `hail`, `frames`, `dateien` (Prüfsummen aller festen Dateien, für `veroeffentlichen.py`).

Die Bildnamen tragen die Prüfsumme des Inhalts (`g/r_20261222T0800Z_<SHA-256>.png`). Gleicher Name heisst gleicher Inhalt.

`__BUILDNUM__` ist die Zeit des Commits, nicht die Bauzeit. Sonst änderte sich `sw.js` bei jedem 5-Minuten-Lauf, und offene Apps würden sich ständig neu laden.

`hail`: `max`, `files`, `cells_by_t` (je Zeitpunkt `[lat_c, lon_c, POH %, lat_max, lon_max]`).

## Hagel

- Quelle: `ch.meteoschweiz.ogd-radar-hail` (POH). Die Werte kommen als Anteil 0–1 und werden in Prozent umgerechnet. Laut Projektstand vom Juli 2026 nur vom 1. April bis 30. September verfügbar.
- Zwei Stufen: ab `HAIL_POH_LOW` (50) durchscheinend, ab `HAIL_POH_MIN` (80) deckend. Gleiche Farbe.
- Zellen stammen nur aus der oberen Stufe. Der Ortsname richtet sich nach dem Schwerpunkt, der Klick springt zum POH-Maximum.
- `updateHailHint()` wird in `show()` sofort aufgerufen, nicht erst nach dem Laden des Bildes, sonst folgt der Text nicht dem Bild.

## Querformat (nur Handy)

- Erkennung: kurze Seite ≤ 560 px und breiter als hoch.
- Eigenes DOM `.ls-body` neben dem Hochformat, synchronisiert über `js-`-Klassen: ein Zustand, zwei Darstellungen.
- Beim Ein- und Ausklappen bleibt der Punkt am Fadenkreuz stehen. Die leichte Verschiebung ist gewollt.
- Die Zeitleiste ist um 90° gedreht; `sizeVTracks()` setzt ihre Länge.
- Priorität bei Platzmangel: Zeitleiste, Play und Uhrzeit, Legende, Tempo.
- **Offen:** Im Juli 2026 war die Zeitleiste am Gerät zu kurz. Credits liegen im Code inzwischen hinter dem «i»-Knopf. Ob das Problem gelöst ist, ist am Gerät nicht geprüft.

## Sicherheitshinweis testen

`?disc=1` zeigt den Hinweis trotz Bestätigung, `?disc=reset` löscht die Bestätigung. Neu gezeigt wird er bei geändertem `DISC_VER` oder nach 180 Tagen.
