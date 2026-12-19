#!/usr/bin/env python3
"""Build the GRIDMIND full-city, six-tier Greater Chennai power network.

The builder ingests live OpenStreetMap power infrastructure from the Overpass
API (with graceful fallback to the verified TANTRANSCO / TANGEDCO catalog),
clips every feature to the authentic 254-vertex Greater Chennai boundary, and
emits the static JavaScript dataset consumed by ``website/playground/``.

Run with:
    .venv/bin/python scripts/build_chennai_massive_grid.py
"""

from __future__ import annotations

import hashlib
import heapq
import json
import math
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
GRID_JS = ROOT / "website" / "playground" / "chennai_grid_data.js"
OUT_JS = ROOT / "website" / "playground" / "chennai_distribution_data.js"

USER_AGENT = "Mozilla/5.0 (compatible; GRIDMIND-GIS-Builder/6.2)"
OVERPASS_MIRRORS = (
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
# Extra community mirrors are only tried after the three canonical mirrors fail.
OVERPASS_FALLBACK_MIRRORS = ("https://maps.mail.ru/osm/tools/overpass/api/interpreter",)
OVERPASS_QUERY = """[out:json][timeout:45];
(
  node["power"~"^(plant|generator|substation|transformer|switch)$"](12.850,80.090,13.240,80.335);
  way["power"~"^(plant|generator|substation|transformer|line|cable|minor_line)$"](12.850,80.090,13.240,80.335);
  relation["power"~"^(plant|substation|line)$"](12.850,80.090,13.240,80.335);
);
out body center geom;
"""
OVERPASS_ATTEMPTS_PER_MIRROR = 3
OVERPASS_CACHE = Path("/tmp/opencode/gridmind_chennai_overpass_snapshot.json")

METERED = "Metered — Ecrio iota-e"
UNMETERED = "Unmetered — M4 WLS"

M_PER_DEG_LAT = 110700.0
M_PER_DEG_LNG = 111320.0 * math.cos(math.radians(13.07))
CITY_CENTROID: tuple[float, float] = (80.2145, 13.0660)

Pt = tuple[float, float]
Node = dict[str, Any]
Edge = dict[str, Any]
Js = dict[str, Any]


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def round6(value: float) -> float:
    return round(value, 6)


def round_pt(pt: Pt) -> Pt:
    return (round6(pt[0]), round6(pt[1]))


def haversine_m(a: Pt, b: Pt) -> float:
    lng1, lat1 = math.radians(a[0]), math.radians(a[1])
    lng2, lat2 = math.radians(b[0]), math.radians(b[1])
    dlng = lng2 - lng1
    dlat = lat2 - lat1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * 6371000.0 * math.asin(min(1.0, math.sqrt(h)))


def local_xy(pt: Pt, origin: Pt) -> tuple[float, float]:
    return ((pt[0] - origin[0]) * M_PER_DEG_LNG, (pt[1] - origin[1]) * M_PER_DEG_LAT)


def dist_point_seg_m(p: Pt, a: Pt, b: Pt) -> float:
    ax, ay = local_xy(a, p)
    bx, by = local_xy(b, p)
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / denom))
    return math.hypot(ax + t * dx, ay + t * dy)


def pip(lng: float, lat: float, ring: list[Pt]) -> bool:
    inside = False
    n = len(ring)
    for i in range(n - 1):
        xi, yi = ring[i]
        xj, yj = ring[i + 1]
        if (yi > lat) != (yj > lat) and lng < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
    return inside


def point_in_ring(pt: Pt, ring: list[Pt]) -> bool:
    return pip(pt[0], pt[1], ring)


def dist_to_boundary_m(pt: Pt, ring: list[Pt]) -> float:
    best = float("inf")
    for i in range(len(ring) - 1):
        d = dist_point_seg_m(pt, ring[i], ring[i + 1])
        if d < best:
            best = d
    return best


def segment_inside(a: Pt, b: Pt, ring: list[Pt], step_m: float = 20.0) -> bool:
    if not point_in_ring(a, ring) or not point_in_ring(b, ring):
        return False
    dist = haversine_m(a, b)
    steps = max(1, int(dist / step_m))
    for k in range(1, steps):
        t = k / steps
        if not point_in_ring((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), ring):
            return False
    return True


def polyline_inside(points: list[Pt], ring: list[Pt], step_m: float = 20.0) -> bool:
    if len(points) < 2:
        return False
    for i in range(len(points) - 1):
        if not segment_inside(points[i], points[i + 1], ring, step_m):
            return False
    return True


def snap_inside(pt: Pt, ring: list[Pt], margin_m: float = 60.0) -> Pt:
    if point_in_ring(pt, ring) and dist_to_boundary_m(pt, ring) >= margin_m:
        return round_pt(pt)
    # Move toward the city centroid until we enter the eroded boundary.
    for t_num in range(1, 801):
        t = t_num / 800.0
        cand = (
            pt[0] + (CITY_CENTROID[0] - pt[0]) * t,
            pt[1] + (CITY_CENTROID[1] - pt[1]) * t,
        )
        if point_in_ring(cand, ring) and dist_to_boundary_m(cand, ring) >= margin_m:
            return round_pt(cand)
    # Coarse deterministic scan around the original point as a fallback.
    for radius in range(1, 60):
        step = radius * 0.0015
        for k in range(16):
            ang = k * math.pi / 8.0
            cand = (pt[0] + math.cos(ang) * step, pt[1] + math.sin(ang) * step)
            if point_in_ring(cand, ring) and dist_to_boundary_m(cand, ring) >= margin_m:
                return round_pt(cand)
    # Last resort: reduce margin until a point is found.
    if margin_m > 10.0:
        return snap_inside(pt, ring, margin_m / 2.0)
    return round_pt(CITY_CENTROID)


def load_boundary() -> list[Pt]:
    text = GRID_JS.read_text(encoding="utf-8")
    match = re.search(r"const CHENNAI_BOUNDARY = \[(.*?)\n  \];", text, re.S)
    if match is None:
        raise SystemExit("Could not locate CHENNAI_BOUNDARY in chennai_grid_data.js")
    pairs = re.findall(r"\[\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\]", match.group(1))
    ring = [(float(a), float(b)) for a, b in pairs]
    if len(ring) < 100 or ring[0] != ring[-1]:
        raise SystemExit("CHENNAI_BOUNDARY is not a closed ring of at least 100 vertices")
    return ring


def bisect_inside(inside_pt: Pt, outside_pt: Pt, ring: list[Pt]) -> Pt:
    lo = 0.0
    hi = 1.0
    for _ in range(22):
        mid = (lo + hi) / 2.0
        cand = (
            inside_pt[0] + (outside_pt[0] - inside_pt[0]) * mid,
            inside_pt[1] + (outside_pt[1] - inside_pt[1]) * mid,
        )
        if point_in_ring(cand, ring):
            lo = mid
        else:
            hi = mid
    return round_pt(
        (
            inside_pt[0] + (outside_pt[0] - inside_pt[0]) * lo,
            inside_pt[1] + (outside_pt[1] - inside_pt[1]) * lo,
        )
    )


def decimate(points: list[Pt], min_m: float = 12.0) -> list[Pt]:
    if len(points) <= 2:
        return [round_pt(p) for p in points]
    out: list[Pt] = [round_pt(points[0])]
    last = points[0]
    for pt in points[1:-1]:
        if haversine_m(last, pt) >= min_m:
            out.append(round_pt(pt))
            last = pt
    if haversine_m(out[-1], points[-1]) > 0.5:
        out.append(round_pt(points[-1]))
    if len(out) == 1:
        out.append(round_pt(points[-1]))
    return out


def clip_polyline(points: list[Pt], ring: list[Pt]) -> list[list[Pt]]:
    """Clip a polyline to the interior of the Chennai boundary polygon."""
    parts: list[list[Pt]] = []
    current: list[Pt] = []
    for i in range(len(points) - 1):
        a = points[i]
        b = points[i + 1]
        ina = point_in_ring(a, ring)
        inb = point_in_ring(b, ring)
        if ina and inb:
            if not current:
                current = [a]
            current.append(b)
        elif ina and not inb:
            if not current:
                current = [a]
            current.append(bisect_inside(a, b, ring))
            if len(current) >= 2:
                parts.append(decimate(current))
            current = []
        elif not ina and inb:
            edge = bisect_inside(b, a, ring)
            current = [edge, b] if edge != b else [b]
        elif current:
            if len(current) >= 2:
                parts.append(decimate(current))
            current = []
    if len(current) >= 2:
        parts.append(decimate(current))
    return [part for part in parts if len(part) >= 2]


# ---------------------------------------------------------------------------
# Overpass ingestion
# ---------------------------------------------------------------------------
def fetch_overpass() -> tuple[Js | None, dict[str, Any]]:
    logs: list[str] = []
    meta: dict[str, Any] = {
        "status": "fallback",
        "mirror": None,
        "attempts": [],
        "rawElements": 0,
        "insideElements": 0,
    }
    for mirror in (*OVERPASS_MIRRORS, *OVERPASS_FALLBACK_MIRRORS):
        attempts = OVERPASS_ATTEMPTS_PER_MIRROR if mirror in OVERPASS_MIRRORS else 1
        for attempt in range(1, attempts + 1):
            started = time.time()
            payload = urllib.parse.urlencode({"data": OVERPASS_QUERY}).encode("utf-8")
            request = urllib.request.Request(
                mirror,
                data=payload,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=45) as response:
                    body = response.read()
                elapsed = round(time.time() - started, 2)
                if not body.lstrip().startswith(b"{"):
                    logs.append(f"{mirror} attempt {attempt}: non-JSON response ({elapsed}s)")
                    meta["attempts"].append(
                        {"mirror": mirror, "attempt": attempt, "ok": False, "ms": elapsed}
                    )
                    time.sleep(1.0)
                    continue
                parsed = cast(Js, json.loads(body))
                elements = parsed.get("elements")
                if not isinstance(elements, list):
                    raise ValueError("missing elements array")
                meta["attempts"].append(
                    {"mirror": mirror, "attempt": attempt, "ok": True, "ms": elapsed}
                )
                meta["status"] = "ok"
                meta["mirror"] = mirror
                meta["source"] = "live"
                meta["rawElements"] = len(elements)
                try:
                    OVERPASS_CACHE.parent.mkdir(parents=True, exist_ok=True)
                    OVERPASS_CACHE.write_text(
                        json.dumps(parsed, separators=(",", ":")), encoding="utf-8"
                    )
                except OSError:
                    pass
                return parsed, meta
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
                elapsed = round(time.time() - started, 2)
                logs.append(f"{mirror} attempt {attempt}: {type(exc).__name__}: {exc}")
                meta["attempts"].append(
                    {"mirror": mirror, "attempt": attempt, "ok": False, "ms": elapsed}
                )
                time.sleep(1.0)
    meta["errors"] = logs[-9:]
    # Graceful cache reuse: the live mirrors are flaky, so reuse the last real
    # Overpass snapshot if one exists, recording that provenance honestly.
    try:
        if OVERPASS_CACHE.exists():
            cached = cast(Js, json.loads(OVERPASS_CACHE.read_text(encoding="utf-8")))
            elements_cached = cached.get("elements")
            if isinstance(elements_cached, list) and elements_cached:
                meta["status"] = "ok"
                meta["mirror"] = f"cache:{OVERPASS_CACHE}"
                meta["source"] = "cached-snapshot"
                meta["rawElements"] = len(elements_cached)
                meta["note"] = "live Overpass mirrors failed; reused last fetched snapshot"
                return cached, meta
    except (OSError, ValueError):
        pass
    return None, meta


def normalise_operator(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.upper()
    if "TANTRANSCO" in text or "TRANSMISSION CORPORATION" in text:
        return "TANTRANSCO"
    if "TANGEDCO" in text or "TNEB" in text:
        return "TANGEDCO"
    if "NTPC" in text or "NTECL" in text:
        return "NTPC"
    if "TNPGCL" in text:
        return "TNPGCL"
    return raw.strip()[:42]


_NAME_STOPWORDS = {
    "station",
    "substation",
    "sub",
    "power",
    "plant",
    "thermal",
    "electricity",
    "distribution",
    "traction",
    "electric",
    "grid",
    "yard",
    "sector",
}


def name_tokens(raw: str | None) -> set[str]:
    if not raw:
        return set()
    words = re.findall(r"[a-z]{4,}", raw.lower())
    return {w for w in words if w not in _NAME_STOPWORDS}


def names_compatible(osm_name: str | None, node_name: str) -> bool:
    a = name_tokens(osm_name)
    b = name_tokens(node_name)
    if not a or not b:
        return False
    for x in a:
        if x in b:
            return True
        for y in b:
            if len(x) >= 5 and len(y) >= 5 and SequenceMatcher(None, x, y).ratio() >= 0.84:
                return True
    return False


def voltage_candidates(
    volts: list[int], catalog_ids: list[str], nodes: dict[str, Node]
) -> list[str]:
    if not volts:
        return list(catalog_ids)
    if 400 in volts:
        return [
            nid
            for nid in catalog_ids
            if nodes[nid]["kind"] in ("power_plant", "eht_gate", "substation_400")
            or "400" in str(nodes[nid]["voltage"])
        ]
    if 230 in volts:
        return [
            nid
            for nid in catalog_ids
            if nodes[nid]["kind"] in ("substation_400", "substation_230")
            or "230" in str(nodes[nid]["voltage"])
        ]
    if 110 in volts:
        return [
            nid
            for nid in catalog_ids
            if nodes[nid]["kind"] in ("substation_230", "substation_110", "power_plant")
            or "110" in str(nodes[nid]["voltage"])
        ]
    return [
        nid
        for nid in catalog_ids
        if nodes[nid]["kind"] in ("substation_110", "distribution_33")
        or "33" in str(nodes[nid]["voltage"])
    ]


def parse_voltages(raw: str | None) -> list[int]:
    if not raw:
        return []
    values: set[int] = set()
    for token in re.split(r"[;,]", raw):
        token = token.strip()
        if not token:
            continue
        try:
            volts = float(token)
        except ValueError:
            continue
        if volts <= 0:
            continue
        kv = round(volts / 1000.0) if volts > 1000 else round(volts)
        if kv == 220:
            kv = 230
        values.add(int(kv))
    return sorted(values)


def element_point(el: Js) -> Pt | None:
    if "lat" in el and "lon" in el:
        return (float(el["lon"]), float(el["lat"]))
    center = el.get("center")
    if isinstance(center, dict):
        return (float(center["lon"]), float(center["lat"]))
    geom = el.get("geometry")
    if isinstance(geom, list) and geom:
        pts = cast(list[dict[str, Any]], geom)
        return (
            sum(float(p["lon"]) for p in pts) / len(pts),
            sum(float(p["lat"]) for p in pts) / len(pts),
        )
    return None


def element_geometry(el: Js) -> list[Pt]:
    geom = el.get("geometry")
    if not isinstance(geom, list):
        return []
    return [(float(p["lon"]), float(p["lat"])) for p in cast(list[dict[str, Any]], geom)]


# ---------------------------------------------------------------------------
# Verified TANTRANSCO / TANGEDCO Chennai catalog
# ---------------------------------------------------------------------------
ZONES: list[tuple[str, str, Pt]] = [
    ("Z01", "Thiruvottiyur", (80.3010, 13.1620)),
    ("Z02", "Manali", (80.2685, 13.1865)),
    ("Z03", "Madhavaram", (80.2315, 13.1485)),
    ("Z04", "Tondiarpet", (80.2785, 13.1180)),
    ("Z05", "Royapuram", (80.2902, 13.1128)),
    ("Z06", "Thiru-Vi-Ka Nagar", (80.2253, 13.1075)),
    ("Z07", "Ambattur", (80.1610, 13.0965)),
    ("Z08", "Anna Nagar", (80.2078, 13.0891)),
    ("Z09", "Teynampet", (80.2435, 13.0605)),
    ("Z10", "Kodambakkam", (80.2245, 13.0525)),
    ("Z11", "Valasaravakkam", (80.1755, 13.0415)),
    ("Z12", "Alandur", (80.1990, 13.0025)),
    ("Z13", "Adyar", (80.2565, 13.0065)),
    ("Z14", "Perungudi", (80.2465, 12.9655)),
    ("Z15", "Sholinganallur", (80.2240, 12.8960)),
]

PLANT_DEFS: list[tuple[str, str, str, Pt, str, str, str, str, str, int]] = [
    (
        "GM-PL-01",
        "NCTPS Stage I & II Thermal Power Station",
        "NCTPS · Ennore",
        (80.3265, 13.2015),
        "1,830 MW",
        "400/230 kV",
        "Thermal Power Plant",
        "Coal · TNPGCL · Ennore coast",
        "TNPGCL",
        1,
    ),
    (
        "GM-PL-02",
        "NTPC Vallur Thermal Infeed Terminal",
        "Vallur · 1,500 MW",
        (80.3040, 13.2260),
        "1,500 MW",
        "400 kV",
        "Thermal Infeed Terminal",
        "NTPC-TNPGCL · 3 x 500 MW",
        "NTPC",
        1,
    ),
    (
        "GM-PL-03",
        "Basin Bridge Gas Turbine Power Station",
        "Basin Bridge GT",
        (80.2694, 13.0986),
        "120 MW",
        "110/33 kV",
        "Gas Turbine Power Plant",
        "TNEB gas / naphtha · Synchronous condenser",
        "TANGEDCO",
        3,
    ),
    (
        "GM-PL-04",
        "Manali Industrial Cogen & Refinery Captive Plant",
        "Manali Cogen",
        (80.2640, 13.1665),
        "180 MW",
        "230/110 kV",
        "Industrial Cogen Plant",
        "Captive cogen · Manali refinery corridor",
        "TANGEDCO",
        2,
    ),
    (
        "GM-GT-01",
        "Alamathy 400 kV Northwest Grid Infeed Gate",
        "Alamathy 400 kV Gate",
        (80.1350, 13.1520),
        "1,200 MVA",
        "400/230 kV",
        "EHT Grid Infeed Gate",
        "State grid import · Northwest corridor",
        "TANTRANSCO",
        1,
    ),
    (
        "GM-GT-02",
        "Sriperumbudur 400 kV West Grid Infeed Gate",
        "Sriperumbudur 400 kV Gate",
        (80.1050, 13.0380),
        "1,200 MVA",
        "400/230 kV",
        "EHT Grid Infeed Gate",
        "State grid import · West corridor",
        "TANTRANSCO",
        1,
    ),
]

SUB400_DEFS: list[tuple[str, str, str, Pt, str, str, int, str]] = [
    (
        "GM-400-01",
        "Manali 400/230/110/33/11 kV Substation",
        "Manali 400 kV",
        (80.2520, 13.1680),
        "630 MVA",
        "400/230/110/33/11 kV",
        1,
        "North EDC",
    ),
    (
        "GM-400-02",
        "Pulianthope 400/230 kV GIS Substation",
        "Pulianthope 400 kV GIS",
        (80.2610, 13.0975),
        "630 MVA",
        "400/230 kV · GIS",
        2,
        "Central EDC",
    ),
    (
        "GM-400-03",
        "Sholinganallur 400/230/110 kV Substation",
        "Sholinganallur 400 kV",
        (80.2280, 12.8990),
        "630 MVA",
        "400/230/110 kV",
        15,
        "South-II EDC",
    ),
]

SUB230_DEFS: list[tuple[str, str, str, Pt, str, str, int, str]] = [
    (
        "GM-230-01",
        "Tondiarpet 230/110 kV Substation",
        "Tondiarpet 230 kV",
        (80.2895, 13.1285),
        "315 MVA",
        "230/110 kV",
        4,
        "North EDC",
    ),
    (
        "GM-230-02",
        "Korattur / Ambattur 230/110 kV Substation",
        "Korattur 230 kV",
        (80.1545, 13.1143),
        "315 MVA",
        "230/110 kV",
        6,
        "West EDC",
    ),
    (
        "GM-230-03",
        "Koyambedu 230/110 kV Substation",
        "Koyambedu 230 kV",
        (80.1983, 13.0683),
        "315 MVA",
        "230/110 kV",
        7,
        "West EDC",
    ),
    (
        "GM-230-04",
        "Mylapore 230/110 kV Substation",
        "Mylapore 230 kV",
        (80.2700, 13.0384),
        "315 MVA",
        "230/110 kV",
        9,
        "Central EDC",
    ),
    (
        "GM-230-05",
        "Guindy 230/110 kV Substation",
        "Guindy 230 kV",
        (80.2120, 13.0083),
        "315 MVA",
        "230/110 kV",
        12,
        "South-I EDC",
    ),
    (
        "GM-230-06",
        "Taramani / OMR 230/110 kV Substation",
        "Taramani 230 kV",
        (80.2478, 12.9894),
        "315 MVA",
        "230/110 kV",
        13,
        "South-II EDC",
    ),
    (
        "GM-230-07",
        "Porur / Thiruverkadu 230/110 kV Substation",
        "Porur 230 kV",
        (80.1582, 13.0357),
        "315 MVA",
        "230/110 kV",
        11,
        "South-I EDC",
    ),
    (
        "GM-230-08",
        "Velachery / Pallikaranai 230/110 kV Substation",
        "Velachery 230 kV",
        (80.2185, 12.9610),
        "315 MVA",
        "230/110 kV",
        14,
        "South-II EDC",
    ),
]

# (name, short label, zone number 1-15, lng, lat)
SUB110_DEFS: list[tuple[str, str, int, float, float]] = [
    ("Thiruvottiyur 110 kV Substation", "Thiruvottiyur 110", 1, 80.3010, 13.1620),
    ("Wimco Nagar 110 kV Substation", "Wimco Nagar 110", 1, 80.3065, 13.1795),
    ("Ennore Port 110 kV Substation", "Ennore Port 110", 1, 80.3205, 13.2110),
    ("Manali New Town 110 kV Substation", "Manali New Town 110", 2, 80.2685, 13.1865),
    ("Mathur 110 kV Substation", "Mathur 110", 2, 80.2360, 13.1650),
    ("Madhavaram 110 kV Substation", "Madhavaram 110", 3, 80.2315, 13.1485),
    ("Puzhal 110 kV Substation", "Puzhal 110", 3, 80.2030, 13.1580),
    ("Retteri 110 kV Substation", "Retteri 110", 3, 80.2085, 13.1335),
    ("Korukkupet 110 kV Substation", "Korukkupet 110", 4, 80.2785, 13.1180),
    ("Vysarpadi 110 kV Substation", "Vysarpadi 110", 4, 80.2565, 13.1160),
    ("Kodungaiyur 110 kV Substation", "Kodungaiyur 110", 4, 80.2515, 13.1380),
    ("Royapuram 110 kV Substation", "Royapuram 110", 5, 80.2902, 13.1128),
    ("Park Town / Central 110 kV Substation", "Park Town 110", 5, 80.2760, 13.0840),
    ("Egmore 110 kV Substation", "Egmore 110", 5, 80.2629, 13.0755),
    ("Chintadripet 110 kV Substation", "Chintadripet 110", 5, 80.2705, 13.0740),
    ("Perambur 110 kV Substation", "Perambur 110", 6, 80.2253, 13.1075),
    ("Kolathur 110 kV Substation", "Kolathur 110", 6, 80.2130, 13.1240),
    ("Sembium 110 kV Substation", "Sembium 110", 6, 80.2365, 13.1145),
    ("Otteri 110 kV Substation", "Otteri 110", 6, 80.2515, 13.0920),
    ("Ambattur Industrial Estate 110 kV Substation", "Ambattur Ind 110", 7, 80.1610, 13.0965),
    ("Avadi 110 kV Substation", "Avadi 110", 7, 80.1050, 13.1140),
    ("Mogappair East 110 kV Substation", "Mogappair E 110", 7, 80.1765, 13.0840),
    ("Padi 110 kV Substation", "Padi 110", 7, 80.1865, 13.0955),
    ("Anna Nagar East 110 kV Substation", "Anna Nagar E 110", 8, 80.2078, 13.0891),
    ("Anna Nagar West 110 kV Substation", "Anna Nagar W 110", 8, 80.1930, 13.0870),
    ("Kilpauk 110 kV Substation", "Kilpauk 110", 8, 80.2410, 13.0815),
    ("Shenoy Nagar 110 kV Substation", "Shenoy Nagar 110", 8, 80.2265, 13.0780),
    ("Nungambakkam 110 kV Substation", "Nungambakkam 110", 9, 80.2435, 13.0605),
    ("Triplicane / Chepauk 110 kV Substation", "Triplicane 110", 9, 80.2785, 13.0600),
    ("Teynampet 110 kV Substation", "Teynampet 110", 9, 80.2515, 13.0410),
    ("Alwarpet 110 kV Substation", "Alwarpet 110", 9, 80.2560, 13.0335),
    ("T. Nagar 110 kV Substation", "T. Nagar 110", 10, 80.2375, 13.0427),
    ("Kodambakkam 110 kV Substation", "Kodambakkam 110", 10, 80.2245, 13.0525),
    ("Vadapalani 110 kV Substation", "Vadapalani 110", 10, 80.2120, 13.0510),
    ("Ashok Nagar 110 kV Substation", "Ashok Nagar 110", 10, 80.2125, 13.0370),
    ("Saidapet 110 kV Substation", "Saidapet 110", 10, 80.2235, 13.0215),
    ("Valasaravakkam 110 kV Substation", "Valasaravakkam 110", 11, 80.1755, 13.0415),
    ("Virugambakkam 110 kV Substation", "Virugambakkam 110", 11, 80.1915, 13.0525),
    ("Maduravoyal 110 kV Substation", "Maduravoyal 110", 11, 80.1645, 13.0665),
    ("Ramapuram 110 kV Substation", "Ramapuram 110", 11, 80.1815, 13.0305),
    ("Alandur / St. Thomas Mount 110 kV Substation", "Alandur 110", 12, 80.1990, 13.0025),
    ("Chennai Airport (MAA) 110 kV Substation", "MAA Airport 110", 12, 80.1693, 12.9900),
    ("Nanganallur 110 kV Substation", "Nanganallur 110", 12, 80.1895, 12.9820),
    ("Meenambakkam 110 kV Substation", "Meenambakkam 110", 12, 80.1765, 12.9885),
    ("Adyar 110 kV Substation", "Adyar 110", 13, 80.2565, 13.0065),
    ("Besant Nagar 110 kV Substation", "Besant Nagar 110", 13, 80.2665, 13.0005),
    ("Thiruvanmiyur 110 kV Substation", "Thiruvanmiyur 110", 13, 80.2595, 12.9830),
    ("Velachery 110 kV Substation", "Velachery 110", 13, 80.2210, 12.9790),
    ("IIT Madras / Kotturpuram 110 kV Substation", "IIT Madras 110", 13, 80.2415, 13.0145),
    ("Perungudi 110 kV Substation", "Perungudi 110", 14, 80.2465, 12.9655),
    ("Madipakkam 110 kV Substation", "Madipakkam 110", 14, 80.1990, 12.9630),
    ("Ullagaram 110 kV Substation", "Ullagaram 110", 14, 80.2060, 12.9710),
    ("Thoraipakkam 110 kV Substation", "Thoraipakkam 110", 14, 80.2360, 12.9410),
    ("Karapakkam 110 kV Substation", "Karapakkam 110", 15, 80.2295, 12.9195),
    ("Pallikaranai 110 kV Substation", "Pallikaranai 110", 15, 80.2070, 12.9365),
    ("Medavakkam / Perumbakkam 110 kV Substation", "Medavakkam 110", 15, 80.2020, 12.9055),
    ("Neelankarai ECR 110 kV Substation", "Neelankarai 110", 15, 80.2585, 12.9485),
    ("Semmencherry 110 kV Substation", "Semmencherry 110", 15, 80.2240, 12.8715),
]

# (name, short label, zone 1-15, lng, lat, capacity, capacity kVA)
DIST33_DEFS: list[tuple[str, str, int, float, float, str, int]] = [
    (
        "Thiruvottiyur 33/11 kV Distribution Yard",
        "Thiruvottiyur 33",
        1,
        80.299,
        13.165,
        "16 MVA",
        16000,
    ),
    (
        "Wimco Nagar 33/11 kV Distribution Yard",
        "Wimco Nagar 33",
        1,
        80.304,
        13.181,
        "16 MVA",
        16000,
    ),
    (
        "Manali New Town 33/11 kV Distribution Yard",
        "Manali New Town 33",
        2,
        80.266,
        13.183,
        "20 MVA",
        20000,
    ),
    ("Mathur 33/11 kV Distribution Yard", "Mathur 33", 2, 80.238, 13.162, "16 MVA", 16000),
    ("Madhavaram 33/11 kV Distribution Yard", "Madhavaram 33", 3, 80.229, 13.145, "20 MVA", 20000),
    ("Retteri 33/11 kV Distribution Yard", "Retteri 33", 3, 80.209, 13.132, "16 MVA", 16000),
    ("Korukkupet 33/11 kV Distribution Yard", "Korukkupet 33", 4, 80.275, 13.116, "20 MVA", 20000),
    (
        "Kodungaiyur 33/11 kV Distribution Yard",
        "Kodungaiyur 33",
        4,
        80.249,
        13.136,
        "20 MVA",
        20000,
    ),
    ("Royapuram 33/11 kV Distribution Yard", "Royapuram 33", 5, 80.292, 13.110, "20 MVA", 20000),
    (
        "Chintadripet 33/11 kV Distribution Yard",
        "Chintadripet 33",
        5,
        80.272,
        13.073,
        "16 MVA",
        16000,
    ),
    ("Perambur 33/11 kV Distribution Yard", "Perambur 33", 6, 80.228, 13.105, "20 MVA", 20000),
    ("Kolathur 33/11 kV Distribution Yard", "Kolathur 33", 6, 80.214, 13.122, "16 MVA", 16000),
    (
        "Ambattur Industrial 33/11 kV Distribution Yard",
        "Ambattur Ind 33",
        7,
        80.162,
        13.096,
        "31.5 MVA",
        31500,
    ),
    ("Mogappair 33/11 kV Distribution Yard", "Mogappair 33", 7, 80.178, 13.083, "20 MVA", 20000),
    (
        "Anna Nagar 33/11 kV Distribution Yard",
        "Anna Nagar 33",
        8,
        80.210,
        13.087,
        "31.5 MVA",
        31500,
    ),
    ("Kilpauk 33/11 kV Distribution Yard", "Kilpauk 33", 8, 80.239, 13.080, "20 MVA", 20000),
    ("Teynampet 33/11 kV Distribution Yard", "Teynampet 33", 9, 80.249, 13.040, "31.5 MVA", 31500),
    (
        "Nungambakkam 33/11 kV Distribution Yard",
        "Nungambakkam 33",
        9,
        80.243,
        13.060,
        "20 MVA",
        20000,
    ),
    ("T. Nagar 33/11 kV Distribution Yard", "T. Nagar 33", 10, 80.235, 13.041, "31.5 MVA", 31500),
    (
        "Kodambakkam 33/11 kV Distribution Yard",
        "Kodambakkam 33",
        10,
        80.222,
        13.052,
        "20 MVA",
        20000,
    ),
    (
        "Valasaravakkam 33/11 kV Distribution Yard",
        "Valasaravakkam 33",
        11,
        80.176,
        13.042,
        "20 MVA",
        20000,
    ),
    (
        "Virugambakkam 33/11 kV Distribution Yard",
        "Virugambakkam 33",
        11,
        80.191,
        13.052,
        "20 MVA",
        20000,
    ),
    ("Alandur 33/11 kV Distribution Yard", "Alandur 33", 12, 80.198, 13.003, "20 MVA", 20000),
    (
        "MAA Airport 33/11 kV Distribution Yard",
        "MAA Airport 33",
        12,
        80.172,
        12.987,
        "31.5 MVA",
        31500,
    ),
    ("Adyar 33/11 kV Distribution Yard", "Adyar 33", 13, 80.255, 13.006, "20 MVA", 20000),
    ("Velachery 33/11 kV Distribution Yard", "Velachery 33", 13, 80.221, 12.979, "20 MVA", 20000),
    ("Perungudi 33/11 kV Distribution Yard", "Perungudi 33", 14, 80.244, 12.964, "31.5 MVA", 31500),
    (
        "Thoraipakkam 33/11 kV Distribution Yard",
        "Thoraipakkam 33",
        14,
        80.238,
        12.942,
        "31.5 MVA",
        31500,
    ),
    (
        "Karapakkam 33/11 kV Distribution Yard",
        "Karapakkam 33",
        15,
        80.228,
        12.918,
        "31.5 MVA",
        31500,
    ),
    (
        "Semmencherry 33/11 kV Distribution Yard",
        "Semmencherry 33",
        15,
        80.226,
        12.878,
        "20 MVA",
        20000,
    ),
    (
        "Ambattur Industrial Estate 33/11 kV Yard",
        "Ambattur Estate 33",
        7,
        80.152,
        13.082,
        "31.5 MVA",
        31500,
    ),
    (
        "Guindy Industrial Estate 33/11 kV Yard",
        "Guindy Estate 33",
        12,
        80.198,
        13.010,
        "31.5 MVA",
        31500,
    ),
    ("Tidel Park 33/11 kV Yard", "Tidel Park 33", 14, 80.245, 12.978, "31.5 MVA", 31500),
    ("IIT Madras 33/11 kV Yard", "IIT Madras 33", 13, 80.241, 13.014, "20 MVA", 20000),
    ("RGGGH Hospital 33/11 kV Yard", "RGGGH 33", 9, 80.278, 13.079, "20 MVA", 20000),
]

# (id, name, short label, lng, lat, kind, voltage, capacity, source)
DER_DEFS: list[tuple[str, str, str, float, float, str, str, str, str]] = [
    (
        "GM-SOL-01",
        "MAA Airport Solar PV Farm",
        "MAA Solar 8.5 MW",
        80.1650,
        12.9610,
        "solar",
        "33 kV",
        "8.5 MW",
        "solar",
    ),
    (
        "GM-SOL-02",
        "Tidel / OMR Commercial Solar Cluster",
        "OMR Solar 7.2 MW",
        80.2450,
        12.9270,
        "solar",
        "33 kV",
        "7.2 MW",
        "solar",
    ),
    (
        "GM-SOL-03",
        "Ambattur Industrial Rooftop PV",
        "Ambattur Rooftop PV 6.4 MW",
        80.1525,
        13.0825,
        "solar",
        "33 kV",
        "6.4 MW",
        "solar",
    ),
    (
        "GM-SOL-04",
        "Koyambedu Market Rooftop PV",
        "Koyambedu Rooftop PV 4.8 MW",
        80.1940,
        13.0710,
        "solar",
        "33 kV",
        "4.8 MW",
        "solar",
    ),
    (
        "GM-SOL-05",
        "IIT Madras Campus Solar PV",
        "IIT Madras PV 3.5 MW",
        80.2415,
        13.0145,
        "solar",
        "11 kV",
        "3.5 MW",
        "solar",
    ),
    (
        "GM-SOL-06",
        "Sholinganallur IT Park Solar PV",
        "Sholinganallur IT PV 5.6 MW",
        80.2290,
        12.9020,
        "solar",
        "33 kV",
        "5.6 MW",
        "solar",
    ),
    (
        "GM-WND-01",
        "Ennore Coastal Wind Array",
        "Ennore Wind 6.1 MW · 65 m",
        80.3220,
        13.2170,
        "wind",
        "33 kV",
        "6.1 MW",
        "wind",
    ),
    (
        "GM-WND-02",
        "Royapuram Port Wind Turbine",
        "Royapuram Wind 3.2 MW",
        80.2990,
        13.1310,
        "wind",
        "11 kV",
        "3.2 MW",
        "wind",
    ),
    (
        "GM-ESS-01",
        "Ambattur Containerized Grid BESS",
        "BESS Ambattur 10 MWh",
        80.1350,
        13.1025,
        "bess",
        "33 kV",
        "10 MWh · 5 MW",
        "bess",
    ),
    (
        "GM-ESS-02",
        "Guindy Containerized Grid BESS",
        "BESS Guindy 12 MWh",
        80.1950,
        12.9985,
        "bess",
        "33 kV",
        "12 MWh · 6 MW",
        "bess",
    ),
    (
        "GM-ESS-03",
        "Anna Nagar Containerized Grid BESS",
        "BESS Anna Nagar 8 MWh",
        80.2070,
        13.0970,
        "bess",
        "33 kV",
        "8 MWh · 4 MW",
        "bess",
    ),
    (
        "GM-ESS-04",
        "Sholinganallur OMR Grid BESS",
        "BESS Sholinganallur 10 MWh",
        80.2420,
        12.9250,
        "bess",
        "33 kV",
        "10 MWh · 5 MW",
        "bess",
    ),
]

ROOT_PLANT_IDS = ("GM-PL-01", "GM-PL-02", "GM-GT-01", "GM-GT-02")
PARENT_230: dict[str, str] = {
    "GM-230-01": "GM-400-01",
    "GM-230-02": "GM-400-01",
    "GM-230-03": "GM-400-02",
    "GM-230-04": "GM-400-02",
    "GM-230-05": "GM-400-02",
    "GM-230-06": "GM-400-03",
    "GM-230-07": "GM-400-03",
    "GM-230-08": "GM-400-03",
    "GM-PL-04": "GM-400-01",
}
PARENT_400: dict[str, str] = {
    "GM-400-01": "GM-PL-02",
    "GM-400-02": "GM-PL-01",
    "GM-400-03": "GM-GT-02",
}
RATING_400 = "400 kV"
RATING_230 = "230 kV"
RATING_110 = "110 kV"
RATING_33 = "33 kV"
RATING_11 = "11 kV"


# ---------------------------------------------------------------------------
# Router: keeps every synthesized line inside the Chennai boundary
# ---------------------------------------------------------------------------
class Router:
    def __init__(self, ring: list[Pt], spacing_m: float = 1150.0) -> None:
        self.ring = ring
        self.anchors: list[Pt] = []
        self.adj: list[list[tuple[int, float]]] = []
        self._build_graph(spacing_m)

    def _build_graph(self, spacing_m: float) -> None:
        lngs = [p[0] for p in self.ring]
        lats = [p[1] for p in self.ring]
        min_lng, max_lng = min(lngs), max(lngs)
        min_lat, max_lat = min(lats), max(lats)
        step_lat = spacing_m / M_PER_DEG_LAT
        step_lng = spacing_m / M_PER_DEG_LNG
        row = 0
        lat = min_lat + step_lat
        while lat < max_lat - step_lat:
            lng = min_lng + step_lng + (step_lng / 2.0 if row % 2 else 0.0)
            while lng < max_lng - step_lng:
                pt = (lng, lat)
                if point_in_ring(pt, self.ring) and dist_to_boundary_m(pt, self.ring) >= 70.0:
                    self.anchors.append(round6_pt(pt))
                lng += step_lng
            lat += step_lat
            row += 1
        # Boundary-hugging interior anchors keep narrow coastal / corridor necks connected.
        for vertex in self.ring[:-1]:
            ux = CITY_CENTROID[0] - vertex[0]
            uy = CITY_CENTROID[1] - vertex[1]
            norm = math.hypot(ux, uy)
            if norm <= 0:
                continue
            ux, uy = ux / norm, uy / norm
            for step in range(1, 16):
                cand = (
                    vertex[0] + ux * step * 45.0 / M_PER_DEG_LNG,
                    vertex[1] + uy * step * 45.0 / M_PER_DEG_LAT,
                )
                if point_in_ring(cand, self.ring) and dist_to_boundary_m(cand, self.ring) >= 72.0:
                    if all(haversine_m(cand, existing) >= 80.0 for existing in self.anchors):
                        self.anchors.append(round6_pt(cand))
                    break
        n = len(self.anchors)
        self.adj = [[] for _ in range(n)]
        for i in range(n):
            near = sorted(
                ((haversine_m(self.anchors[i], self.anchors[j]), j) for j in range(n) if j != i),
                key=lambda item: item[0],
            )[:8]
            for dist, j in near:
                if j < i:
                    continue
                if segment_inside(self.anchors[i], self.anchors[j], self.ring, 30.0):
                    self.adj[i].append((j, dist))
                    self.adj[j].append((i, dist))

    def route(self, a: Pt, b: Pt) -> list[Pt]:
        a = round_pt(a)
        b = round_pt(b)
        if a == b:
            return [a, b]
        if segment_inside(a, b, self.ring, 18.0):
            return [a, b]
        starts: list[tuple[int, float]] = []
        ends: dict[int, float] = {}
        for idx, anchor in enumerate(self.anchors):
            da = haversine_m(a, anchor)
            db = haversine_m(b, anchor)
            if da < 2600.0 and segment_inside(a, anchor, self.ring, 25.0):
                starts.append((idx, da))
            if db < 2600.0 and segment_inside(b, anchor, self.ring, 25.0):
                ends[idx] = db
        starts.sort(key=lambda item: item[1])
        starts = starts[:10]
        end_items = sorted(ends.items(), key=lambda item: item[1])[:10]
        end_map = dict(end_items)
        if not starts or not end_map:
            raise RuntimeError("Router could not connect endpoints to interior anchors")
        dist_map: dict[int, float] = {}
        prev_map: dict[int, int | None] = {}
        heap: list[tuple[float, int]] = []
        for idx, d0 in starts:
            dist_map[idx] = d0
            prev_map[idx] = None
            heapq.heappush(heap, (d0, idx))
        best_goal: int | None = None
        best_total = float("inf")
        while heap:
            dcur, cur = heapq.heappop(heap)
            if dcur > dist_map.get(cur, float("inf")):
                continue
            if cur in end_map:
                total = dcur + end_map[cur]
                if total < best_total:
                    best_total = total
                    best_goal = cur
            if dcur >= best_total:
                continue
            for nxt, w in self.adj[cur]:
                nd = dcur + w
                if nd < dist_map.get(nxt, float("inf")):
                    dist_map[nxt] = nd
                    prev_map[nxt] = cur
                    heapq.heappush(heap, (nd, nxt))
        if best_goal is None:
            raise RuntimeError("Router could not find an interior path")
        chain: list[Pt] = []
        node: int | None = best_goal
        while node is not None:
            chain.append(self.anchors[node])
            node = prev_map.get(node)
        chain.reverse()
        return [a, *chain, b]


def round6_pt(pt: Pt) -> Pt:
    return (round6(pt[0]), round6(pt[1]))


# ---------------------------------------------------------------------------
# Graph assembly
# ---------------------------------------------------------------------------
class GraphBuilder:
    def __init__(self, ring: list[Pt], router: Router) -> None:
        self.ring = ring
        self.router = router
        self.nodes: dict[str, Node] = {}
        self.node_order: list[str] = []
        self.coords: dict[str, Pt] = {}
        self.parent: dict[str, str] = {}
        self.parent_edge: dict[str, str] = {}
        self.edges: dict[str, Edge] = {}
        self.edge_order: list[str] = []
        self.edge_pairs: dict[tuple[str, str, str], str] = {}
        self.tie_switches: list[Node] = []
        self.structures: list[dict[str, Any]] = []
        self.zone_by_id = {z[0]: z[1] for z in ZONES}
        self.zone_centers = {z[0]: z[2] for z in ZONES}

    def zone_for(self, pt: Pt) -> tuple[str, str]:
        best = min(
            ZONES,
            key=lambda z: haversine_m(pt, z[2]),
        )
        return best[0], best[1]

    def add_node(
        self,
        node_id: str,
        name: str,
        label: str,
        pt: Pt,
        *,
        kind: str,
        graph_tier: int,
        group: str,
        category: str,
        kind_label: str,
        voltage: str,
        capacity: str,
        role: str,
        icon: str,
        sensor_status: str,
        status: str,
        operator: str,
        zone_id: str | None = None,
        source: str = "catalog",
        extra: dict[str, Any] | None = None,
    ) -> None:
        if node_id in self.nodes:
            return
        zone_code, zone_name = (
            self.zone_for(pt)
            if zone_id is None
            else (
                zone_id,
                self.zone_by_id[zone_id],
            )
        )
        node: Node = {
            "id": node_id,
            "assetId": node_id,
            "name": name,
            "label": label,
            "kind": kind,
            "graphTier": graph_tier,
            "group": group,
            "category": category,
            "kindLabel": kind_label,
            "voltage": voltage,
            "capacity": capacity,
            "role": role,
            "icon": icon,
            "sensorStatus": sensor_status,
            "metered": sensor_status == METERED,
            "status": status,
            "operator": operator,
            "zoneId": zone_code,
            "zoneName": zone_name,
            "source": source,
            "osm": source == "osm",
            "lng": round6(pt[0]),
            "lat": round6(pt[1]),
            "rank": 10,
        }
        if extra:
            node.update(extra)
        self.nodes[node_id] = node
        self.node_order.append(node_id)
        self.coords[node_id] = pt

    def pair_key(self, a: str, b: str, voltage: str) -> tuple[str, str, str]:
        lo, hi = (a, b) if a < b else (b, a)
        return (lo, hi, voltage)

    def add_edge(
        self,
        edge_id: str,
        from_id: str,
        to_id: str,
        voltage: str,
        tier: int,
        kind: str,
        name: str,
        *,
        flow: bool = True,
        status: str = "closed",
        source: str = "catalog",
        coords_override: list[Pt] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> str | None:
        if from_id == to_id or from_id not in self.coords or to_id not in self.coords:
            return None
        key = self.pair_key(from_id, to_id, voltage)
        if key in self.edge_pairs:
            return None
        a = self.coords[from_id]
        b = self.coords[to_id]
        if coords_override is not None:
            points = [a, *coords_override, b]
            if not polyline_inside(points, self.ring, 18.0):
                points = self.router.route(a, b)
        else:
            points = self.router.route(a, b)
        points = [round6_pt(p) for p in points]
        feature_id = edge_id
        edge: Edge = {
            "id": feature_id,
            "name": name,
            "from": from_id,
            "to": to_id,
            "voltage": voltage,
            "tier": tier,
            "kind": kind,
            "status": status,
            "flow": flow,
            "source": source,
            "osm": source == "osm",
            "lengthM": round(
                sum(haversine_m(points[i], points[i + 1]) for i in range(len(points) - 1)),
                1,
            ),
            "_coords": points,
        }
        if extra:
            edge.update(extra)
        self.edges[edge_id] = edge
        self.edge_order.append(edge_id)
        self.edge_pairs[key] = edge_id
        return edge_id

    def set_parent(self, child_id: str, parent_id: str, edge_id: str | None) -> None:
        self.parent[child_id] = parent_id
        if edge_id is not None:
            self.parent_edge[child_id] = edge_id

    def feature_id(self, prefix: str, index: int) -> str:
        return f"{prefix}-{index:04d}"

    def node_coords(self, node_id: str) -> Pt:
        return self.coords[node_id]

    def upstream_chain(self, node_id: str) -> list[str]:
        chain: list[str] = []
        seen: set[str] = set()
        cur: str | None = node_id
        while cur is not None:
            if cur in seen:
                raise RuntimeError(f"Cycle detected in parent chain at {cur}")
            seen.add(cur)
            chain.append(cur)
            cur = self.parent.get(cur)
        return chain

    def build_structures(self) -> None:
        seq = 0
        for node_id in self.node_order:
            node = self.nodes[node_id]
            if node["kind"] == "ward_dt":
                continue
            group = str(node["group"])
            pt = self.coords[node_id]
            parts = self.parts_for_node(node, pt)
            for part_name, dx, dy, w, h, height, base, rot in parts:
                ring: list[Pt] | None = None
                scale = 1.0
                for _ in range(6):
                    cand = make_rect_ring(pt, dx * scale, dy * scale, w * scale, h * scale, rot)
                    if all(
                        point_in_ring(c, self.ring) and dist_to_boundary_m(c, self.ring) >= 4.0
                        for c in cand
                    ):
                        ring = cand
                        break
                    scale *= 0.68
                if ring is None:
                    continue
                seq += 1
                self.structures.append(
                    {
                        "type": "Feature",
                        "id": f"ST-{seq:04d}",
                        "properties": {
                            "id": f"ST-{seq:04d}",
                            "assetId": node_id,
                            "group": group,
                            "part": part_name,
                            "tone": structure_tone(part_name),
                            "height": height,
                            "base": base,
                        },
                        "geometry": {"type": "Polygon", "coordinates": [ring]},
                    }
                )

    def parts_for_node(
        self, node: Node, pt: Pt
    ) -> list[tuple[str, float, float, float, float, float, float, float]]:
        kind = str(node["kind"])
        node_id = str(node["id"])
        if node_id == "GM-PL-01":
            return [
                ("turbine_hall", 0, 0, 68, 38, 24, 0, 0),
                ("boiler_block_a", -20, 34, 30, 20, 34, 0, 0),
                ("boiler_block_b", 18, 34, 30, 20, 34, 0, 0),
                ("smokestack_a", -20, 50, 8, 8, 64, 0, 0),
                ("smokestack_b", 18, 50, 8, 8, 64, 0, 0),
                ("switchyard_compound", 0, -48, 84, 42, 1.6, 0, 0),
                ("transformer_bay_a", -25, -48, 17, 11, 8.5, 0, 0),
                ("transformer_bay_b", 0, -48, 17, 11, 8.5, 0, 0),
                ("transformer_bay_c", 25, -48, 17, 11, 8.5, 0, 0),
            ]
        if node_id == "GM-PL-02":
            return [
                ("turbine_hall", -14, 0, 46, 24, 18, 0, 0),
                ("boiler_block", 34, 0, 24, 18, 28, 0, 0),
                ("smokestack", 34, 22, 9, 9, 55, 0, 0),
                ("switchyard_compound", 0, -36, 72, 36, 1.5, 0, 0),
                ("transformer_bay_a", -20, -36, 16, 10, 8.5, 0, 0),
                ("transformer_bay_b", 10, -36, 16, 10, 8.5, 0, 0),
                ("gantry_pylon_a", -30, -54, 4, 4, 18, 0, 0),
                ("gantry_pylon_b", 30, -54, 4, 4, 18, 0, 0),
                ("control_building", 0, 34, 20, 12, 9, 0, 0),
            ]
        if node_id == "GM-PL-03":
            return [
                ("turbine_hall", 0, 8, 42, 22, 16, 0, 0),
                ("exhaust_stack_a", -12, 24, 7, 7, 42, 0, 0),
                ("exhaust_stack_b", 10, 24, 7, 7, 42, 0, 0),
                ("switchyard_compound", 0, -22, 40, 26, 1.4, 0, 0),
                ("transformer_bank_a", 0, -22, 13, 8, 6, 0, 0),
                ("control_building", 26, 0, 16, 10, 8, 0, 0),
            ]
        if node_id == "GM-PL-04":
            return [
                ("turbine_hall", -10, 8, 44, 24, 18, 0, 0),
                ("boiler_block", 26, 14, 22, 16, 30, 0, 0),
                ("smokestack", 46, 8, 8, 8, 48, 0, 0),
                ("switchyard_compound", 0, -26, 44, 28, 1.4, 0, 0),
                ("transformer_bank_a", -10, -26, 13, 8, 8, 0, 0),
                ("transformer_bank_b", 12, -26, 13, 8, 8, 0, 0),
                ("control_building", 26, -26, 16, 10, 8, 0, 0),
            ]
        if kind == "eht_gate":
            return [
                ("switchyard_compound", 0, 0, 74, 50, 1.6, 0, 0),
                ("transformer_bank_a", -22, 0, 16, 10, 8.5, 0, 0),
                ("transformer_bank_b", 0, 0, 16, 10, 8.5, 0, 0),
                ("transformer_bank_c", 22, 0, 16, 10, 8.5, 0, 0),
                ("gantry_pylon_a", -28, 18, 4, 4, 18, 0, 0),
                ("gantry_pylon_b", 28, 18, 4, 4, 18, 0, 0),
                ("gis_hall", 0, -16, 26, 14, 12, 0, 0),
                ("control_building", 30, -18, 16, 10, 9, 0, 0),
            ]
        if kind == "substation_400":
            return [
                ("compound_pad", 0, 0, 108, 76, 1.2, 0, 0),
                ("transformer_bank_a", -34, 22, 16, 11, 8.5, 0, 0),
                ("transformer_bank_b", -10, 22, 16, 11, 8.5, 0, 0),
                ("transformer_bank_c", 14, 22, 16, 11, 8.5, 0, 0),
                ("transformer_bank_d", 38, 22, 16, 11, 8.5, 0, 0),
                ("gis_hall", -18, -10, 38, 22, 14, 0, 0),
                ("control_building", 28, -10, 22, 14, 9, 0, 0),
                ("gantry_pylon_a", -40, -28, 4, 4, 18, 0, 0),
                ("gantry_pylon_b", -14, -28, 4, 4, 18, 0, 0),
                ("gantry_pylon_c", 14, -28, 4, 4, 18, 0, 0),
                ("gantry_pylon_d", 40, -28, 4, 4, 18, 0, 0),
            ]
        if kind == "substation_230":
            return [
                ("compound_pad", 0, 0, 72, 52, 1.1, 0, 0),
                ("transformer_bank_a", -18, 14, 14, 9, 8, 0, 0),
                ("transformer_bank_b", 4, 14, 14, 9, 8, 0, 0),
                ("transformer_bank_c", 24, 14, 12, 9, 8, 0, 0),
                ("control_building", 16, -10, 18, 12, 8.5, 0, 0),
                ("gantry_pylon_a", -26, -16, 3.5, 3.5, 16, 0, 0),
                ("gantry_pylon_b", -6, -16, 3.5, 3.5, 16, 0, 0),
                ("gantry_pylon_c", 14, -16, 3.5, 3.5, 16, 0, 0),
            ]
        if kind == "substation_110":
            return [
                ("compound_pad", 0, 0, 45, 34, 1.0, 0, 0),
                ("transformer_tank_a", -10, 7, 9, 6.5, 6, 0, 0),
                ("transformer_tank_b", 6, 7, 9, 6.5, 6, 0, 0),
                ("control_room", 10, -7, 13, 8, 8, 0, 0),
                ("gantry_pylon", -14, -8, 3, 3, 12, 0, 0),
            ]
        if kind == "distribution_33":
            return [
                ("compound_pad", 0, 0, 28, 22, 1.0, 0, 0),
                ("transformer_tank_a", -7, 4, 5.5, 4, 4.5, 0, 0),
                ("transformer_tank_b", 4, 4, 5.5, 4, 4.5, 0, 0),
                ("control_room", 4, -5, 8, 6, 6, 0, 0),
            ]
        if kind == "der_solar":
            return [
                ("pv_array_a", 0, -34, 120, 22, 3, 0, -6),
                ("pv_array_b", 0, -10, 120, 22, 3, 0, -6),
                ("pv_array_c", 0, 14, 120, 22, 3, 0, -6),
                ("pv_array_d", 0, 38, 120, 22, 3, 0, -6),
                ("inverter_pad", 82, 0, 26, 44, 5, 0, 0),
            ]
        if kind == "der_wind":
            return [
                ("turbine_pylon_a", -58, 22, 13, 13, 65, 0, 0),
                ("turbine_pylon_b", 0, -36, 13, 13, 65, 0, 0),
                ("turbine_pylon_c", 58, 24, 13, 13, 65, 0, 0),
                ("nacelle_pad", 0, 2, 42, 32, 5, 0, 0),
            ]
        if kind == "der_bess":
            return [
                ("bess_container_a", -34, -18, 28, 12, 6, 0, 0),
                ("bess_container_b", -2, -18, 28, 12, 6, 0, 0),
                ("bess_container_c", 30, -18, 28, 12, 6, 0, 0),
                ("bess_container_d", -34, 16, 28, 12, 6, 0, 0),
                ("inverter_station", 24, 18, 46, 22, 8, 0, 0),
            ]
        return []


def structure_tone(part_name: str) -> str:
    name = part_name.lower()
    if any(k in name for k in ("compound", "pad", "switchyard", "coal_yard", "nacelle")):
        return "pad"
    if any(k in name for k in ("transformer", "tank", "bay")):
        return "transformer"
    if any(k in name for k in ("gantry", "pylon", "bushing")):
        return "gantry"
    if "smokestack" in name or "stack" in name or "cooling" in name:
        return "stack"
    if "boiler" in name:
        return "boiler"
    if "container" in name:
        return "container"
    if "pv_array" in name:
        return "solar"
    return "building"


def make_rect_ring(
    center: Pt, dx_m: float, dy_m: float, width_m: float, height_m: float, rot_deg: float
) -> list[Pt]:
    rot = math.radians(rot_deg)
    cos_r, sin_r = math.cos(rot), math.sin(rot)
    hw, hh = width_m / 2.0, height_m / 2.0
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh), (-hw, -hh)]
    out: list[Pt] = []
    for lx, ly in corners:
        rx = dx_m + lx * cos_r - ly * sin_r
        ry = dy_m + lx * sin_r + ly * cos_r
        out.append(
            (
                round6(center[0] + rx / M_PER_DEG_LNG),
                round6(center[1] + ry / M_PER_DEG_LAT),
            )
        )
    return out


def stable_unit(seed: str) -> float:
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) / float(0xFFFFFFFF)


def stable_metered(seed: str) -> bool:
    return int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8], 16) % 100 < 30


# ---------------------------------------------------------------------------
# Catalog node creation
# ---------------------------------------------------------------------------
def create_catalog_nodes(gb: GraphBuilder) -> None:
    for (
        node_id,
        name,
        label,
        raw_pt,
        capacity,
        voltage,
        kind_label,
        role,
        operator,
        graph_tier,
    ) in PLANT_DEFS:
        pt = snap_inside(raw_pt, gb.ring, 70.0)
        gb.add_node(
            node_id,
            name,
            label,
            pt,
            kind="power_plant"
            if node_id in ("GM-PL-01", "GM-PL-02", "GM-PL-03", "GM-PL-04")
            else "eht_gate",
            graph_tier=graph_tier,
            group="plants",
            category="power_plant",
            kind_label=kind_label,
            voltage=voltage,
            capacity=capacity,
            role=role,
            icon="gm-plant",
            sensor_status=METERED,
            status="Synchronized",
            operator=operator,
            extra={"isRoot": node_id in ROOT_PLANT_IDS, "isPlant": True},
        )
        gb.nodes[node_id]["capacityMW"] = capacity

    for idx, (node_id, name, label, raw_pt, capacity, voltage, _zone_num, _edc) in enumerate(
        SUB400_DEFS
    ):
        pt = snap_inside(raw_pt, gb.ring, 70.0)
        zone_code = gb.zone_for(pt)[0]
        gb.add_node(
            node_id,
            name,
            label,
            pt,
            kind="substation_400",
            graph_tier=1,
            group="eht",
            category="bulk_substation",
            kind_label="400 kV EHT Super-Grid Substation",
            voltage=voltage,
            capacity=capacity,
            role="TANTRANSCO 400 kV super-grid hub",
            icon="gm-sub400",
            sensor_status=METERED if idx % 2 == 0 else UNMETERED,
            status="In service",
            operator="TANTRANSCO",
            zone_id=zone_code,
            extra={"edcCircle": _edc},
        )

    for idx, (node_id, name, label, raw_pt, capacity, voltage, _zone_num, edc) in enumerate(
        SUB230_DEFS
    ):
        pt = snap_inside(raw_pt, gb.ring, 70.0)
        zone_code = gb.zone_for(pt)[0]
        gb.add_node(
            node_id,
            name,
            label,
            pt,
            kind="substation_230",
            graph_tier=2,
            group="eht",
            category="bulk_substation",
            kind_label="230 kV Bulk Metro Receiving Substation",
            voltage=voltage,
            capacity=capacity,
            role="230 kV metro ring receiving hub",
            icon="gm-sub230",
            sensor_status=METERED if idx % 3 == 0 else UNMETERED,
            status="In service",
            operator="TANTRANSCO",
            zone_id=zone_code,
            extra={"edcCircle": edc},
        )

    for idx, (name, label, _zone_num, lng, lat) in enumerate(SUB110_DEFS):
        pt = snap_inside((lng, lat), gb.ring, 70.0)
        zone_code = gb.zone_for(pt)[0]
        zone_num = int(zone_code[1:])
        node_id = f"GM-110-{idx + 1:02d}"
        metered = idx % 10 in (1, 4, 7)
        gb.add_node(
            node_id,
            name,
            label,
            pt,
            kind="substation_110",
            graph_tier=3,
            group="sub110",
            category="bulk_substation",
            kind_label="110 kV Urban Sub-Transmission Substation",
            voltage="110/33/11 kV",
            capacity=f"{[33, 25, 20, 16, 40][idx % 5]} MVA",
            role="110 kV urban sub-transmission hub",
            icon="gm-sub110",
            sensor_status=METERED if metered else UNMETERED,
            status="In service",
            operator="TANTRANSCO",
            zone_id=zone_code,
            extra={"zoneNum": zone_num, "catalogSeq": idx + 1},
        )

    for idx, (name, label, _zone_num, lng, lat, capacity, _kva) in enumerate(DIST33_DEFS):
        pt = snap_inside((lng, lat), gb.ring, 70.0)
        zone_code = gb.zone_for(pt)[0]
        zone_num = int(zone_code[1:])
        node_id = f"GM-DS-{idx + 1:02d}"
        gb.add_node(
            node_id,
            name,
            label,
            pt,
            kind="distribution_33",
            graph_tier=4,
            group="dist33",
            category="distribution_xfm",
            kind_label="33/11 kV Primary Distribution Substation",
            voltage="33/11 kV",
            capacity=capacity,
            role="33 kV primary / 11 kV bus distribution station",
            icon="gm-dist33",
            sensor_status=METERED if idx % 4 == 0 else UNMETERED,
            status="In service",
            operator="TANGEDCO",
            zone_id=zone_code,
            extra={"zoneNum": zone_num, "catalogSeq": idx + 1},
        )

    for idx, (node_id, name, label, lng, lat, der_kind, voltage, capacity, _source) in enumerate(
        DER_DEFS
    ):
        pt = snap_inside((lng, lat), gb.ring, 70.0)
        kind = f"der_{der_kind}"
        icon = {"solar": "gm-solar", "wind": "gm-wind", "bess": "gm-bess"}[der_kind]
        kind_label = {
            "solar": "Solar PV Farm / Rooftop Cluster",
            "wind": "Coastal Wind Array",
            "bess": "Containerized Grid BESS",
        }[der_kind]
        gb.add_node(
            node_id,
            name,
            label,
            pt,
            kind=kind,
            graph_tier=4 if voltage == "33 kV" else 5,
            group="der",
            category="der",
            kind_label=kind_label,
            voltage=voltage,
            capacity=capacity,
            role={
                "solar": "Distributed solar PV · grid-tied inverter",
                "wind": "Coastal wind generation · 65 m pylons",
                "bess": "Grid-scale battery energy storage",
            }[der_kind],
            icon=icon,
            sensor_status=METERED if idx % 2 == 0 else UNMETERED,
            status="Generating" if der_kind != "bess" else "Standby",
            operator="TANGEDCO",
            extra={"zoneNum": 0, "derKind": der_kind},
        )


# ---------------------------------------------------------------------------
# OSM ingestion merge
# ---------------------------------------------------------------------------
def ingest_osm(gb: GraphBuilder, overpass: Js | None, meta: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "status": "fallback",
        "plantsMatched": 0,
        "generatorsInside": 0,
        "substationsInside": 0,
        "substationsMatched": 0,
        "substationsAdded": 0,
        "substationsSkipped": 0,
        "transformersInside": 0,
        "transformersUsed": 0,
        "linesInside": 0,
        "linesUsed": 0,
        "linesClipped": 0,
    }
    if overpass is None:
        meta["osm"] = summary
        return summary
    elements = cast(list[Js], overpass.get("elements", []))
    summary["status"] = "ok"
    summary["rawElements"] = len(elements)
    inside_count = 0
    catalog_ids = list(gb.node_order)
    catalog_sub_ids = [
        nid
        for nid in catalog_ids
        if gb.nodes[nid]["kind"]
        in ("substation_400", "substation_230", "substation_110", "distribution_33")
    ]
    plant_ids = [nid for nid in catalog_ids if gb.nodes[nid]["kind"] == "power_plant"]

    def nearest_node(pt: Pt, candidates: list[str], cutoff_m: float) -> tuple[str | None, float]:
        best_id: str | None = None
        best_dist = cutoff_m
        for nid in candidates:
            d = haversine_m(pt, gb.coords[nid])
            if d < best_dist:
                best_id = nid
                best_dist = d
        return best_id, best_dist

    transformer_pts: list[Pt] = []
    line_elements: list[Js] = []
    substation_count = 0

    for el in elements:
        el_type = str(el.get("type", ""))
        el_id = el.get("id")
        tags = cast(Js, el.get("tags") or {})
        power = str(tags.get("power", ""))
        pt = element_point(el)
        could_be_inside = False
        if pt is not None:
            if point_in_ring(pt, gb.ring):
                could_be_inside = True
            elif power in ("line", "cable", "minor_line"):
                geom = element_geometry(el)
                could_be_inside = any(point_in_ring(p, gb.ring) for p in geom)
        else:
            geom = element_geometry(el)
            could_be_inside = any(point_in_ring(p, gb.ring) for p in geom)
        if could_be_inside:
            inside_count += 1

        if power in ("plant", "generator") and pt is not None:
            if not point_in_ring(pt, gb.ring):
                continue
            if power == "generator" and str(tags.get("generator:source", "")) == "solar":
                summary["generatorsInside"] = int(summary["generatorsInside"]) + 1
                continue
            match_id, _ = nearest_node(pt, plant_ids, 180.0)
            if match_id is None:
                osm_name = cast(str | None, tags.get("name"))
                named: list[tuple[float, str]] = []
                for pid in plant_ids:
                    dist = haversine_m(pt, gb.coords[pid])
                    if dist <= 2600.0 and names_compatible(osm_name, str(gb.nodes[pid]["name"])):
                        named.append((dist, pid))
                if named:
                    named.sort()
                    match_id = named[0][1]
            if match_id is not None:
                node = gb.nodes[match_id]
                if not node.get("osm"):
                    node["osm"] = True
                    node["osmId"] = f"osm:{el_type}/{el_id}"
                    node["osmName"] = tags.get("name") or node["name"]
                    node["source"] = "catalog+osm"
                    node["osmVoltages"] = parse_voltages(cast(str | None, tags.get("voltage")))
                    summary["plantsMatched"] = int(summary["plantsMatched"]) + 1
            continue

        if power == "substation":
            if pt is None or not point_in_ring(pt, gb.ring):
                continue
            substation_count += 1
            volts = parse_voltages(cast(str | None, tags.get("voltage")))
            name = cast(str | None, tags.get("name"))
            sub_type = str(tags.get("substation", ""))
            op = normalise_operator(cast(str | None, tags.get("operator")))
            if (
                not name
                and not volts
                and sub_type
                not in (
                    "distribution",
                    "minor_distribution",
                    "transmission",
                )
            ):
                summary["substationsSkipped"] = int(summary["substationsSkipped"]) + 1
                continue
            snapped = snap_inside(pt, gb.ring, 35.0)
            match_id, _ = nearest_node(snapped, catalog_sub_ids, 180.0)
            if match_id is None and (name or volts):
                pool = voltage_candidates(volts, catalog_sub_ids, gb.nodes)
                named_matches: list[tuple[float, str]] = []
                for cid in pool:
                    dist = haversine_m(snapped, gb.coords[cid])
                    if dist <= 3500.0 and names_compatible(name, str(gb.nodes[cid]["name"])):
                        named_matches.append((dist, cid))
                if named_matches:
                    named_matches.sort()
                    match_id = named_matches[0][1]
            if match_id is not None:
                node = gb.nodes[match_id]
                if not node.get("osm"):
                    node["osm"] = True
                    node["osmId"] = f"osm:{el_type}/{el_id}"
                    node["osmName"] = name or node["name"]
                    node["osmVoltages"] = volts
                    if op:
                        node["operator"] = op
                    node["source"] = "catalog+osm"
                    summary["substationsMatched"] = int(summary["substationsMatched"]) + 1
                continue
            # Unmatched: add real OSM substations into the appropriate tier.
            existing_osm, _ = nearest_node(snapped, gb.node_order, 180.0)
            if existing_osm is not None:
                summary["substationsMatched"] = int(summary["substationsMatched"]) + 1
                continue
            if 400 in volts:
                kind, tier, group, icon, cap, vlabel = (
                    "substation_400",
                    1,
                    "eht",
                    "gm-sub400",
                    "630 MVA",
                    "400 kV · OSM",
                )
                klabel = "400 kV EHT Substation (OSM)"
            elif 230 in volts:
                kind, tier, group, icon, cap, vlabel = (
                    "substation_230",
                    2,
                    "eht",
                    "gm-sub230",
                    "315 MVA",
                    "230 kV · OSM",
                )
                klabel = "230 kV Bulk Substation (OSM)"
            elif 110 in volts:
                kind, tier, group, icon, cap, vlabel = (
                    "substation_110",
                    3,
                    "sub110",
                    "gm-sub110",
                    "40 MVA",
                    "110 kV · OSM",
                )
                klabel = "110 kV Urban Substation (OSM)"
            elif 33 in volts or sub_type in ("distribution", "minor_distribution"):
                kind, tier, group, icon, cap, vlabel = (
                    "distribution_33",
                    4,
                    "dist33",
                    "gm-dist33",
                    "16 MVA",
                    "33/11 kV · OSM",
                )
                klabel = "33/11 kV Distribution Substation (OSM)"
            else:
                summary["substationsSkipped"] = int(summary["substationsSkipped"]) + 1
                continue
            added_id = f"OSM-SS-{el_type[0].upper()}{el_id}"
            nearest_zone, nearest_zone_name = gb.zone_for(snapped)
            short_voltage = vlabel.split()[0] + " " + vlabel.split()[1]
            display_name = name or f"OSM {short_voltage} Substation · {nearest_zone_name}"
            display_label = (
                (name[:22] + " (OSM)") if name else f"OSM {nearest_zone_name[:12]} {short_voltage}"
            )
            gb.add_node(
                added_id,
                display_name,
                display_label,
                snapped,
                kind=kind,
                graph_tier=tier,
                group=group,
                category="distribution_xfm" if kind == "distribution_33" else "bulk_substation",
                kind_label=klabel,
                voltage=vlabel,
                capacity=cap,
                role="OpenStreetMap mapped substation",
                icon=icon,
                sensor_status=UNMETERED,
                status="In service",
                operator=op or "TANTRANSCO",
                zone_id=nearest_zone,
                source="osm",
                extra={"osm": True, "osmId": f"osm:{el_type}/{el_id}", "osmVoltages": volts},
            )
            summary["substationsAdded"] = int(summary["substationsAdded"]) + 1
            catalog_sub_ids.append(added_id)
            continue

        if power == "transformer":
            if (
                pt is not None
                and point_in_ring(pt, gb.ring)
                and dist_to_boundary_m(pt, gb.ring) >= 120.0
            ):
                transformer_pts.append(pt)
            continue

        if power in ("line", "cable", "minor_line"):
            line_elements.append(el)
            continue

    summary["substationsInside"] = substation_count
    summary["transformersInside"] = len(transformer_pts)
    summary["linesInside"] = len(line_elements)
    meta["insideElements"] = inside_count
    meta["osm"] = summary
    meta["_transformer_pts"] = transformer_pts
    meta["_line_elements"] = line_elements
    return summary


# ---------------------------------------------------------------------------
# Graph wiring
# ---------------------------------------------------------------------------
def wire_core_graph(gb: GraphBuilder) -> None:
    # Tier 1: 400 kV backbone
    for child, parent in PARENT_400.items():
        eid = gb.add_edge(
            f"E-400-{child}",
            parent,
            child,
            "400",
            1,
            "backbone",
            f"{gb.nodes[parent]['label']} - {gb.nodes[child]['label']} 400 kV",
        )
        if eid is not None:
            gb.set_parent(child, parent, eid)
    # Parent any OSM-only 400 kV node (for example NCPS) onto the nearest 400 kV source.
    for nid in list(gb.node_order):
        if gb.nodes[nid]["kind"] != "substation_400" or nid in gb.parent:
            continue
        parent = min(ROOT_PLANT_IDS, key=lambda h: haversine_m(gb.coords[nid], gb.coords[h]))
        eid = gb.add_edge(
            f"E-400-{nid}",
            parent,
            nid,
            "400",
            1,
            "backbone",
            f"{gb.nodes[parent]['label']} - {gb.nodes[nid]['label']} 400 kV",
            source="osm" if gb.nodes[nid].get("osm") else "catalog",
        )
        if eid is not None:
            gb.set_parent(nid, parent, eid)
    supplemental_400 = [
        ("GM-GT-01", "GM-400-01", "Alamathy 400 kV Gate - Manali 400 kV"),
        ("GM-PL-01", "GM-PL-02", "NCTPS Ennore - Vallur 400 kV"),
        ("GM-400-01", "GM-400-02", "Manali 400 kV - Pulianthope 400 kV GIS"),
        ("GM-400-02", "GM-400-03", "Pulianthope 400 kV GIS - Sholinganallur 400 kV"),
        ("GM-PL-01", "GM-400-01", "NCTPS Ennore - Manali 400 kV"),
        ("GM-PL-02", "GM-400-02", "Vallur - Pulianthope 400 kV"),
    ]
    for idx, (a, b, name) in enumerate(supplemental_400):
        gb.add_edge(
            f"E-400-R{idx + 1:02d}",
            a,
            b,
            "400",
            1,
            "backbone",
            name,
            extra={"supplemental": True},
        )

    # Tier 2: 230 kV metro ring
    for child, parent in PARENT_230.items():
        eid = gb.add_edge(
            f"E-230-{child}",
            parent,
            child,
            "230",
            2,
            "trunk",
            f"{gb.nodes[parent]['label']} - {gb.nodes[child]['label']} 230 kV",
        )
        if eid is not None:
            gb.set_parent(child, parent, eid)
    nodes_230 = [
        nid
        for nid in gb.node_order
        if gb.nodes[nid]["graphTier"] == 2 and gb.nodes[nid]["kind"] != "ward_dt"
    ]
    # Parent every OSM-only 230 node to the nearest 400 kV substation.
    hub400 = [nid for nid in gb.node_order if gb.nodes[nid]["kind"] == "substation_400"]
    for nid in nodes_230:
        if gb.nodes[nid]["kind"] != "substation_230" or nid in PARENT_230:
            continue
        if nid in gb.parent:
            continue
        if gb.nodes[nid].get("isPlant"):
            continue
        parent = min(hub400, key=lambda h: haversine_m(gb.coords[nid], gb.coords[h]))
        eid = gb.add_edge(
            f"E-230-{nid}",
            parent,
            nid,
            "230",
            2,
            "trunk",
            f"{gb.nodes[parent]['label']} - {gb.nodes[nid]['label']} 230 kV",
            source="osm" if gb.nodes[nid].get("osm") else "catalog",
        )
        if eid is not None:
            gb.set_parent(nid, parent, eid)
    ring230_pairs = [
        ("GM-230-01", "GM-230-02"),
        ("GM-230-02", "GM-230-03"),
        ("GM-230-03", "GM-230-07"),
        ("GM-230-07", "GM-230-05"),
        ("GM-230-05", "GM-230-08"),
        ("GM-230-08", "GM-230-06"),
        ("GM-230-06", "GM-230-04"),
        ("GM-230-04", "GM-230-01"),
        ("GM-230-03", "GM-230-05"),
        ("GM-230-08", "GM-230-04"),
    ]
    for idx, (a, b) in enumerate(ring230_pairs):
        gb.add_edge(
            f"E-230-R{idx + 1:02d}",
            a,
            b,
            "230",
            2,
            "ring230",
            f"{gb.nodes[a]['label']} - {gb.nodes[b]['label']} 230 kV ring",
            extra={"supplemental": True},
        )
    # Parent any OSM 230 node not yet wired to nearest existing 230/400 parent.
    for nid in list(gb.node_order):
        node = gb.nodes[nid]
        if node["graphTier"] != 2 or nid in gb.parent:
            continue
        if node.get("isPlant"):
            # Manali Cogen lives on the 230 kV ring and is fed from Manali 400.
            parent = "GM-400-01"
            eid = gb.add_edge(
                f"E-230-{nid}",
                parent,
                nid,
                "230",
                2,
                "trunk",
                f"{gb.nodes[parent]['label']} - {node['label']} 230 kV",
            )
            if eid is not None:
                gb.set_parent(nid, parent, eid)

    # Tier 3: 110 kV sub-transmission.
    nodes_230_final = [
        nid for nid in gb.node_order if gb.nodes[nid]["graphTier"] in (1, 2) and nid != "GM-PL-03"
    ]
    nodes_230_for_parent = [
        nid for nid in nodes_230_final if gb.nodes[nid]["graphTier"] == 2
    ] or nodes_230_final
    for nid in list(gb.node_order):
        node = gb.nodes[nid]
        if node["graphTier"] != 3:
            continue
        if node["kind"] == "power_plant":
            parent = min(
                nodes_230_for_parent, key=lambda h: haversine_m(gb.coords[nid], gb.coords[h])
            )
            if nid == "GM-PL-03":
                parent = "GM-230-04"
                # Ensure the parent assignment has a pre-existing parent chain.
                if parent not in gb.parent:
                    parent = "GM-400-02"
            eid = gb.add_edge(
                f"E-110-{nid}",
                parent,
                nid,
                "110",
                3,
                "feeder110",
                f"{gb.nodes[parent]['label']} - {node['label']} 110 kV",
            )
            if eid is not None:
                gb.set_parent(nid, parent, eid)
            continue
        parent = min(nodes_230_for_parent, key=lambda h: haversine_m(gb.coords[nid], gb.coords[h]))
        eid = gb.add_edge(
            f"E-110-{nid}",
            parent,
            nid,
            "110",
            3,
            "feeder110",
            f"{gb.nodes[parent]['label']} - {node['label']} 110 kV",
        )
        if eid is not None:
            gb.set_parent(nid, parent, eid)
    # 110 kV ring: Prim MST over all 110 nodes plus nearest adjacent ties.
    nodes_110 = [nid for nid in gb.node_order if gb.nodes[nid]["graphTier"] == 3]
    for idx, (a, b) in enumerate(prim_edges(nodes_110, gb.coords)):
        gb.add_edge(
            f"E-110-R{idx + 1:03d}",
            a,
            b,
            "110",
            3,
            "ring110",
            f"{gb.nodes[a]['label']} - {gb.nodes[b]['label']} 110 kV ring",
            extra={"supplemental": True},
        )
    for nid in nodes_110:
        others = [o for o in nodes_110 if o != nid]
        if not others:
            continue
        other = min(others, key=lambda o: haversine_m(gb.coords[nid], gb.coords[o]))
        key = gb.pair_key(nid, other, "110")
        if key in gb.edge_pairs:
            continue
        gb.add_edge(
            f"E-110-T-{nid}",
            nid,
            other,
            "110",
            3,
            "ring110",
            f"{gb.nodes[nid]['label']} - {gb.nodes[other]['label']} 110 kV tie",
            extra={"supplemental": True},
        )

    # Tier 4: 33 kV primary distribution feeders.
    nodes_110_for_parent = list(nodes_110)
    for nid in list(gb.node_order):
        node = gb.nodes[nid]
        if node["graphTier"] != 4 or node["kind"] != "distribution_33":
            continue
        if nid in gb.parent:
            continue
        parent = min(nodes_110_for_parent, key=lambda h: haversine_m(gb.coords[nid], gb.coords[h]))
        eid = gb.add_edge(
            f"E-33-{nid}",
            parent,
            nid,
            "33",
            4,
            "feeder33",
            f"{gb.nodes[parent]['label']} - {node['label']} 33 kV",
        )
        if eid is not None:
            gb.set_parent(nid, parent, eid)
    nodes_dist33 = [nid for nid in gb.node_order if gb.nodes[nid]["kind"] == "distribution_33"]
    for idx, (a, b) in enumerate(prim_edges(nodes_dist33, gb.coords)):
        gb.add_edge(
            f"E-33-R{idx + 1:03d}",
            a,
            b,
            "33",
            4,
            "mesh33",
            f"{gb.nodes[a]['label']} - {gb.nodes[b]['label']} 33 kV mesh",
            flow=False,
            extra={"supplemental": True},
        )
    # DER links: each DER site ties into its nearest 33/11 kV distribution bus.
    for nid in list(gb.node_order):
        node = gb.nodes[nid]
        if node["graphTier"] not in (4, 5) or node["group"] != "der":
            continue
        if nid in gb.parent:
            continue
        parent = min(nodes_dist33, key=lambda h: haversine_m(gb.coords[nid], gb.coords[h]))
        voltage = "33" if node["voltage"].startswith("33") else "11"
        eid = gb.add_edge(
            f"E-DER-{nid}",
            parent,
            nid,
            voltage,
            int(node["graphTier"]),
            "der_link",
            f"{gb.nodes[parent]['label']} - {node['label']} {voltage} kV DER link",
            flow=False,
        )
        if eid is not None:
            gb.set_parent(nid, parent, eid)

    # 16 normally-open FLISR backup tie switches bridging 110/33 kV sectors.
    tie_pairs = choose_tie_pairs(nodes_dist33, gb)
    for idx, (a, b) in enumerate(tie_pairs):
        tie_code = f"TIE-{idx + 1:02d}"
        edge_id = gb.add_edge(
            f"E-TIE-{idx + 1:02d}",
            a,
            b,
            "33",
            4,
            "tie",
            f"FLISR Tie {tie_code}: {gb.nodes[a]['label']} ↔ {gb.nodes[b]['label']}",
            flow=False,
            status="normally_open",
            extra={"tieCode": tie_code},
        )
        if edge_id is None:
            continue
        points = cast(list[Pt], gb.edges[edge_id]["_coords"])
        mid = point_at_half(points)
        _, zone_name = gb.zone_for(mid)
        gb.tie_switches.append(
            {
                "id": tie_code,
                "assetId": tie_code,
                "name": f"FLISR Backup Tie {tie_code}",
                "label": tie_code,
                "code": tie_code,
                "kind": "tie_switch",
                "category": "tie_switch",
                "kindLabel": "Normally-Open FLISR Backup Tie Switch",
                "group": "ties",
                "groupKey": "ties",
                "voltage": "33 kV",
                "capacity": f"{[8, 10, 12, 16][idx % 4]} MVA",
                "sensorStatus": UNMETERED,
                "metered": False,
                "status": "Normally open",
                "operator": "TANGEDCO",
                "role": f"{gb.nodes[a]['name']} ↔ {gb.nodes[b]['name']}",
                "from": a,
                "to": b,
                "edgeId": edge_id,
                "zoneName": zone_name,
                "lng": round6(mid[0]),
                "lat": round6(mid[1]),
                "source": "derived",
                "osm": False,
                "rank": 55 + idx,
            }
        )


def prim_edges(ids: list[str], coords: dict[str, Pt]) -> list[tuple[str, str]]:
    if len(ids) < 2:
        return []
    first = ids[0]
    visited = {first}
    best: dict[str, tuple[float, str]] = {}
    for nid in ids[1:]:
        best[nid] = (haversine_m(coords[first], coords[nid]), first)
    result: list[tuple[str, str]] = []
    while visited != set(ids):
        nxt = min((nid for nid in ids if nid not in visited), key=lambda n: best[n][0])
        _dist, parent = best[nxt]
        result.append((parent, nxt))
        visited.add(nxt)
        for other in ids:
            if other in visited:
                continue
            d = haversine_m(coords[nxt], coords[other])
            if d < best[other][0]:
                best[other] = (d, nxt)
    return result


def choose_tie_pairs(nodes_dist33: list[str], gb: GraphBuilder) -> list[tuple[str, str]]:
    candidates: list[tuple[float, str, str]] = []
    for i in range(len(nodes_dist33)):
        for j in range(i + 1, len(nodes_dist33)):
            a, b = nodes_dist33[i], nodes_dist33[j]
            pa = gb.parent.get(a)
            pb = gb.parent.get(b)
            if pa == pb:
                continue
            if gb.pair_key(a, b, "33") in gb.edge_pairs:
                continue
            d = haversine_m(gb.coords[a], gb.coords[b])
            if 600.0 <= d <= 6500.0:
                candidates.append((d, a, b))
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    picked: list[tuple[str, str]] = []
    selected_edges: list[tuple[Pt, Pt]] = []
    picked_pairs: set[tuple[str, str]] = set()
    for max_degree, max_parent_use, avoid_crossing in (
        (2, 2, True),
        (3, 3, True),
        (4, 4, False),
        (99, 99, False),
    ):
        used_degree: dict[str, int] = {}
        parent_pair_use: dict[tuple[str, str], int] = {}
        for a, b in picked:
            used_degree[a] = used_degree.get(a, 0) + 1
            used_degree[b] = used_degree.get(b, 0) + 1
            pa, pb = gb.parent.get(a, ""), gb.parent.get(b, "")
            pkey = (pa, pb) if pa <= pb else (pb, pa)
            parent_pair_use[pkey] = parent_pair_use.get(pkey, 0) + 1
        for _d, a, b in candidates:
            if len(picked) >= 16:
                break
            pair = (a, b) if a <= b else (b, a)
            if pair in picked_pairs:
                continue
            if used_degree.get(a, 0) >= max_degree or used_degree.get(b, 0) >= max_degree:
                continue
            pa, pb = gb.parent.get(a, ""), gb.parent.get(b, "")
            pkey = (pa, pb) if pa <= pb else (pb, pa)
            if parent_pair_use.get(pkey, 0) >= max_parent_use:
                continue
            if avoid_crossing and tie_edges_cross(selected_edges, gb.coords[a], gb.coords[b]):
                continue
            picked.append((a, b))
            picked_pairs.add(pair)
            selected_edges.append((gb.coords[a], gb.coords[b]))
            used_degree[a] = used_degree.get(a, 0) + 1
            used_degree[b] = used_degree.get(b, 0) + 1
            parent_pair_use[pkey] = parent_pair_use.get(pkey, 0) + 1
        if len(picked) >= 16:
            break
    return picked[:16]


def tie_edges_cross(existing: list[tuple[Pt, Pt]], a: Pt, b: Pt) -> bool:
    return any(proper_intersect(a, b, c, d) for c, d in existing)


def orient(a: Pt, b: Pt, c: Pt) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def proper_intersect(a: Pt, b: Pt, c: Pt, d: Pt) -> bool:
    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0)


def point_at_half(points: list[Pt]) -> Pt:
    total = sum(haversine_m(points[i], points[i + 1]) for i in range(len(points) - 1))
    target = total / 2.0
    walked = 0.0
    for i in range(len(points) - 1):
        seg = haversine_m(points[i], points[i + 1])
        if walked + seg >= target and seg > 0:
            t = (target - walked) / seg
            return (
                points[i][0] + (points[i + 1][0] - points[i][0]) * t,
                points[i][1] + (points[i + 1][1] - points[i][1]) * t,
            )
        walked += seg
    return points[0]


# ---------------------------------------------------------------------------
# Ward Distribution Transformers + 11 kV feeder mesh
# ---------------------------------------------------------------------------
def build_ward_dts(gb: GraphBuilder, transformer_pts: list[Pt]) -> None:
    target_total = 430
    osm_dts: list[Pt] = []
    for pt in sorted(transformer_pts, key=lambda p: (round6(p[0]), round6(p[1]))):
        if dist_to_boundary_m(pt, gb.ring) < 120.0:
            continue
        if any(haversine_m(pt, prev) < 180.0 for prev in osm_dts):
            continue
        osm_dts.append(round6_pt(pt))
        if len(osm_dts) >= 110:
            break
    used_osm = min(len(osm_dts), 110)
    osm_dts = osm_dts[:used_osm]

    # ~1 km jittered hexagonal lattice; filtered to 120 m inside the coastline.
    lat_step = 0.01006
    lng_step = 0.01026
    lats = [p[1] for p in gb.ring]
    lngs = [p[0] for p in gb.ring]
    grid_pts: list[Pt] = []
    row = 0
    lat = min(lats) + lat_step * 0.5
    while lat < max(lats):
        offset = (lng_step / 2.0) if row % 2 else 0.0
        lng = min(lngs) + lng_step * 0.5 + offset
        col = 0
        while lng < max(lngs):
            pt = (
                round6(lng + (((row * 31 + col * 17) % 11) - 5) * 0.00012),
                round6(lat + (((row * 13 + col * 29) % 9) - 4) * 0.00010),
            )
            if (
                point_in_ring(pt, gb.ring)
                and dist_to_boundary_m(pt, gb.ring) >= 120.0
                and not any(haversine_m(pt, od) < 340.0 for od in osm_dts)
            ):
                grid_pts.append(pt)
            lng += lng_step
            col += 1
        lat += lat_step
        row += 1
    rng = random.Random(6202)
    rng.shuffle(grid_pts)
    needed = max(0, target_total - len(osm_dts))
    chosen_grid = grid_pts[:needed]
    if len(osm_dts) + len(chosen_grid) < 350:
        # Fill remaining quota from any leftover candidates if needed.
        chosen_grid.extend(grid_pts[needed : needed + (350 - len(osm_dts) - len(chosen_grid))])
    candidates: list[tuple[Pt, str]] = [(p, "osm") for p in osm_dts] + [
        (p, "derived") for p in chosen_grid
    ]
    candidates.sort(key=lambda item: (round6(item[0][1]), round6(item[0][0])))

    zone_sequences: dict[str, int] = {z[0]: 0 for z in ZONES}
    dt_nodes: list[tuple[str, Pt, str, str]] = []
    for pt, source in candidates:
        zone_id, zone_name = gb.zone_for(pt)
        zone_sequences[zone_id] += 1
        seq = zone_sequences[zone_id]
        node_id = f"DT-{zone_id}-{seq:03d}"
        metered = stable_metered(node_id)
        zone_num = int(zone_id[1:])
        industrial = zone_num in (7, 12, 14, 15) or zone_name in ("Ambattur", "Alandur")
        kva_choices = [500, 630, 1000, 250] if industrial else [250, 500, 630, 250]
        kva = kva_choices[(seq + zone_num) % len(kva_choices)]
        consumers = 85 + int(stable_unit(f"{node_id}-c") * 156)
        load_kw = round(kva * (0.34 + stable_unit(f"{node_id}-l") * 0.18), 1)
        gb.add_node(
            node_id,
            f"Ward DT {zone_name} {seq:03d}",
            node_id,
            pt,
            kind="ward_dt",
            graph_tier=5,
            group="dt",
            category="ward_dt",
            kind_label="Ward Distribution Transformer (11 kV / 433 V)",
            voltage="11/0.415 kV",
            capacity=f"{kva} kVA",
            role="11 kV / 433 V ward distribution transformer",
            icon="gm-dt",
            sensor_status=METERED if metered else UNMETERED,
            status="Energized",
            operator="TANGEDCO",
            zone_id=zone_id,
            source=source,
            extra={
                "zoneNum": zone_num,
                "zoneSeq": seq,
                "kva": kva,
                "connectedConsumers": consumers,
                "estimatedLoadKw": load_kw,
                "isDT": True,
                "rank": 90,
            },
        )
        gb.nodes[node_id]["capacity"] = f"{kva} kVA"
        dt_nodes.append((node_id, pt, zone_id, zone_name))

    # Multi-source nearest-neighbor MST rooted at 33/11 kV distribution stations
    # so every chain is 415 V -> DT -> 33/11 kV SS -> 110 -> 230 -> 400 kV.
    root_ids = [nid for nid in gb.node_order if gb.nodes[nid]["kind"] == "distribution_33"]
    visited: list[str] = list(root_ids)
    visited_set = set(visited)
    remaining: dict[str, tuple[float, str]] = {}
    for nid, pt, _zid, _zname in dt_nodes:
        best_d = float("inf")
        best_p = root_ids[0]
        for root_id in root_ids:
            d = haversine_m(pt, gb.coords[root_id])
            if d < best_d:
                best_d, best_p = d, root_id
        remaining[nid] = (best_d, best_p)
    order_counter = 0
    while remaining:
        nid = min(remaining, key=lambda n: (remaining[n][0], n))
        _dist, parent = remaining.pop(nid)
        order_counter += 1
        eid = gb.add_edge(
            f"E-11-{order_counter:04d}",
            parent,
            nid,
            "11",
            5,
            "feeder11",
            f"11 kV feeder {gb.nodes[parent]['label']} → {gb.nodes[nid]['label']}",
            flow=False,
        )
        if eid is None:
            raise RuntimeError(f"Failed to add 11 kV feeder edge for {nid}")
        gb.set_parent(nid, parent, eid)
        visited.append(nid)
        visited_set.add(nid)
        node_pt = gb.coords[nid]
        for other, current in list(remaining.items()):
            d = haversine_m(node_pt, gb.coords[other])
            if d < current[0]:
                remaining[other] = (d, nid)
    # Short inter-DT 11 kV lateral ties.
    lateral_count = 0
    dt_ids = [item[0] for item in dt_nodes]
    pair_candidates: list[tuple[float, str, str]] = []
    for i, a in enumerate(dt_ids):
        pa = gb.coords[a]
        for b in dt_ids[i + 1 :]:
            d = haversine_m(pa, gb.coords[b])
            if d <= 520.0:
                pair_candidates.append((d, a, b))
    pair_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    lateral_degree: dict[str, int] = {}
    for _d, a, b in pair_candidates:
        if lateral_count >= 80:
            break
        if gb.parent.get(a) == b or gb.parent.get(b) == a:
            continue
        if lateral_degree.get(a, 0) >= 2 or lateral_degree.get(b, 0) >= 2:
            continue
        key = gb.pair_key(a, b, "11")
        if key in gb.edge_pairs:
            continue
        eid = gb.add_edge(
            f"E-11-L{lateral_count + 1:03d}",
            a,
            b,
            "11",
            5,
            "lateral11",
            f"11 kV lateral tie {gb.nodes[a]['label']} ↔ {gb.nodes[b]['label']}",
            flow=False,
            status="normally_open",
            extra={"supplemental": True},
        )
        if eid is not None:
            lateral_count += 1
            lateral_degree[a] = lateral_degree.get(a, 0) + 1
            lateral_degree[b] = lateral_degree.get(b, 0) + 1


# ---------------------------------------------------------------------------
# OSM line geometry merge
# ---------------------------------------------------------------------------
def merge_osm_lines(gb: GraphBuilder, line_elements: list[Js], summary: dict[str, Any]) -> None:
    if not line_elements:
        return
    voltage_nodes: dict[str, list[str]] = {}
    for nid in gb.node_order:
        node = gb.nodes[nid]
        tier = str(node["voltage"])
        if node["kind"] in ("power_plant", "eht_gate", "substation_400") or "400" in tier:
            voltage_nodes.setdefault("400", []).append(nid)
        if node["graphTier"] in (1, 2) and node["kind"] != "ward_dt":
            voltage_nodes.setdefault("230", []).append(nid)
        if node["graphTier"] in (2, 3) and node["kind"] != "ward_dt":
            voltage_nodes.setdefault("110", []).append(nid)
        if node["graphTier"] in (3, 4) and node["kind"] != "ward_dt":
            voltage_nodes.setdefault("33", []).append(nid)
    clipped_total = 0
    used_total = 0
    for el in line_elements:
        tags = cast(Js, el.get("tags") or {})
        volts = parse_voltages(cast(str | None, tags.get("voltage")))
        if not volts:
            continue
        interesting = [v for v in (400, 230, 110, 33) if v in volts]
        if not interesting:
            continue
        voltage_int = interesting[0]
        voltage = str(voltage_int)
        geom = element_geometry(el)
        if len(geom) < 2:
            continue
        parts = clip_polyline(geom, gb.ring)
        if not parts:
            continue
        clipped_total += 1
        osm_way_id = str(el.get("id"))
        for part_index, part in enumerate(parts):
            if len(part) < 2:
                continue
            part = decimate(part, 14.0)
            part_len = sum(haversine_m(part[i], part[i + 1]) for i in range(len(part) - 1))
            if part_len < 120.0:
                continue
            candidates = voltage_nodes.get(voltage, [])
            if not candidates:
                continue
            a_end = part[0]
            b_end = part[-1]
            start_node = min(candidates, key=lambda nid: haversine_m(a_end, gb.coords[nid]))
            end_node = min(candidates, key=lambda nid: haversine_m(b_end, gb.coords[nid]))
            if start_node == end_node:
                continue
            if haversine_m(a_end, gb.coords[start_node]) > 1400.0:
                continue
            if haversine_m(b_end, gb.coords[end_node]) > 1400.0:
                continue
            # Replace an existing catalog edge between the same endpoints if present.
            existing_key = gb.pair_key(start_node, end_node, voltage)
            existing_id = gb.edge_pairs.get(existing_key)
            if existing_id is not None:
                edge = gb.edges[existing_id]
                if edge.get("geometrySource") == "osm":
                    continue
                edge_from = str(edge["from"])
                edge_to = str(edge["to"])
                if edge_from == start_node and edge_to == end_node:
                    aligned_part = part
                elif edge_from == end_node and edge_to == start_node:
                    aligned_part = list(reversed(part))
                else:
                    continue
                candidate_pts = [gb.coords[edge_from], *aligned_part, gb.coords[edge_to]]
                candidate_pts[0] = round6_pt(candidate_pts[0])
                candidate_pts[-1] = round6_pt(candidate_pts[-1])
                if not polyline_inside(candidate_pts, gb.ring, 20.0):
                    continue
                old_len = float(edge.get("lengthM", 0.0))
                new_len = sum(
                    haversine_m(candidate_pts[i], candidate_pts[i + 1])
                    for i in range(len(candidate_pts) - 1)
                )
                if old_len > 0 and new_len > old_len * 2.4:
                    continue
                edge["_coords"] = [round6_pt(p) for p in candidate_pts]
                edge["lengthM"] = round(new_len, 1)
                edge["geometrySource"] = "osm"
                edge["osm"] = True
                edge["osmId"] = f"osm:way/{osm_way_id}"
                used_total += 1
                continue
            # Add supplemental real OSM line if the pair isn't already linked.
            tier_by_voltage = {"400": 1, "230": 2, "110": 3, "33": 4}
            eid = gb.add_edge(
                f"E-OSM-{voltage}-{osm_way_id}-{part_index}",
                start_node,
                end_node,
                voltage,
                tier_by_voltage[voltage],
                "osm_line",
                f"OSM {voltage} kV line way/{osm_way_id}",
                source="osm",
                coords_override=part,
                flow=False,
                extra={
                    "geometrySource": "osm",
                    "osmId": f"osm:way/{osm_way_id}",
                    "supplemental": True,
                },
            )
            if eid is not None:
                used_total += 1
    summary["linesClipped"] = clipped_total
    summary["linesUsed"] = used_total
    summary["linesInside"] = max(int(summary.get("linesInside", 0)), clipped_total)


# ---------------------------------------------------------------------------
# Finalize dataset
# ---------------------------------------------------------------------------
def finalize_nodes(gb: GraphBuilder) -> None:
    roots = set(ROOT_PLANT_IDS)
    for nid in gb.node_order:
        node = gb.nodes[nid]
        chain = gb.upstream_chain(nid)
        if not chain:
            raise RuntimeError(f"Empty upstream chain for {nid}")
        if chain[-1] not in roots:
            raise RuntimeError(f"Chain for {nid} terminates at non-root {chain[-1]}")
        node["parentId"] = gb.parent.get(nid)
        node["parentEdgeId"] = gb.parent_edge.get(nid)
        node["upstreamChain"] = chain
        node["upstreamHops"] = len(chain) - 1
        node["coordinates"] = [round6(gb.coords[nid][0]), round6(gb.coords[nid][1])]


def feature_collection(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": features}


def build_output(
    ring: list[Pt],
    gb: GraphBuilder,
    meta: dict[str, Any],
    osm_summary: dict[str, Any],
    boundary_meta: dict[str, Any],
) -> Js:
    finalize_nodes(gb)
    node_features: list[dict[str, Any]] = []
    dt_features: list[dict[str, Any]] = []
    for nid in gb.node_order:
        node = gb.nodes[nid]
        clean = {k: v for k, v in node.items() if k != "coordinates"}
        coords = cast(list[float], node["coordinates"])
        feat = {
            "type": "Feature",
            "id": nid,
            "properties": clean,
            "geometry": {"type": "Point", "coordinates": coords},
        }
        if node["kind"] == "ward_dt":
            dt_features.append(feat)
        else:
            node_features.append(feat)

    edge_features: list[dict[str, Any]] = []
    for eid in gb.edge_order:
        edge = gb.edges[eid]
        edge_coords = cast(list[Pt], edge["_coords"])
        props = {k: v for k, v in edge.items() if k != "_coords"}
        props["coordinates"] = edge_coords
        edge_features.append(
            {
                "type": "Feature",
                "id": eid,
                "properties": props,
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[p[0], p[1]] for p in edge_coords],
                },
            }
        )

    tie_features: list[dict[str, Any]] = []
    for tie in gb.tie_switches:
        clean = {k: v for k, v in tie.items() if k not in ("lng", "lat")}
        tie_features.append(
            {
                "type": "Feature",
                "id": str(tie["id"]),
                "properties": clean,
                "geometry": {
                    "type": "Point",
                    "coordinates": [tie["lng"], tie["lat"]],
                },
            }
        )

    nodes_dist = {
        "power_plant": 0,
        "eht_gate": 0,
        "substation_400": 0,
        "substation_230": 0,
        "substation_110": 0,
        "distribution_33": 0,
        "der_solar": 0,
        "der_wind": 0,
        "der_bess": 0,
        "ward_dt": 0,
    }
    for nid in gb.node_order:
        kind = str(gb.nodes[nid]["kind"])
        if kind in nodes_dist:
            nodes_dist[kind] += 1
    edge_dist = {
        "tier1": 0,
        "tier2": 0,
        "tier3": 0,
        "tier4": 0,
        "tier5": 0,
        "ties": 0,
        "osm": 0,
        "flow": 0,
    }
    osm_by_tier: dict[str, int] = {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0, "6": 0}
    for nid in gb.node_order:
        node = gb.nodes[nid]
        if node.get("osm"):
            osm_by_tier[str(node["graphTier"])] = osm_by_tier.get(str(node["graphTier"]), 0) + 1
    for eid in gb.edge_order:
        edge = gb.edges[eid]
        tier = int(edge["tier"])
        edge_dist[f"tier{tier}"] = edge_dist.get(f"tier{tier}", 0) + 1
        if edge["kind"] == "tie":
            edge_dist["ties"] += 1
        if edge.get("osm"):
            edge_dist["osm"] += 1
            osm_by_tier[str(tier)] = osm_by_tier.get(str(tier), 0) + 1
        if edge.get("flow"):
            edge_dist["flow"] += 1

    plants_total = nodes_dist["power_plant"] + nodes_dist["eht_gate"]
    substations_total = (
        nodes_dist["substation_400"]
        + nodes_dist["substation_230"]
        + nodes_dist["substation_110"]
        + nodes_dist["distribution_33"]
    )
    stats: Js = {
        "plants": plants_total,
        "powerPlants": nodes_dist["power_plant"],
        "ehtGates": nodes_dist["eht_gate"],
        "substations400": nodes_dist["substation_400"],
        "substations230": nodes_dist["substation_230"],
        "substations110": nodes_dist["substation_110"],
        "distribution33": nodes_dist["distribution_33"],
        "substations": substations_total,
        "wardDts": nodes_dist["ward_dt"],
        "derSites": nodes_dist["der_solar"] + nodes_dist["der_wind"] + nodes_dist["der_bess"],
        "derBreakdown": {
            "solar": nodes_dist["der_solar"],
            "wind": nodes_dist["der_wind"],
            "bess": nodes_dist["der_bess"],
        },
        "zones": len(ZONES),
        "ties": len(gb.tie_switches),
        "edges": len(gb.edge_order),
        "edgesByTier": edge_dist,
        "nodesByKind": nodes_dist,
        "osmByTier": osm_by_tier,
        "flowEdges": edge_dist["flow"],
        "structures": len(gb.structures),
        "totalNodes": len(gb.node_order),
    }

    zones_json: list[Js] = []
    for zone_id, zone_name, center in ZONES:
        center_pt = snap_inside(center, ring, 60.0)
        zones_json.append(
            {
                "id": zone_id,
                "name": zone_name,
                "center": [center_pt[0], center_pt[1]],
            }
        )

    return {
        "meta": {
            "name": "Greater Chennai 6-Tier Power Distribution Network",
            "version": "6.2",
            "step": "02",
            "datum": "WGS 84",
            "generatedBy": "scripts/build_chennai_massive_grid.py",
            "boundary": boundary_meta,
            "overpass": {
                "status": meta.get("status"),
                "mirror": meta.get("mirror"),
                "source": meta.get("source", "live" if meta.get("status") == "ok" else "fallback"),
                "note": meta.get("note"),
                "rawElements": meta.get("rawElements"),
                "insideElements": meta.get("insideElements"),
                "attempts": meta.get("attempts"),
                "osm": osm_summary,
            },
            "sensorLabels": {"metered": METERED, "unmetered": UNMETERED},
            "sources": [
                "OpenStreetMap Overpass API (live fetch with retry)",
                "TANTRANSCO 400/230/110 kV registry",
                "TANGEDCO 33/11 kV distribution catalog",
                "OpenStreetMap Nominatim relation 1766358 boundary",
            ],
        },
        "zones": zones_json,
        "nodes": feature_collection(node_features),
        "dts": feature_collection(dt_features),
        "edges": feature_collection(edge_features),
        "ties": feature_collection(tie_features),
        "structures": feature_collection(gb.structures),
        "stats": stats,
    }


def parse_boundary_meta() -> dict[str, Any]:
    text = GRID_JS.read_text(encoding="utf-8")
    found = re.search(r"boundary: \{(.*?)\n      \}", text, re.S)
    meta: dict[str, Any] = {
        "source": "OpenStreetMap Nominatim relation 1766358 — Chennai, Tamil Nadu, India",
        "osmRelation": 1766358,
        "rawRingCoordinates": 550,
        "ringCoordinates": 255,
        "uniqueVertices": 254,
        "simplificationToleranceDeg": 0.0004,
        "interiorEnclaveFilled": True,
    }
    if found:
        for key in ("source", "osmRelation", "rawRingCoordinates", "ringCoordinates"):
            m = re.search(rf"{key}:\s*(?:'([^']*)'|([-\d.]+))", found.group(1))
            if m:
                raw = m.group(1) if m.group(1) is not None else m.group(2)
                if raw is not None:
                    try:
                        meta[key] = int(raw) if raw.replace(".", "", 1).isdigit() else raw
                    except ValueError:
                        meta[key] = raw
    return meta


def orient_edges(gb: GraphBuilder) -> None:
    """Orient every edge strictly upstream -> downstream with matching coordinates."""
    for eid in gb.edge_order:
        edge = gb.edges[eid]
        frm = str(edge["from"])
        to = str(edge["to"])
        df = len(gb.upstream_chain(frm))
        dt = len(gb.upstream_chain(to))
        swap = False
        if gb.parent.get(to) == frm:
            swap = False
        elif gb.parent.get(frm) == to or df > dt or (df == dt and frm > to):
            swap = True
        if swap:
            edge["from"], edge["to"] = to, frm
            edge["_coords"] = list(reversed(cast(list[Pt], edge["_coords"])))
        edge["oriented"] = "upstream-downstream"
    for tie in gb.tie_switches:
        tie_edge_id = tie.get("edgeId")
        tie_edge = gb.edges.get(str(tie_edge_id)) if tie_edge_id is not None else None
        if tie_edge is not None:
            tie["from"] = tie_edge["from"]
            tie["to"] = tie_edge["to"]


def validate(gb: GraphBuilder, ring: list[Pt], stats: Js) -> None:
    if int(stats["plants"]) < 6:
        raise RuntimeError("Expected at least 6 plants / EHT gates")
    if int(stats["substations400"]) < 3:
        raise RuntimeError("Expected at least 3 400 kV substations")
    if int(stats["substations230"]) + int(stats["substations110"]) < 40:
        raise RuntimeError("Expected at least 40 230/110 kV substations")
    if int(stats["wardDts"]) < 300 or int(stats["wardDts"]) > 450:
        raise RuntimeError("Ward DT count must be between 300 and 450")
    if int(stats["edges"]) < 450:
        raise RuntimeError("Expected at least 450 feeder/backbone segments")
    if int(stats["ties"]) < 12:
        raise RuntimeError("Expected at least 12 FLISR tie switches")
    for nid in gb.node_order:
        pt = gb.coords[nid]
        if not point_in_ring(pt, ring):
            raise RuntimeError(f"Node outside boundary: {nid}")
        if dist_to_boundary_m(pt, ring) < 5.0 and gb.nodes[nid]["kind"] != "power_plant":
            raise RuntimeError(f"Node too close to boundary: {nid}")
        node = gb.nodes[nid]
        if node["kind"] == "ward_dt" and dist_to_boundary_m(pt, ring) < 118.0:
            raise RuntimeError(f"Ward DT violates coastal inset: {nid}")
        chain = gb.upstream_chain(nid)
        if not chain or chain[-1] not in ROOT_PLANT_IDS:
            raise RuntimeError(f"Orphan or disconnected node: {nid}")
        if node["kind"] == "ward_dt" and not any(
            gb.nodes[cid]["kind"] == "distribution_33" for cid in chain
        ):
            raise RuntimeError(f"Ward DT chain skips 33/11 kV distribution: {nid}")
    zones_110 = {
        str(gb.nodes[nid]["zoneId"])
        for nid in gb.node_order
        if gb.nodes[nid]["kind"] == "substation_110"
    }
    if len(zones_110) < 15:
        raise RuntimeError(f"110 kV stations cover only {len(zones_110)} of 15 GCC zones")
    zones_dt = {
        str(gb.nodes[nid]["zoneId"]) for nid in gb.node_order if gb.nodes[nid]["kind"] == "ward_dt"
    }
    if len(zones_dt) < 15:
        raise RuntimeError(f"Ward DTs cover only {len(zones_dt)} of 15 GCC zones")
    for eid in gb.edge_order:
        edge = gb.edges[eid]
        coords = cast(list[Pt], edge["_coords"])
        if not polyline_inside(coords, ring, 18.0):
            raise RuntimeError(f"Edge leaves boundary: {eid} ({edge['name']})")
        frm = str(edge["from"])
        to = str(edge["to"])
        if round6_pt(coords[0]) != round6_pt(gb.coords[frm]):
            raise RuntimeError(f"Edge start not at upstream node: {eid}")
        if round6_pt(coords[-1]) != round6_pt(gb.coords[to]):
            raise RuntimeError(f"Edge end not at downstream node: {eid}")
        df = len(gb.upstream_chain(frm))
        dt = len(gb.upstream_chain(to))
        if df > dt or (df == dt and frm > to):
            raise RuntimeError(f"Edge not oriented upstream -> downstream: {eid}")
    for structure in gb.structures:
        ring_coords = cast(list[list[float]], structure["geometry"]["coordinates"][0])
        for coord in ring_coords:
            if not point_in_ring((float(coord[0]), float(coord[1])), ring):
                raise RuntimeError(f"Structure outside boundary: {structure['id']}")


def main() -> None:
    started = time.time()
    ring = load_boundary()
    router = Router(ring)
    overpass, overpass_meta = fetch_overpass()
    gb = GraphBuilder(ring, router)
    create_catalog_nodes(gb)
    osm_summary = ingest_osm(gb, overpass, overpass_meta)
    transformer_pts = cast(list[Pt], overpass_meta.pop("_transformer_pts", []))
    line_elements = cast(list[Js], overpass_meta.pop("_line_elements", []))
    wire_core_graph(gb)
    build_ward_dts(gb, transformer_pts)
    osm_summary["transformersUsed"] = sum(
        1
        for nid in gb.node_order
        if gb.nodes[nid]["kind"] == "ward_dt" and gb.nodes[nid]["source"] == "osm"
    )
    merge_osm_lines(gb, line_elements, osm_summary)
    orient_edges(gb)
    # Wire any OSM 110/230 nodes added by ingest_osm (already handled in wire_core_graph
    # because those loops sweep all nodes after ingest). Ensure DER stays connected.
    gb.build_structures()
    boundary_meta = parse_boundary_meta()
    # Validate the graph before serializing the final static dataset.
    validate(
        gb,
        ring,
        cast(Js, build_output(ring, gb, overpass_meta, osm_summary, boundary_meta)["stats"]),
    )
    output = build_output(ring, gb, overpass_meta, osm_summary, boundary_meta)
    stats_typed = cast(Js, output["stats"])
    payload = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
    header = (
        "/* GRIDMIND · Greater Chennai 6-Tier Power Distribution Network\n"
        " * Generated by scripts/build_chennai_massive_grid.py — do not edit by hand.\n"
        " * Datum: WGS 84 · coordinates [longitude, latitude] · clipped to the\n"
        " * authentic 254-vertex Greater Chennai boundary.\n"
        " */\n"
        "(function () {\n"
        "  'use strict';\n"
        f"  window.GRIDMIND_CHENNAI_DISTRIBUTION = {payload};\n"
        "  var data = window.GRIDMIND_CHENNAI_DATA;\n"
        "  if (data) {\n"
        "    data.distribution = window.GRIDMIND_CHENNAI_DISTRIBUTION;\n"
        "    data.network6Tier = window.GRIDMIND_CHENNAI_DISTRIBUTION.stats;\n"
        "  }\n"
        "})();\n"
    )
    OUT_JS.write_text(header, encoding="utf-8")
    elapsed = round(time.time() - started, 2)
    print(
        json.dumps(
            {
                "output": str(OUT_JS),
                "bytes": OUT_JS.stat().st_size,
                "elapsedSeconds": elapsed,
                "overpassStatus": overpass_meta.get("status"),
                "overpassMirror": overpass_meta.get("mirror"),
                "osm": osm_summary,
                "stats": stats_typed,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
