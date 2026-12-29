"""Turn the Karnataka district GeoJSON into the small SVG path file the home page map draws.

Source (Census 2011 district boundaries):
  https://cdn.jsdelivr.net/gh/udit-001/india-maps-data@2884453/geojson/states/karnataka.geojson
Run:  python scripts/gen_karnataka_map.py karnataka.geojson
"""
import json
import math
import sys
from pathlib import Path

# GeoJSON spelling -> spelling in our location table
RENAME = {"Bagalkote": "Bagalkot", "Davanagere": "Davangere",
          "Chamarajanagara": "Chamarajanagar", "Mysuru": "Mysore"}
HEIGHT = 1000
# Bengaluru Rural wraps around Urban, so its centroid label sits on the boundary between them
NUDGE = {"Bengaluru Rural": (-6, -16)}


def main(src):
    features = json.loads(Path(src).read_text(encoding="utf-8"))["features"]
    rings = {}
    for f in features:
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        name = f["properties"]["district"]
        rings[RENAME.get(name, name)] = [p[0] for p in polys]

    points = [pt for rs in rings.values() for r in rs for pt in r]
    squeeze = math.cos(math.radians(15))  # a degree of longitude is shorter than one of latitude
    west, north = min(p[0] for p in points), max(p[1] for p in points)
    scale = HEIGHT / (north - min(p[1] for p in points))

    def project(ring):
        out = []
        for lon, lat in ring:
            pt = (round((lon - west) * squeeze * scale), round((north - lat) * scale))
            if not out or pt != out[-1]:  # rounding to whole units is all the simplification needed
                out.append(pt)
        return out

    def area_centroid(r):
        a = cx = cy = 0
        for (x0, y0), (x1, y1) in zip(r, r[1:] + r[:1]):
            c = x0 * y1 - x1 * y0
            a, cx, cy = a + c, cx + (x0 + x1) * c, cy + (y0 + y1) * c
        return (abs(a), round(cx / (3 * a)), round(cy / (3 * a))) if a else (0, *r[0])

    districts, width = [], 0
    for name, rs in rings.items():
        shapes = [s for s in map(project, rs) if len(s) > 3]  # drop slivers that round away to nothing
        width = max(width, max(x for s in shapes for x, _ in s))
        _, x, y = max(area_centroid(s) for s in shapes)
        d = "".join("M" + "L".join(f"{a} {b}" for a, b in s) + "Z" for s in shapes)
        dx, dy = NUDGE.get(name, (0, 0))
        districts.append({"name": name, "d": d, "x": x + dx, "y": y + dy})

    out = Path(__file__).resolve().parent.parent / "frontend" / "src" / "karnataka.json"
    out.write_text(json.dumps({"width": width, "height": HEIGHT, "districts": districts},
                              separators=(",", ":")), encoding="utf-8")
    assert len(districts) == 30, len(districts)
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main(sys.argv[1])
