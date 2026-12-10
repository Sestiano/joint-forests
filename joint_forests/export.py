"""Write the site data: GeoJSON layers in WGS84, one folder per species profile, and a JSON summary."""

import json
from datetime import datetime, timezone

import geopandas as gpd
import numpy as np
from pyproj import Transformer
from rasterio.features import shapes
from shapely.geometry import Point, shape

ATTRIBUTION = [
    "© ESA WorldCover project / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium (CC BY 4.0)",
    "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
    "© OpenStreetMap contributors (ODbL)",
]
ROAD_KINDS = ["motorway", "trunk", "primary", "secondary"]


def write_geojson(gdf, path):
    gdf = gdf.to_crs("EPSG:4326")
    gdf = gdf.set_geometry(gdf.geometry.set_precision(1e-5))
    path.write_text(gdf.to_json(drop_id=True), encoding="utf-8")


def patch_polygons(labels, areas, transform, crs):
    parts = [(shape(geom), int(value))
             for geom, value in shapes(labels, mask=labels > 0, transform=transform, connectivity=8)]
    gdf = gpd.GeoDataFrame({"id": [v for _, v in parts]}, geometry=[g for g, _ in parts], crs=crs)
    gdf = gdf.dissolve(by="id", as_index=False)
    gdf["area_ha"] = np.round(areas[gdf["id"] - 1], 1)
    gdf["geometry"] = gdf.geometry.simplify(transform.a)
    return gdf


def write_profile(out_dir, result, crs):
    """links.json, corridors.json and bands.json for one profile; returns the layers in the grid CRS."""
    out_dir.mkdir(parents=True, exist_ok=True)
    theta = result["theta"]
    links = gpd.GeoDataFrame(
        {"a": [l["a"] for l in result["links"]], "b": [l["b"] for l in result["links"]],
         "length_m": [round(l["length_m"]) for l in result["links"]],
         "d_effective": [round(l["cost"]) for l in result["links"]],
         "p": [round(float(np.exp(-theta * l["cost"])), 4) for l in result["links"]]},
        geometry=[l["line"] for l in result["links"]], crs=crs)
    write_geojson(links, out_dir / "links.json")

    to_lonlat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    cand = sorted(result["candidates"], key=lambda c: (c["rank"] is None, c["rank"] or 0))
    props, bands, points = [], [], []
    for c in cand:
        q = {k: v for k, v in c.items() if k not in ("geometry", "u", "v", "band")}
        b = c.get("band")
        if b:
            n = b["narrowest"]
            lon, lat = to_lonlat.transform(n["x"], n["y"])
            q.update(band_ha=b["area_ha"], narrowest={"width_m": n["width_m"], "pos_m": n["pos_m"],
                                                      "lon": round(lon, 6), "lat": round(lat, 6)})
            bands.append(({"rank": c["rank"], "area_ha": b["area_ha"]}, b["polygon"]))
            points.append(({"rank": c["rank"], "width_m": n["width_m"]}, Point(n["x"], n["y"])))
        props.append(q)
    corridors = gpd.GeoDataFrame(props, geometry=[c["geometry"] for c in cand], crs=crs)
    write_geojson(corridors, out_dir / "corridors.json")
    frame = lambda rows: gpd.GeoDataFrame([r for r, _ in rows], geometry=[g for _, g in rows], crs=crs) \
        if rows else gpd.GeoDataFrame({"rank": []}, geometry=[], crs=crs)
    band_gdf, point_gdf = frame(bands), frame(points)
    write_geojson(band_gdf, out_dir / "bands.json")
    return {"collegamenti": links, "corridoi": corridors, "fasce": band_gdf, "strozzature": point_gdf}


def write_network(out_dir, result, shared_labels, max_patches):
    """network.json for the corridor simulator in the browser: patch areas, effective distances between
    all patches (-1 if unreachable) and, for each patch id of patches.json, the patch index of this
    profile (-1 if below its minimum area). Skipped for networks larger than max_patches."""
    n = len(result["areas"])
    path = out_dir / "network.json"
    if n > max_patches:
        path.unlink(missing_ok=True)
        return False
    ids = np.full(int(shared_labels.max()) + 1, -1, dtype=int)
    ids[shared_labels.ravel()] = result["labels"].ravel() - 1
    ids[0] = -1
    dist = np.where(np.isfinite(result["dist"]), np.round(result["dist"]), -1).astype(int)
    data = {"theta": result["theta"], "areas": [round(float(a), 1) for a in result["areas"]],
            "dist": dist.tolist(), "ids": ids.tolist()}
    path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    return True


def write_gpkg(path, layers):
    """One GeoPackage for GIS users, in the grid CRS; lists and dicts become JSON text."""
    path.unlink(missing_ok=True)
    for name, gdf in layers.items():
        if gdf is None or not len(gdf):
            continue
        gdf = gdf.copy()
        for col in gdf.columns.drop("geometry"):
            if gdf[col].map(lambda v: isinstance(v, (list, dict))).any():
                gdf[col] = gdf[col].map(lambda v: json.dumps(v, ensure_ascii=False) if v is not None else None)
        gdf.to_file(path, layer=name, driver="GPKG")


def overlays(layers, tolerance_m):
    """Simplified OSM layers drawn over the background: water, roads, railways, protected areas, places."""
    def keep(gdf, columns, types):
        if gdf is None or gdf.empty:
            return None
        gdf = gdf[gdf.geom_type.isin(types)]
        gdf = gdf[[c for c in columns if c in gdf.columns] + ["geometry"]].copy()
        if types[0] != "Point":
            gdf["geometry"] = gdf.geometry.simplify(tolerance_m)
        return gdf

    lines, polys = ["LineString", "MultiLineString"], ["Polygon", "MultiPolygon"]
    roads = layers.get("roads")
    if roads is not None and "highway" in roads:
        roads = roads[roads["highway"].isin(ROAD_KINDS)]
    places = keep(layers.get("places"), ["name", "place", "population"], ["Point"])
    if places is not None:
        places = places[places["name"].notna()]
    return {"rivers": keep(layers.get("rivers"), ["name"], lines),
            "roads": keep(roads, ["name", "highway"], lines),
            "railways": keep(layers.get("railways"), ["name"], lines),
            "natura2000": keep(layers.get("natura2000"), ["code", "name", "type"], polys),
            "protected": keep(layers.get("protected"), ["name"], polys),
            "places": places}


def write_shared(out_dir, area_utm, labels, areas, transform, crs, layers, corners, profiles, cfg,
                 municipalities=None, robustness_runs=0):
    boundary = area_utm[["geometry"]].simplify(transform.a).to_frame("geometry")
    patches = patch_polygons(labels, areas, transform, crs)
    write_geojson(boundary, out_dir / "boundary.json")
    write_geojson(patches, out_dir / "patches.json")
    attribution = list(ATTRIBUTION)
    for name, gdf in overlays(layers, transform.a).items():
        if gdf is not None:
            write_geojson(gdf, out_dir / f"{name}.json")
    if layers.get("natura2000") is not None:
        attribution.append("Natura 2000: © European Union, DG Environment, via EEA (CC BY 4.0)")
    if municipalities is not None:
        m = municipalities.copy()
        m["geometry"] = m.geometry.simplify(transform.a)
        write_geojson(m, out_dir / "municipalities.json")
    tiles = cfg["tiles"]
    summary = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "attribution": attribution,
        "basemap": {"url": "basemap.jpg", "coordinates": corners},
        "tiles": {"url": "tiles/{z}/{x}/{y}.jpg", "minzoom": tiles["min_zoom"], "maxzoom": tiles["max_zoom"]},
        "download": f"joint_forests_{cfg['area']['slug']}.gpkg" if "area" in cfg else None,
        "robustness_runs": robustness_runs,
        "default_profile": cfg["profiles"]["default"],
        "profiles": profiles,
        "config": cfg,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"confine": boundary, "macchie": patches, "comuni": municipalities}
