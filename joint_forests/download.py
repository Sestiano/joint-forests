"""Download and cache the input data: the national OSM extract, ESA WorldCover and Copernicus DEM tiles."""

import json
import logging
import math
from pathlib import Path

import geopandas as gpd
import requests

from . import natura, osm

log = logging.getLogger(__name__)


def worldcover_tiles(bounds):
    """Names of the 3x3 degree WorldCover tiles covering (west, south, east, north)."""
    west, south, east, north = bounds
    names = []
    for lat in range(3 * math.floor(south / 3), math.ceil(north), 3):
        for lon in range(3 * math.floor(west / 3), math.ceil(east), 3):
            ns = f"N{lat:02d}" if lat >= 0 else f"S{-lat:02d}"
            ew = f"E{lon:03d}" if lon >= 0 else f"W{-lon:03d}"
            names.append(ns + ew)
    return names


def _fetch(url, path):
    log.info("Downloading %s", url)
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(path.with_suffix(".part"), "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
    path.with_suffix(".part").rename(path)


def worldcover(cfg, raw_dir, bounds):
    """Download the WorldCover tiles covering bounds; return their local paths. Tiles over open sea
    do not exist and are skipped."""
    paths = []
    for tile in worldcover_tiles(bounds):
        path = raw_dir / f"worldcover_{tile}.tif"
        try:
            if not path.exists():
                _fetch(cfg["data"]["worldcover_url"].format(tile=tile), path)
            paths.append(path)
        except requests.HTTPError as e:
            log.warning("WorldCover tile %s not available: %s", tile, e)
    if not paths:
        raise RuntimeError(f"No WorldCover tile for {bounds}")
    return paths


def dem_tiles(bounds):
    """Names of the 1x1 degree Copernicus GLO-30 tiles covering (west, south, east, north)."""
    west, south, east, north = bounds
    return [f"Copernicus_DSM_COG_10_N{lat:02d}_00_E{lon:03d}_00_DEM"
            for lat in range(math.floor(south), math.ceil(north))
            for lon in range(math.floor(west), math.ceil(east))]


def dem(cfg, raw_dir, bounds):
    """Download the DEM tiles; the DEM only adds relief and elevations, so failures are not fatal."""
    paths = []
    for tile in dem_tiles(bounds):
        path = raw_dir / f"{tile}.tif"
        try:
            if not path.exists():
                _fetch(cfg["data"]["dem_url"].format(tile=tile), path)
            paths.append(path)
        except requests.RequestException as e:
            log.warning("DEM tile %s not available: %s", tile, e)
    return paths


def national_osm(cfg):
    """The national OSM GeoPackage, built from the Geofabrik extract on first use."""
    raw_dir = Path(cfg["data"]["raw_dir"])
    raw_dir.mkdir(parents=True, exist_ok=True)
    gpkg = raw_dir / cfg["data"]["osm_gpkg"]
    if not gpkg.exists():
        pbf = raw_dir / Path(cfg["data"]["osm_pbf_url"]).name
        if not pbf.exists():
            _fetch(cfg["data"]["osm_pbf_url"], pbf)
        osm.build(pbf, gpkg)
        pbf.unlink()  # 2 GB, no longer needed
    natura.build(cfg, raw_dir, _fetch)
    return gpkg


def area_inputs(cfg, entry, osm_gpkg):
    """Boundary (WGS84), WorldCover and DEM tile paths, and OSM layers for one study area."""
    raw_dir = Path(cfg["data"]["raw_dir"])
    area = gpd.GeoDataFrame(geometry=[entry.geometry], crs="EPSG:4326")
    bounds = entry.geometry.bounds
    layers = {name: osm.read(osm_gpkg, name, bounds)
              for name in ("roads", "railways", "rivers", "orchards", "places", "protected")}
    admin = osm.read(osm_gpkg, "admin", bounds)
    layers["municipalities"] = admin[admin["admin_level"].astype(str) == "8"][["name", "geometry"]]
    sites, habitats = raw_dir / "natura2000.gpkg", raw_dir / "natura2000_habitats.json"
    if sites.exists() and habitats.exists():
        layers["natura2000"] = gpd.read_file(sites, bbox=tuple(bounds), engine="pyogrio")
        layers["natura2000_habitats"] = json.loads(habitats.read_text(encoding="utf-8"))
    return area, worldcover(cfg, raw_dir, bounds), dem(cfg, raw_dir, bounds), layers
