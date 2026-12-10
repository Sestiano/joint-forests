"""OpenStreetMap layers for the whole country, from a Geofabrik extract.

osmium-tool filters the extract and exports each layer as GeoJSON lines; GDAL's ogr2ogr streams them
into one national GeoPackage (a SQLite file with spatial indexes), so the whole country never has to
fit in memory. Each study area then reads only the features in its bounding box. Needs osmium-tool
and gdal-bin (apt install osmium-tool gdal-bin).
"""

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

log = logging.getLogger(__name__)

LINES = ["LineString", "MultiLineString"]
POLYGONS = ["Polygon", "MultiPolygon"]
POINTS = ["Point"]
# name: (osmium tags-filter expressions, geometry types, required key and values, columns kept)
LAYERS = {
    "roads": (["w/highway=motorway,trunk,primary,secondary"], LINES,
              ("highway", ["motorway", "trunk", "primary", "secondary"]), ["name", "highway", "tunnel", "bridge"]),
    "railways": (["w/railway=rail"], LINES, ("railway", ["rail"]), ["name", "railway", "tunnel", "bridge"]),
    "rivers": (["w/waterway=river"], LINES, ("waterway", ["river"]), ["name", "waterway"]),
    "orchards": (["wr/landuse=orchard,vineyard"], POLYGONS, ("landuse", ["orchard", "vineyard"]), ["landuse"]),
    "admin": (["r/admin_level=4,6,8"], POLYGONS, ("boundary", ["administrative"]),
              ["name", "name:it", "admin_level", "ISO3166-2"]),
    "places": (["n/place=city,town,village"], POINTS, ("place", ["city", "town", "village"]),
               ["name", "place", "population"]),
    "protected": (["wr/boundary=protected_area,national_park", "wr/leisure=nature_reserve"], POLYGONS, None,
                  ["name", "boundary", "protect_class", "leisure"]),
}
# Tunnels and bridges let animals pass (over or under), so they are not barriers.
PASSABLE = ["tunnel", "bridge"]
SIMPLIFY_DEG = 0.00005  # about 5 m: polygon outlines, far below the 30 m grid


def drop_passable(gdf):
    """Remove tunnels and bridges, which do not block animals."""
    for tag in PASSABLE:
        if tag in gdf.columns:
            gdf = gdf[gdf[tag].isna() | (gdf[tag] == "no")]
    return gdf


def _run(*args):
    subprocess.run(args, check=True, capture_output=True, text=True)


def _quote(field):
    return '"' + field.replace('"', '""') + '"'


def _where(layer, fields):
    """OGR SQL filter for one layer: required tag values, passable structures, geometry types."""
    _, types, required, _ = LAYERS[layer]
    parts = ["OGR_GEOMETRY IN (" + ", ".join(f"'{t}'" for t in types) + ")"]
    if required:
        key, values = required
        if key not in fields:
            return None  # nothing of this layer in the extract
        parts.append(f"{_quote(key)} IN (" + ", ".join(f"'{v}'" for v in values) + ")")
    if layer in ("roads", "railways"):
        parts += [f"({_quote(t)} IS NULL OR {_quote(t)} = 'no')" for t in PASSABLE if t in fields]
    return " AND ".join(parts)


def convert(pbf, layer, gpkg, workdir):
    """Filter one layer out of an OSM file and append it to the GeoPackage; return the feature count."""
    exprs, types, _, columns = LAYERS[layer]
    filtered, features = workdir / f"{layer}.osm.pbf", workdir / f"{layer}.geojsonseq"
    _run("osmium", "tags-filter", str(pbf), *exprs, "-o", str(filtered), "--overwrite")
    _run("osmium", "export", str(filtered), "-f", "geojsonseq", "-x", "print_record_separator=false",
         "-o", str(features), "--overwrite")
    with open(features, "rb") as f:
        empty = not f.read(4096).strip()
    fields = [] if empty else list(pyogrio.read_info(features)["fields"])
    where = None if empty else _where(layer, fields)
    if where is None:
        gpd.GeoDataFrame({c: pd.Series(dtype=str) for c in columns}, geometry=[], crs="EPSG:4326") \
            .to_file(gpkg, layer=layer, driver="GPKG", engine="pyogrio")
        return 0
    keep = [c for c in columns if c in fields]
    args = ["ogr2ogr", "-f", "GPKG", str(gpkg), str(features), "-nln", layer, "-where", where,
            "-nlt", "PROMOTE_TO_MULTI" if types[0] != "Point" else "POINT", "-a_srs", "EPSG:4326"]
    if keep:
        args += ["-select", ",".join(keep)]
    if types is POLYGONS:
        args += ["-simplify", str(SIMPLIFY_DEG)]
    if gpkg.exists():
        args.insert(1, "-update")
    _run(*args)
    return pyogrio.read_info(gpkg, layer=layer)["features"]


def build(pbf, path):
    """Write every layer of the OSM extract `pbf` to the GeoPackage `path`."""
    for tool in ("osmium", "ogr2ogr"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool} is required: apt install osmium-tool gdal-bin")
    path = Path(path)
    part = path.with_suffix(".part.gpkg")
    part.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # one pass over the whole extract, then each layer from the much smaller result
        everything = tmp / "all.osm.pbf"
        _run("osmium", "tags-filter", str(pbf), *[e for exprs, *_ in LAYERS.values() for e in exprs],
             "-o", str(everything), "--overwrite")
        for layer in LAYERS:
            log.info("OSM %s: %d features", layer, convert(everything, layer, part, tmp))
    part.rename(path)


def read(path, layer, bounds, where=None):
    """Features of a layer intersecting (west, south, east, north) in WGS84; missing columns are added."""
    gdf = gpd.read_file(path, layer=layer, bbox=tuple(bounds), where=where, engine="pyogrio")
    for c in LAYERS[layer][3]:
        if c not in gdf.columns:
            gdf[c] = pd.NA
    return gdf
