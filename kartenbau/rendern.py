#!/usr/bin/env python3
"""Hintergrundkarte des Regenradars: alle Rasterkacheln als WebP (Guete 80), 256 und 512 px.

Stil wie im freigegebenen Muster RADAR-KARTE-01, ohne Schrift, aus Protomaps-Auszuegen.
Stufe 6-8 reichen ueber das Radargebiet hinaus, damit am grossen Bildschirm nichts leer bleibt.
Aufruf: python3 rendern.py radar.pmtiles weit.pmtiles    (Ausgabe: ergebnis/karte/{z}/{x}/{y}[@2x].webp)
        python3 rendern.py --gebiet-weit                 (nennt den Ausschnitt fuer weit.pmtiles)
"""
import collections, gzip, json, math, multiprocessing as mp, os, sys, time

import cairocffi as cairo
import mapbox_vector_tile
from PIL import Image
from pmtiles.reader import MmapSource, Reader

GEBIET = (2.6, 43.6, 12.5, 49.5)            # West, Sued, Ost, Nord (Radargebiet)
SCHWEIZ = (5.85, 45.75, 10.6, 47.9)         # Schweiz mit schmalem Rand, fuer Stufe 12 und 13
START = (46.83, 8.23)                        # Startpunkt der Seite (Breite, Laenge), wie SWISS in index.html
# Groesster Bildschirm, den Stufe 6-8 ohne leere Flaeche fuellen (CSS-Pixel). UNTEN: die Box unter dem
# Fadenkreuz schiebt die Fenstermitte nach Sueden.
SCHIRM, UNTEN = (2560, 1440), 200
WEIT_BIS = 8                                 # bis zu dieser Stufe aus dem weiten Auszug
STUFEN = {z: GEBIET for z in range(9, 12)}
STUFEN.update({12: SCHWEIZ, 13: SCHWEIZ})

FARBE = {                                    # eigener Stil, bewusst zurueckhaltend
    "wasser": "#ccd8df", "ufer": "#b6c8d3", "land": "#f6f5f1",
    "wald": "#e4ead9", "siedlung": "#e9e6e1", "gletscher": "#ffffff",
    "strasse_fein": "#dcd8d1", "rand": "#d5d0c7", "strasse": "#ffffff",
    "bahn": "#d6d3cf", "grenze_land": "#a39dab", "grenze_kanton": "#c2bdc8",
}
WALD = {"forest", "wood"}
SIEDLUNG = {"residential", "urban_area", "industrial", "commercial", "aerodrome"}
KEIN_WASSER = {"swimming_pool", "fountain"}


def rgb(name, a=1.0):
    h = FARBE[name].lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


def kachel(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def bereich(box, z):
    x0, y0 = kachel(box[0], box[3], z)
    x1, y1 = kachel(box[2], box[1], z)
    return [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def bereich_weit(z):
    """Kacheln der Stufen 6-8: Bildschirmfenster um den Start, mindestens aber das Radargebiet."""
    n = 2 ** z * 256
    px = (START[1] + 180) / 360 * n
    py = (1 - math.asinh(math.tan(math.radians(START[0]))) / math.pi) / 2 * n
    w, h = SCHIRM
    x0, x1 = int((px - w / 2) // 256), int((px + w / 2) // 256)
    y0, y1 = int((py - h / 2) // 256), int((py + h / 2 + UNTEN) // 256)
    innen = bereich(GEBIET, z)
    x0, x1 = min(x0, innen[0][1]), max(x1, innen[-1][1])
    y0, y1 = min(y0, innen[0][2]), max(y1, innen[-1][2])
    return [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def ecke(x, y, z):
    """Laenge und Breite der Nordwestecke einer Kachel."""
    n = 2 ** z
    return x / n * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))


def gebiet_weit():
    """Ausschnitt (West, Sued, Ost, Nord), den die weiten Stufen zusammen abdecken."""
    boxen = []
    for z in range(6, WEIT_BIS + 1):
        k = bereich_weit(z)
        w, n = ecke(k[0][1], k[0][2], z)
        o, s = ecke(k[-1][1] + 1, k[-1][2] + 1, z)
        boxen.append((w, s, o, n))
    return (min(b[0] for b in boxen), min(b[1] for b in boxen), max(b[2] for b in boxen), max(b[3] for b in boxen))


def teile(geom):
    t, c = geom["type"], geom["coordinates"]
    if t == "Polygon":
        return c
    if t == "MultiPolygon":
        return [r for p in c for r in p]
    if t == "LineString":
        return [c]
    if t == "MultiLineString":
        return c
    return []


def pfad(ctx, geom, s, ox, oy, zu):
    for ring in teile(geom):
        if len(ring) < 2:
            continue
        ctx.move_to((ring[0][0] - ox) * s, (ring[0][1] - oy) * s)
        for x, y in ring[1:]:
            ctx.line_to((x - ox) * s, (y - oy) * s)
        if zu:
            ctx.close_path()


def sortiere(daten, z):
    """Ordnet die Objekte einer Quellkachel in Zeichenebenen (je Stufe z)."""
    e = collections.defaultdict(list)
    for name, ebene in daten.items():
        for f in ebene["features"]:
            p, g = f["properties"], f["geometry"]
            art, flaeche = p.get("kind"), g["type"].endswith("Polygon")
            linie = g["type"].endswith("LineString")
            if name == "earth" and flaeche:
                e["land"].append(g)
            elif name == "landuse" and flaeche:
                if art in WALD:
                    e["wald"].append(g)
                elif art in SIEDLUNG:
                    e["siedlung"].append(g)
                elif art == "glacier":
                    e["gletscher"].append(g)
            elif name == "water":
                if flaeche and art not in KEIN_WASSER:
                    e["wasser"].append(g)
                elif linie and ((art == "river" and z >= 9) or (art == "canal" and z >= 12)):
                    e["fluss"].append(g)
            elif name == "roads" and linie:
                tunnel = "_t" if p.get("is_tunnel") else ""
                detail = p.get("kind_detail")
                if art == "highway" and z >= 8 and not (p.get("is_link") and z < 12):
                    e["autobahn" + tunnel].append(g)
                elif art == "major_road" and (z >= 12 or (z == 11 and detail in ("trunk", "primary"))):
                    if not (p.get("is_link") and z < 13):
                        e["haupt" + tunnel].append(g)
                elif art == "minor_road" and z >= 13 and detail != "service":
                    e["neben" + tunnel].append(g)
                elif art == "rail" and z >= 11 and not p.get("is_tunnel"):
                    e["bahn"].append(g)
            elif name == "boundaries" and linie:
                if art == "country":
                    e["grenze_land"].append(g)
                elif art == "region" and z >= 8:
                    e["grenze_kanton"].append(g)
    return e


def zeichne(e, z, ratio, i, j):
    """Eine Ausgabekachel: Viertel (i, j) der Quellkachel. ratio 1 = 256 px, 2 = 512 px."""
    groesse = 256 * ratio
    s = groesse / 2048.0                     # 4096 Einheiten = 2 Ausgabekacheln
    ox, oy = i * 2048, j * 2048
    fl = cairo.ImageSurface(cairo.FORMAT_ARGB32, groesse, groesse)
    c = cairo.Context(fl)
    c.set_source_rgba(*rgb("wasser"))
    c.paint()
    c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)

    def flaechen(ebene, farbe, rand=None):
        for g in e.get(ebene, []):
            pfad(c, g, s, ox, oy, True)
            c.set_source_rgba(*rgb(farbe))
            c.fill()
        if rand:
            for g in e.get(ebene, []):
                pfad(c, g, s, ox, oy, True)
            c.set_source_rgba(*rgb(rand))
            c.set_line_width(0.6 * ratio)
            c.stroke()

    def linien(ebene, farbe, breite, a=1.0, strich=()):
        if not e.get(ebene):
            return
        for g in e[ebene]:
            pfad(c, g, s, ox, oy, False)
        c.set_source_rgba(*rgb(farbe, a))
        c.set_line_width(breite * ratio)
        c.set_dash([d * ratio for d in strich])
        c.stroke()
        c.set_dash([])

    flaechen("land", "land")
    flaechen("siedlung", "siedlung")
    flaechen("wald", "wald")
    flaechen("gletscher", "gletscher")
    flaechen("wasser", "wasser")
    # Uferlinie nur an Seen im Land, nicht an den Schnittkanten der Kachel: die liegen im Puffer
    for g in e.get("wasser", []):
        pfad(c, g, s, ox, oy, True)
    c.set_source_rgba(*rgb("ufer"))
    c.set_line_width(0.5 * ratio)
    c.stroke()
    linien("fluss", "wasser", 0.9 if z < 12 else 1.8)

    if z >= 11:
        linien("bahn", "bahn", 0.8)
    for suffix, a in (("_t", 0.45), ("", 1.0)):
        linien("neben" + suffix, "strasse_fein", 1.2, a)
        if z >= 12:
            breite_h, breite_a = (2.0, 2.8) if z == 12 else (2.8, 3.8)
            linien("haupt" + suffix, "rand", breite_h + 1.2, a)
            linien("autobahn" + suffix, "rand", breite_a + 1.4, a)
            linien("haupt" + suffix, "strasse", breite_h, a)
            linien("autobahn" + suffix, "strasse", breite_a, a)
        else:
            linien("haupt" + suffix, "strasse_fein", 0.9, a)
            linien("autobahn" + suffix, "strasse_fein", {8: 0.7, 9: 0.9, 10: 1.3, 11: 1.8}.get(z, 0.7), a)
    if z >= 8:
        linien("grenze_kanton", "grenze_kanton", 0.8, 1.0, (4, 3))
    linien("grenze_land", "grenze_land", 0.9 if z < 9 else 1.3)

    fl.flush()
    return Image.frombuffer("RGBA", (groesse, groesse), bytes(fl.get_data()), "raw", "BGRA", 0, 1).convert("RGB")


LESER = {}


def start(pfad_radar, pfad_weit):
    for name, p in (("radar", pfad_radar), ("weit", pfad_weit)):
        LESER[name] = Reader(MmapSource(open(p, "rb")))


def arbeite(auftrag):
    (z, xq, yq), ziele = auftrag             # ziele: Ausgabekacheln (x, y) dieser Quellkachel
    roh = LESER["weit" if z <= WEIT_BIS else "radar"].get(z - 1, xq, yq)
    daten = {}
    if roh:
        if roh[:2] == b"\x1f\x8b":
            roh = gzip.decompress(roh)
        daten = mapbox_vector_tile.decode(roh, default_options={"y_coord_down": True})
    e = sortiere(daten, z)
    mass = []
    for x, y in ziele:
        d = f"ergebnis/karte/{z}/{x}"
        os.makedirs(d, exist_ok=True)
        for ratio in (1, 2):
            datei = f"{d}/{y}{'@2x' if ratio == 2 else ''}.webp"
            zeichne(e, z, ratio, x % 2, y % 2).save(datei, "WEBP", quality=80)
            mass.append((z, ratio, os.path.getsize(datei)))
    return mass, roh is None, z


def main():
    if sys.argv[1] == "--gebiet-weit":
        print(",".join(f"{v:.4f}" for v in gebiet_weit()))
        return
    t0 = time.time()
    kacheln = {z: bereich_weit(z) for z in range(6, WEIT_BIS + 1)}
    kacheln.update({z: bereich(box, z) for z, box in STUFEN.items()})
    quellen = collections.defaultdict(list)
    for z, liste in kacheln.items():
        for _, x, y in liste:
            quellen[(z, x // 2, y // 2)].append((x, y))

    summe = collections.defaultdict(lambda: {"zahl": 0, "bytes": 0, "belegt_4k": 0})
    fehlend = collections.Counter()
    with mp.Pool(os.cpu_count(), initializer=start, initargs=(sys.argv[1], sys.argv[2])) as pool:
        for mass, leer, z in pool.imap_unordered(arbeite, quellen.items(), chunksize=4):
            fehlend[z] += leer
            for zz, ratio, n in mass:
                s = summe[(zz, ratio)]
                s["zahl"] += 1
                s["bytes"] += n
                s["belegt_4k"] += -(-n // 4096) * 4096

    bericht = {
        "gebiet_9_11": GEBIET, "schweiz_12_13": SCHWEIZ, "gebiet_6_8": [round(v, 2) for v in gebiet_weit()],
        "bildschirm_6_8": SCHIRM, "sekunden": round(time.time() - t0), "kerne": os.cpu_count(),
        "auszug_bytes": {"radar": os.path.getsize(sys.argv[1]), "weit": os.path.getsize(sys.argv[2])},
        "summe": {k: sum(v[k] for v in summe.values()) for k in ("zahl", "bytes", "belegt_4k")},
        "stufen": [{"stufe": z, "faktor": r, "kachel_x": [min(k[1] for k in kacheln[z]), max(k[1] for k in kacheln[z])],
                    "kachel_y": [min(k[2] for k in kacheln[z]), max(k[2] for k in kacheln[z])], **summe[(z, r)]}
                   for z, r in sorted(summe)],
        "quellkacheln_ohne_daten": dict(fehlend),
    }
    json.dump(bericht, open("ergebnis/messung.json", "w"), indent=1)
    print(json.dumps(bericht["summe"]), "fertig in", bericht["sekunden"], "s")


if __name__ == "__main__":
    main()
