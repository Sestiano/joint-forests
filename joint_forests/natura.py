"""Natura 2000 sites (EEA, CC BY 4.0) with the habitat types listed in their standard data forms.

The EEA publishes the site boundaries (GeoPackage) and the standard data forms (CSV tables) once a year.
This module keeps the sites of one country in a small GeoPackage and their habitat types in a JSON file;
both are optional, and a failed download only leaves the corridors without Natura 2000 information.
"""

import csv
import io
import json
import logging
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd

log = logging.getLogger(__name__)


def _pick(columns, *names):
    """The first column whose upper-case name is among names."""
    upper = {c.upper(): c for c in columns}
    return next((upper[n] for n in names if n in upper), None)


def sites_from_zip(path, country):
    """Site polygons of one country (EPSG:4326) from the EEA vector zip."""
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path) as z:
        gpkg = next(n for n in z.namelist() if n.lower().endswith(".gpkg"))
        z.extract(gpkg, tmp)
        gdf = gpd.read_file(Path(tmp) / gpkg, engine="pyogrio")
    ms = _pick(gdf.columns, "MS", "COUNTRY_CODE")
    if ms:
        gdf = gdf[gdf[ms] == country]
    code, name, kind = (_pick(gdf.columns, *n) for n in (("SITECODE",), ("SITENAME",), ("SITETYPE",)))
    out = gpd.GeoDataFrame({"code": gdf[code], "name": gdf[name], "type": gdf[kind] if kind else None},
                           geometry=gdf.geometry, crs=gdf.crs).to_crs("EPSG:4326")
    return out.reset_index(drop=True)


def habitats_from_zip(path, country):
    """{site code: [[habitat code, description, cover ha], ...]} from the EEA tabular zip, largest first."""
    out = {}
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if Path(n).name.upper().endswith("HABITATS.CSV"))
        with z.open(name) as f:
            rows = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace"))
            cols = rows.fieldnames
            site, hab, desc, cover = (_pick(cols, *n) for n in (("SITECODE",), ("HABITATCODE",), ("DESCRIPTION",),
                                                              ("COVER_HA",)))
            for r in rows:
                if not r[site].startswith(country):
                    continue
                try:
                    ha = float(r[cover]) if cover and r[cover] else 0.0
                except ValueError:
                    ha = 0.0
                out.setdefault(r[site], []).append([r[hab], r[desc] if desc else "", round(ha, 1)])
    for k in out:
        out[k].sort(key=lambda h: -h[2])
    return out


def build(cfg, raw_dir, fetch):
    """Download and convert the EEA data once; return (sites path, habitats path) or None."""
    n = cfg["natura2000"]
    sites_path, habitats_path = raw_dir / "natura2000.gpkg", raw_dir / "natura2000_habitats.json"
    if sites_path.exists() and habitats_path.exists():
        return sites_path, habitats_path
    try:
        vector, tabular = raw_dir / "natura2000_vector.zip", raw_dir / "natura2000_tabular.zip"
        fetch(n["vector_url"], vector)
        fetch(n["tabular_url"], tabular)
        sites_from_zip(vector, n["country"]).to_file(sites_path, driver="GPKG", engine="pyogrio")
        habitats_path.write_text(json.dumps(habitats_from_zip(tabular, n["country"]), ensure_ascii=False))
        vector.unlink()
        tabular.unlink()
        return sites_path, habitats_path
    except Exception as e:  # optional data: the analysis goes on without it
        log.warning("Natura 2000 not available: %s", e)
        return None


def near(sites, habitats, geometry, distance_m, top=5):
    """Sites (grid CRS) within distance_m of a geometry, with their largest habitat types."""
    hits = sites[sites.distance(geometry) <= distance_m]
    return [{"code": r.code, "name": r.name, "type": r.type,
             "habitats": habitats.get(r.code, [])[:top]} for r in hits.itertuples()]
