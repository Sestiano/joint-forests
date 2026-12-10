"""Study areas: the Italian regions (with the autonomous provinces of Trento and Bolzano in place of
Trentino-Alto Adige) and the national parks, read from the national OSM GeoPackage."""

import json
import re
import unicodedata

import geopandas as gpd
import pandas as pd

from . import osm

# ISO 3166-2 code: (slug, display name, OSM names accepted when the code is missing)
REGIONS = {
    "IT-21": ("piemonte", "Piemonte", ["Piemonte"]),
    "IT-23": ("valle-d-aosta", "Valle d'Aosta", ["Valle d'Aosta", "Valle d'Aosta / Vallée d'Aoste"]),
    "IT-25": ("lombardia", "Lombardia", ["Lombardia"]),
    "IT-TN": ("trentino", "Trentino", ["Trentino", "Provincia autonoma di Trento"]),
    "IT-BZ": ("alto-adige", "Alto Adige", ["Südtirol - Alto Adige", "Alto Adige", "Provincia autonoma di Bolzano"]),
    "IT-34": ("veneto", "Veneto", ["Veneto"]),
    "IT-36": ("friuli-venezia-giulia", "Friuli Venezia Giulia", ["Friuli-Venezia Giulia", "Friuli Venezia Giulia"]),
    "IT-42": ("liguria", "Liguria", ["Liguria"]),
    "IT-45": ("emilia-romagna", "Emilia-Romagna", ["Emilia-Romagna"]),
    "IT-52": ("toscana", "Toscana", ["Toscana"]),
    "IT-55": ("umbria", "Umbria", ["Umbria"]),
    "IT-57": ("marche", "Marche", ["Marche"]),
    "IT-62": ("lazio", "Lazio", ["Lazio"]),
    "IT-65": ("abruzzo", "Abruzzo", ["Abruzzo"]),
    "IT-67": ("molise", "Molise", ["Molise"]),
    "IT-72": ("campania", "Campania", ["Campania"]),
    "IT-75": ("puglia", "Puglia", ["Puglia"]),
    "IT-77": ("basilicata", "Basilicata", ["Basilicata"]),
    "IT-78": ("calabria", "Calabria", ["Calabria"]),
    "IT-82": ("sicilia", "Sicilia", ["Sicilia"]),
    "IT-88": ("sardegna", "Sardegna", ["Sardegna", "Sardigna/Sardegna"]),
}
PARK_PREFIX = re.compile(r"^parco nazionale\s+(?:del(?:lo|la|le|l'|i)?|degli|dei)?\s*", re.IGNORECASE)


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def utm_crs(geometry):
    """EPSG code of the WGS84 UTM zone (northern hemisphere) at the geometry's centroid."""
    lon = geometry.centroid.x
    return f"EPSG:{32600 + int((lon + 180) // 6) + 1}"


def regions(admin):
    rows = []
    for code, (slug, name, names) in REGIONS.items():
        level = "6" if code in ("IT-TN", "IT-BZ") else "4"
        cand = admin[admin["admin_level"].astype(str) == level]
        hit = cand[cand["ISO3166-2"] == code] if "ISO3166-2" in cand else cand.iloc[:0]
        if hit.empty:
            hit = cand[cand["name"].isin(names) | cand.get("name:it", pd.Series(dtype=str)).isin(names)]
        if not hit.empty:
            rows.append({"slug": slug, "name": name, "kind": "regione", "geometry": hit.geometry.union_all()})
    return rows


def parks(protected, min_km2):
    """National parks: OSM boundary=national_park or protect_class 2, larger than min_km2."""
    p = protected[(protected["boundary"] == "national_park") | (protected["protect_class"].astype(str) == "2")]
    p = p[p["name"].fillna("").str.lower().str.startswith("parco nazionale")]
    rows = []
    for name, group in p.groupby("name"):
        geom = group.geometry.union_all()
        if gpd.GeoSeries([geom], crs="EPSG:4326").to_crs(utm_crs(geom)).area.iloc[0] / 1e6 < min_km2:
            continue
        short = PARK_PREFIX.sub("", name).strip() or name
        rows.append({"slug": f"parco-{slugify(short)}", "name": name, "kind": "parco", "geometry": geom})
    return rows


def catalog(osm_path, min_park_km2):
    """GeoDataFrame of the study areas with slug, name, kind, crs and area in km2."""
    italy = (6.0, 35.0, 19.0, 47.5)
    admin = osm.read(osm_path, "admin", italy, where="admin_level IN ('4', '6')")
    protected = osm.read(osm_path, "protected", italy, where="boundary = 'national_park' OR protect_class = '2'")
    rows = regions(admin) + parks(protected, min_park_km2)
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")
    gdf["crs"] = [utm_crs(g) for g in gdf.geometry]
    gdf["km2"] = [round(gpd.GeoSeries([g], crs="EPSG:4326").to_crs(c).area.iloc[0] / 1e6, 1)
                  for g, c in zip(gdf.geometry, gdf["crs"])]
    return gdf.drop_duplicates("slug").reset_index(drop=True)


def select(cat, which):
    """Areas for a selection: a slug, a comma-separated list of slugs, 'regioni', 'parchi' or 'tutte'."""
    if which == "tutte":
        return cat
    if which in ("regioni", "parchi"):
        return cat[cat["kind"] == {"regioni": "regione", "parchi": "parco"}[which]]
    wanted = [s.strip() for s in which.split(",") if s.strip()]
    missing = set(wanted) - set(cat["slug"])
    if missing:
        raise ValueError(f"Unknown areas: {', '.join(sorted(missing))}")
    return cat[cat["slug"].isin(wanted)]


def save(cat, path):
    path.write_text(cat.to_json(drop_id=True), encoding="utf-8")


def load(path):
    return gpd.read_file(path)


def slugs_json(cat):
    return json.dumps(cat["slug"].tolist())
