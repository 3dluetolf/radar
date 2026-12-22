"""Startet das unveraenderte veroeffentlichen.py und bricht vor dem n-ten schreibenden Schritt hart ab (nur Test)."""
import io, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import veroeffentlichen as v

N, HALB, zaehler, original = int(os.environ["TEST_ABBRUCH"]), os.environ.get("TEST_HALB"), [0], v.schreibend

def schreibend(c, befehl, *a):
    zaehler[0] += 1
    if zaehler[0] == N:
        if HALB and befehl == "putfo":                       # halbe Datei hinterlassen
            d = a[0].read()
            original(c, befehl, io.BytesIO(d[: len(d) // 2]), *a[1:])
        os._exit(3)
    return original(c, befehl, *a)

v.schreibend = schreibend
sys.exit(v.main(*sys.argv[1:]))
