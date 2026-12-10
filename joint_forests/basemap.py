"""Background image: land cover colours shaded with relief, in Web Mercator for the web map."""

import math
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.transform import from_bounds
from rasterio.warp import calculate_default_transform, reproject
from shapely.geometry import box

from .grid import hillshade

PAPER = (242, 239, 233)
COLORS = {10: (88, 133, 86), 20: (168, 176, 112), 30: (214, 214, 160), 40: (234, 217, 166), 50: (196, 140, 124),
          60: (212, 203, 188), 70: (244, 247, 250), 80: (132, 172, 206), 90: (150, 194, 182), 95: (88, 133, 86),
          100: (196, 204, 182)}


HALF = math.pi * 6378137.0  # half the width of the Web Mercator world, m
TILE = 256


def colorize(landcover, dem, cellsize, inside):
    """RGB uint8 image: land cover colours, darkened by relief, faded outside the study area."""
    palette = np.array([COLORS.get(i, PAPER) for i in range(256)], dtype=np.float32)
    rgb = palette[landcover]
    if dem is not None and np.isfinite(dem).any():
        shade = hillshade(dem, cellsize)
        rgb *= (0.45 + 0.65 * shade)[..., None]
    rgb[~inside] = 0.35 * rgb[~inside] + 0.65 * np.array(PAPER)  # outside the area: faded context
    return np.clip(rgb, 0, 255).astype(np.uint8)


def render(landcover, dem, inside, transform, crs, path, resolution_m):
    """Write a JPEG of the study area and return its corners as [[lon, lat], ...] (NW, NE, SE, SW)."""
    rgb = colorize(landcover, dem, transform.a, inside)

    rows, cols = landcover.shape
    west, north = transform.c, transform.f
    east, south = west + cols * transform.a, north + rows * transform.e
    dst_transform, width, height = calculate_default_transform(
        crs, "EPSG:3857", cols, rows, west, south, east, north, resolution=resolution_m)
    out = np.zeros((3, height, width), dtype=np.uint8)
    for band in range(3):
        reproject(rgb[..., band], out[band], src_transform=transform, src_crs=crs,
                  dst_transform=dst_transform, dst_crs="EPSG:3857", resampling=Resampling.bilinear,
                  dst_nodata=PAPER[band])
    with rasterio.Env(GDAL_PAM_ENABLED="NO"), \
            rasterio.open(path, "w", driver="JPEG", width=width, height=height, count=3, dtype="uint8",
                          QUALITY=82) as dst:  # no .aux.xml sidecar
        dst.write(out)

    to_lonlat = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)
    x0, y0 = dst_transform.c, dst_transform.f
    x1, y1 = x0 + width * dst_transform.a, y0 + height * dst_transform.e
    return [list(map(lambda v: round(v, 6), to_lonlat.transform(x, y))) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def tile_bounds(z, x, y):
    """Web Mercator bounds (west, south, east, north) of an XYZ tile."""
    span = 2 * HALF / 2 ** z
    west, north = -HALF + x * span, HALF - y * span
    return west, north - span, west + span, north


def _warp(paths, bounds, size, resampling, dtype, nodata):
    """Mosaic of single-band rasters warped to a Web Mercator grid of size x size pixels."""
    out = np.full((size, size), nodata, dtype=dtype)
    dst = from_bounds(*bounds, size, size)
    for p in paths:
        part = np.full_like(out, nodata)
        with rasterio.open(p) as src:
            reproject(rasterio.band(src, 1), part, dst_transform=dst, dst_crs="EPSG:3857", resampling=resampling,
                      src_nodata=src.nodata, dst_nodata=nodata)
        fill = np.isfinite(part) if np.isnan(nodata) else part != nodata
        out[fill] = part[fill]
    return out


def render_tiles(landcover_paths, dem_paths, area, out_dir, cfg):
    """XYZ JPEG tiles of the background map. The deepest zoom is drawn from the 10 m land cover and
    the DEM; each coarser zoom is built from the four tiles below it. Returns the number of tiles."""
    zmin, zmax = cfg["min_zoom"], cfg["max_zoom"]
    area_m = area.to_crs("EPSG:3857")
    shape_m = area_m.geometry.iloc[0]
    reach = shape_m.buffer(cfg["context_m"])
    west, south, east, north = reach.bounds
    span = 2 * HALF / 2 ** zmax
    xs = range(int((west + HALF) // span), int((east + HALF) // span) + 1)
    ys = range(int((HALF - north) // span), int((HALF - south) // span) + 1)
    lat = math.degrees(math.atan(math.sinh((north + south) / 2 / 6378137.0)))
    cellsize = span / TILE * math.cos(math.radians(lat))  # ground metres per pixel at the area's latitude
    out_dir = Path(out_dir)
    count, done = 0, set()
    for x in xs:
        for y in ys:
            w, s, e, n = tile_bounds(zmax, x, y)
            if not reach.intersects(box(w, s, e, n)):
                continue
            pad = (e - w) / TILE
            lc = _warp(landcover_paths, (w, s, e, n), TILE, Resampling.nearest, np.uint8, 0)
            dem = _warp(dem_paths, (w - pad, s - pad, e + pad, n + pad), TILE + 2, Resampling.bilinear,
                        np.float32, np.nan)[1:-1, 1:-1] if dem_paths else None
            if dem is not None and not np.isfinite(dem).any():
                dem = None
            inside = ~geometry_mask([shape_m], out_shape=(TILE, TILE), transform=from_bounds(w, s, e, n, TILE, TILE))
            rgb = colorize(lc, dem, cellsize, inside)
            path = out_dir / str(zmax) / str(x) / f"{y}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(rgb).save(path, quality=cfg["quality"])
            done.add((x, y))
            count += 1
    paper = Image.new("RGB", (TILE, TILE), PAPER)
    for z in range(zmax - 1, zmin - 1, -1):
        parents = {(x // 2, y // 2) for x, y in done}
        for px, py in parents:
            canvas = Image.new("RGB", (2 * TILE, 2 * TILE), PAPER)
            for dx in (0, 1):
                for dy in (0, 1):
                    child = out_dir / str(z + 1) / str(2 * px + dx) / f"{2 * py + dy}.jpg"
                    canvas.paste(Image.open(child) if child.exists() else paper, (dx * TILE, dy * TILE))
            path = out_dir / str(z) / str(px) / f"{py}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            canvas.resize((TILE, TILE), Image.Resampling.BOX).save(path, quality=cfg["quality"])
            count += 1
        done = parents
    return count
