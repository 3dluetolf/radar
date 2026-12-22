"""Zahl und Groesse der Bilder echter Bauten und wie viele sich von Bau zu Bau aendern."""
import json, os, sys, datetime as dt
vor = None
for q in sys.argv[1:]:
    m = json.load(open(q + "/frames.json")); b = {f["file"] for f in m["frames"]} | set(m["hail"]["files"].values()); g = {n: os.path.getsize(f"{q}/{n}") for n in b}
    art = {a: [g[n] for n in b if n.startswith(f"g/{a}_")] for a in "rfh"}; t = dt.datetime.fromtimestamp(m["v"], dt.timezone.utc).strftime("%H:%M:%S")
    neu = "" if vor is None else f"; neu gegenueber dem vorherigen Bau: {len(b - vor[0])} Bilder mit {sum(g[n] for n in b - vor[0]) / 1e6:.2f} MB, feste Dateien {[n for n, h in m['dateien'].items() if vor[1].get(n) != h]}"
    print(f"MESSUNG Bau {t} UTC: " + ", ".join(f"{a}: {len(v)} Bilder, {min(v) / 1e3:.0f} bis {max(v) / 1e3:.0f} kB" for a, v in art.items() if v) + f"; zusammen {sum(g.values()) / 1e6:.2f} MB; Manifest {os.path.getsize(q + '/frames.json') / 1e3:.1f} kB{neu}")
    vor = (b, m["dateien"])
