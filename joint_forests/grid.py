"""Raster layers on a common metric grid: land cover, OSM barriers, resistance."""

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import reproject

# Burn order matters: later layers overwrite earlier ones.
ROAD_WIDTH_M = {"motorway": 30, "trunk": 20, "primary": 15, "secondary": 10}
RAILWAY_WIDTH_M = 15
RIVER_WIDTH_M = 15
ORCHARD_CLASS = 200  # code for OSM orchards and vineyards in the restoration class grid


def make_grid(area_utm, res):
    """Affine transform and shape of a grid snapped to res covering the area."""
    west, south, east, north = area_utm.total_bounds
    west, south = np.floor([west / res, south / res]) * res
    east, north = np.ceil([east / res, north / res]) * res
    shape = (int(round((north - south) / res)), int(round((east - west) / res)))
    return from_origin(west, north, res, res), shape


def read_landcover(paths, transform, shape, crs):
    """WorldCover classes resampled to the grid by majority (mode)."""
    out = np.zeros(shape, dtype=np.uint8)
    for path in paths:
        with rasterio.open(path) as src:
            tile = np.zeros(shape, dtype=np.uint8)
            reproject(rasterio.band(src, 1), tile, dst_transform=transform, dst_crs=crs,
                      resampling=Resampling.mode, dst_nodata=0)
        out = np.where(out == 0, tile, out)
    return out


def burn(gdf, value, transform, shape, width_m=None):
    """Boolean mask of cells touched by the geometries (lines buffered to width_m)."""
    if gdf is None or gdf.empty:
        return np.zeros(shape, dtype=bool)
    geoms = gdf.geometry.buffer(width_m / 2) if width_m else gdf.geometry
    return rasterize(((g, value) for g in geoms if not g.is_empty), out_shape=shape,
                     transform=transform, fill=0, dtype=np.uint8, all_touched=True).astype(bool)


def lines(gdf):
    return gdf[gdf.geom_type.isin(["LineString", "MultiLineString"])] if gdf is not None else None


def polygons(gdf):
    return gdf[gdf.geom_type.isin(["Polygon", "MultiPolygon"])] if gdf is not None else None


def build_layers(landcover, osm, inside, transform, cfg):
    """Resistance, restored resistance, forest mask and restoration class.

    osm: dict of GeoDataFrames in the grid CRS (roads, railways, rivers, orchards).
    inside: boolean mask of the study area; cells outside are impassable.
    """
    shape = landcover.shape
    rc = cfg["resistance"]
    table = np.full(256, np.inf)
    for cls, value in rc["landcover"].items():
        table[int(cls)] = value
    resistance = table[landcover]

    forest = np.isin(landcover, cfg["habitat"]["forest_classes"])
    orchards = burn(polygons(osm.get("orchards")), 1, transform, shape)
    forest &= ~orchards
    resistance[orchards] = rc["orchard_vineyard"]

    infrastructure = np.zeros(shape, dtype=bool)
    splits = np.zeros(shape, dtype=bool)
    split_by = cfg["habitat"]["split_by"]
    rivers = burn(lines(osm.get("rivers")), 1, transform, shape, RIVER_WIDTH_M)
    resistance[rivers] = np.maximum(resistance[rivers], rc["river"])
    roads = lines(osm.get("roads"))
    for kind, value in rc["roads"].items():
        sel = roads[roads["highway"] == kind] if roads is not None and "highway" in roads else None
        mask = burn(sel, 1, transform, shape, ROAD_WIDTH_M[kind])
        resistance[mask] = np.maximum(resistance[mask], value)
        infrastructure |= mask
        if kind in split_by:
            splits |= mask
    rail = burn(lines(osm.get("railways")), 1, transform, shape, RAILWAY_WIDTH_M)
    resistance[rail] = np.maximum(resistance[rail], rc["railway"])
    infrastructure |= rail
    if "railway" in split_by:
        splits |= rail

    forest &= ~splits & inside
    resistance[~inside] = np.inf

    # Restoration scenario: plant native trees on restorable land (as hedgerows and tree strips
    # in orchards and vineyards) and build crossings on roads and railways.
    # restore_class holds the class used for the cost (0 = not restorable).
    free = ~infrastructure & ~rivers & inside
    restore_class = np.where(free & ~orchards, landcover, 0).astype(np.uint8)
    restore_class[~np.isin(restore_class, [int(c) for c in cfg["restoration"]["cost_per_ha"]])] = 0
    if str(ORCHARD_CLASS) in cfg["restoration"]["cost_per_ha"]:
        restore_class[free & orchards] = ORCHARD_CLASS
    restored = resistance.copy()
    restored[restore_class > 0] = rc["landcover"][str(cfg["habitat"]["forest_classes"][0])]
    restored[infrastructure & inside] = cfg["restoration"]["crossing_resistance"]
    return resistance, restored, forest, restore_class


def read_dem(paths, transform, shape, crs):
    """Elevation in metres on the grid (bilinear), NaN where no tile covers it; None without tiles."""
    if not paths:
        return None
    out = np.full(shape, np.nan, dtype=np.float32)
    for path in paths:
        with rasterio.open(path) as src:
            tile = np.full(shape, np.nan, dtype=np.float32)
            reproject(rasterio.band(src, 1), tile, dst_transform=transform, dst_crs=crs,
                      resampling=Resampling.bilinear, dst_nodata=np.nan)
        out = np.where(np.isnan(out), tile, out)
    return out


def hillshade(dem, cellsize, azimuth=315.0, altitude=45.0, exaggeration=1.5):
    """Shaded relief in [0, 1] with light from the north-west."""
    dz_drow, dz_dcol = np.gradient(np.nan_to_num(dem, nan=np.nanmean(dem)) * exaggeration, cellsize)
    slope = np.pi / 2 - np.arctan(np.hypot(dz_drow, dz_dcol))
    aspect = np.arctan2(-dz_dcol, dz_drow)
    az, alt = np.radians(azimuth), np.radians(altitude)
    shaded = np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)
    return np.clip(shaded, 0, 1)
