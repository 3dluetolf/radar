#!/usr/bin/env python3
"""MUSTER (RADAR-KARTE-01): helle Hintergrundkarte ohne Schrift aus einem Protomaps-Auszug.

Rechnet Rasterkacheln (256 und 512 px) wie Leaflet sie laedt, misst Zahl und Groesse und
legt nur die Kacheln der Musteransichten unter ergebnis/kacheln/ ab. Nichts wird live.
Aufruf: python3 rendern.py radar.pmtiles
"""
import collections, gzip, io, json, math, multiprocessing as mp, os, sys, time

import cairocffi as cairo
import mapbox_vector_tile
import numpy as np
from PIL import Image
from pmtiles.reader import MmapSource, Reader

GEBIET = (2.6, 43.6, 12.5, 49.5)            # West, Sued, Ost, Nord (Radargebiet)
SCHWEIZ = (5.85, 45.75, 10.6, 47.9)         # Schweiz mit schmalem Rand, fuer Stufe 12 und 13
STUFEN = {z: GEBIET for z in range(6, 12)}
STUFEN.update({12: SCHWEIZ, 13: SCHWEIZ})

# Ansichten des Musters: (Breite, Laenge, Stufe Computer, Stufe Handy)
ANSICHTEN = {
    "schweiz": (46.80, 8.23, 8, 7),
    "oberland": (46.62, 7.95, 10, 10),
    "interlaken": (46.686, 7.863, 13, 13),
    "ausland": (47.95, 7.90, 9, 9),
}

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


def ansicht_kacheln():
    """Kacheln, die die Musteransichten brauchen (mit reichlich Rand)."""
    out = set()
    for lat, lon, z_pc, z_handy in ANSICHTEN.values():
        for z, w, h in ((z_pc, 1440, 900), (z_handy, 390, 844)):
            n = 2 ** z * 256
            px = (lon + 180) / 360 * n
            py = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
            for x in range(int((px - w / 2 - 300) // 256), int((px + w / 2 + 300) // 256) + 1):
                for y in range(int((py - h / 2 - 450) // 256), int((py + h / 2 + 450) // 256) + 1):
                    out.add((z, x, y))
    return out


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


def feste_palette():
    """Eine einzige Palette fuer alle Kacheln. Sonst faerbt jede Kachel das Land leicht anders."""
    basis = [tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in FARBE.values()]
    farben = list(basis)
    paare = [("land", n) for n in FARBE if n != "land"]
    paare += [("wald", n) for n in ("wasser", "strasse", "rand", "strasse_fein", "grenze_land",
                                    "grenze_kanton", "gletscher", "siedlung", "ufer")]
    paare += [("siedlung", n) for n in ("strasse", "rand", "wasser")]
    paare += [("wasser", "grenze_land"), ("wasser", "strasse"), ("gletscher", "grenze_land")]
    namen = list(FARBE)
    for anteil in (0.5, 0.25, 0.75):
        for a, b in paare:
            x, y = basis[namen.index(a)], basis[namen.index(b)]
            m = tuple(round(x[k] + (y[k] - x[k]) * anteil) for k in range(3))
            if len(farben) < 128 and all(max(abs(m[k] - f[k]) for k in range(3)) >= 5 for f in farben):
                farben.append(m)
    return farben


PALETTE = feste_palette()
PAL_NP = np.array(PALETTE, dtype=np.int32)


def quantisiere(bild):
    """Jede Farbe exakt auf die naechste Palettenfarbe (Pillow rundet dabei zu grob)."""
    a = np.asarray(bild, dtype=np.int32)
    schluessel = (a[..., 0] << 16) | (a[..., 1] << 8) | a[..., 2]
    u, zurueck = np.unique(schluessel.ravel(), return_inverse=True)
    farben = np.stack([u >> 16, (u >> 8) & 255, u & 255], 1)
    index = ((farben[:, None, :] - PAL_NP[None]) ** 2).sum(2).argmin(1).astype(np.uint8)
    out = Image.frombytes("P", bild.size, index[zurueck].tobytes())
    out.putpalette([v for f in PALETTE for v in f])
    return out


def kodiere(bild):
    out = {}
    for name, b, opt in (
        ("png8", quantisiere(bild), {"format": "PNG"}),
        ("webp", bild, {"format": "WEBP", "lossless": True}),
        ("webp80", bild, {"format": "WEBP", "quality": 80}),
    ):
        puffer = io.BytesIO()
        b.save(puffer, **opt)
        out[name] = puffer.getvalue()
    return out


LESER = None


def start(pfad_pm):
    global LESER
    LESER = Reader(MmapSource(open(pfad_pm, "rb")))


def arbeite(auftrag):
    (z, xq, yq), ziele, muster = auftrag      # ziele: Ausgabekacheln (x, y) dieser Quellkachel
    roh = LESER.get(z - 1, xq, yq)
    daten = {}
    if roh:
        if roh[:2] == b"\x1f\x8b":
            roh = gzip.decompress(roh)
        daten = mapbox_vector_tile.decode(roh, default_options={"y_coord_down": True})
    e = sortiere(daten, z)
    arten = collections.Counter((n, f["properties"].get("kind")) for n, l in daten.items()
                                if n in ("landuse", "water", "roads", "boundaries") for f in l["features"])
    mass, proben = [], []
    for x, y, zaehlen in ziele:
        for ratio in (1, 2):
            bytes_ = kodiere(zeichne(e, z, ratio, x % 2, y % 2))
            if zaehlen:
                mass.append((z, ratio, {k: len(v) for k, v in bytes_.items()}))
            if (z, x, y) in muster:
                proben.append((z, x, y, ratio, bytes_["png8"]))
    return mass, proben, roh is None, z, arten


def main():
    pm = sys.argv[1]
    t0 = time.time()
    muster = ansicht_kacheln()
    quellen = collections.defaultdict(dict)
    for z, box in STUFEN.items():
        for _, x, y in bereich(box, z):
            quellen[(z, x // 2, y // 2)][(x, y)] = True
    for z, x, y in muster:
        quellen[(z, x // 2, y // 2)].setdefault((x, y), False)
    auftraege = [(q, [(x, y, c) for (x, y), c in ziele.items()], muster) for q, ziele in quellen.items()]

    summe = collections.defaultdict(lambda: collections.defaultdict(int))
    fehlend, arten = collections.Counter(), collections.defaultdict(collections.Counter)
    os.makedirs("ergebnis/kacheln", exist_ok=True)
    with mp.Pool(os.cpu_count(), initializer=start, initargs=(pm,)) as pool:
        for mass, proben, leer, z, a in pool.imap_unordered(arbeite, auftraege, chunksize=4):
            fehlend[z] += leer
            arten[z].update(a)
            for zz, ratio, gr in mass:
                s = summe[(zz, ratio)]
                s["zahl"] += 1
                for k, n in gr.items():
                    s[k] += n
                    s[k + "_bloecke4k"] += -(-n // 4096) * 4096
            for zz, x, y, ratio, inhalt in proben:
                d = f"ergebnis/kacheln/{zz}/{x}"
                os.makedirs(d, exist_ok=True)
                open(f"{d}/{y}{'@2x' if ratio == 2 else ''}.png", "wb").write(inhalt)

    bericht = {
        "gebiet": GEBIET, "schweiz_12_13": SCHWEIZ, "sekunden": round(time.time() - t0),
        "kerne": os.cpu_count(), "auszug_bytes": os.path.getsize(pm),
        "stufen": [{"stufe": z, "faktor": r, **summe[(z, r)]} for z, r in sorted(summe)],
        "quellkacheln_ohne_daten": dict(fehlend),
        "arten_je_stufe": {z: {f"{n}/{k}": v for (n, k), v in c.most_common()} for z, c in sorted(arten.items())},
    }
    json.dump(bericht, open("ergebnis/messung.json", "w"), indent=1)
    print("fertig in", bericht["sekunden"], "s")


if __name__ == "__main__":
    main()
