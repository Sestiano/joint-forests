"""Run the pipeline for one or more study areas: python -m joint_forests [--config config.toml] [--area SLUG]."""

import argparse
import copy
import logging
import time
import tomllib
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from rasterio.features import rasterize

from . import analysis, areas, basemap, corridors, download, export, grid

log = logging.getLogger("joint_forests")


def profile_config(cfg, key):
    """The configuration with one species profile's parameters in the places the analysis reads."""
    p = cfg["profiles"][key]
    out = copy.deepcopy(cfg)
    out["habitat"]["min_patch_ha"] = p["min_patch_ha"]
    out["connectivity"]["median_dispersal_m"] = p["median_dispersal_m"]
    out["resistance"] = {k: p[k] for k in ("landcover", "orchard_vineyard", "river", "roads", "railway")}
    return out


def profile_keys(cfg):
    return [k for k in cfg["profiles"] if isinstance(cfg["profiles"][k], dict)]


def infrastructure_lines(layers):
    """Roads and railways as one GeoDataFrame with columns kind and name."""
    parts = []
    roads = grid.lines(layers.get("roads"))
    if roads is not None and len(roads):
        parts.append(gpd.GeoDataFrame({"kind": roads["highway"], "name": roads.get("name")},
                                      geometry=roads.geometry))
    rail = grid.lines(layers.get("railways"))
    if rail is not None and len(rail):
        parts.append(gpd.GeoDataFrame({"kind": "railway", "name": rail.get("name")}, geometry=rail.geometry))
    if not parts:
        return gpd.GeoDataFrame({"kind": [], "name": []}, geometry=[])
    return gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), geometry="geometry")


def analyse(cfg, landcover, layers, inside, transform, dem=None, bands=True):
    """From land cover and OSM layers (grid CRS) to patches, links and prioritized corridors."""
    res = transform.a
    cell_ha = res * res / 1e4
    resistance, restored, forest, restore_class = grid.build_layers(landcover, layers, inside, transform, cfg)

    labels, areas = analysis.label_patches(forest, cell_ha, cfg["habitat"]["min_patch_ha"])
    n = len(areas)
    log.info("Forest %.0f ha; %d patches >= %s ha covering %.0f ha",
             forest.sum() * cell_ha, n, cfg["habitat"]["min_patch_ha"], areas.sum())
    if n > cfg["connectivity"]["max_patches"]:
        raise ValueError(f"{n} patches exceed max_patches; raise min_patch_ha")

    t = time.time()
    links = analysis.least_cost_links(resistance, labels, res)
    log.info("%d least-cost links in %.0f s", len(links), time.time() - t)

    theta = analysis.theta_from_median(cfg["connectivity"]["median_dispersal_m"])
    dist = analysis.all_pairs_distances(n, links, [l["cost"] for l in links])
    pc0 = analysis.pc_numerator(areas, dist, theta)

    restored_costs = np.where(labels > 0, analysis.EPS, restored)
    for l in links:
        l["line"] = corridors.cells_to_line(l["path"], transform).simplify(res / 2)
        l["d_new"] = analysis.path_cost(restored_costs, l["path"], res)

    def proxy(l):
        return areas[l["a"] - 1] * areas[l["b"] - 1] * (np.exp(-theta * l["d_new"]) - np.exp(-theta * l["cost"]))

    # Functional links stay in: strengthening one can be worth more than bridging a small patch,
    # and the gain per euro with min_gain_pct decides what is proposed.
    improvable = [l for l in links if l["d_new"] < l["cost"] * (1 - 1e-9)]
    top = sorted(improvable, key=proxy, reverse=True)[: cfg["connectivity"]["max_candidates"]]

    empty = gpd.GeoDataFrame({"name": []}, geometry=[])
    sheet_layers = {"infra": infrastructure_lines(layers),
                    "municipalities": grid.polygons(layers.get("municipalities")) if layers.get("municipalities") is not None else empty,
                    "protected": grid.polygons(layers.get("protected")) if layers.get("protected") is not None else empty,
                    "rivers": grid.lines(layers.get("rivers")),
                    "natura2000": layers.get("natura2000"), "habitats": layers.get("natura2000_habitats", {})}
    candidates = []
    for l in top:
        c = corridors.describe(l, landcover, restore_class, restored_costs, transform, sheet_layers, dem, cfg)
        if c["cost_eur"] > 0:
            c.update(a=l["a"], b=l["b"], u=l["a"] - 1, v=l["b"] - 1, link=l)
            candidates.append(c)

    t = time.time()
    min_gain = pc0 * cfg["connectivity"]["min_gain_pct"] / 100
    order = analysis.prioritize(dist, areas, theta, candidates, min_gain)
    log.info("Prioritized %d of %d candidates in %.0f s", len(order), len(candidates), time.time() - t)

    eca0 = np.sqrt(pc0)
    cum_cost, cum_gain = 0, 0.0
    for c in candidates:
        c.update(rank=None, gain_pct=0.0, eca_gain_ha=0.0, cum_cost_eur=None, cum_gain_pct=None)
    for rank, (k, gain) in enumerate(order, start=1):
        c = candidates[k]
        cum_cost += c["cost_eur"]
        cum_gain += gain
        c.update(rank=rank, gain_pct=round(100 * gain / pc0, 4),
                 eca_gain_ha=round(float(np.sqrt(pc0 + cum_gain) - np.sqrt(pc0 + cum_gain - gain)), 2),
                 cum_cost_eur=cum_cost, cum_gain_pct=round(100 * cum_gain / pc0, 4))
    for c in candidates:
        c["d_current"], c["d_new"] = round(c["d_current"]), round(c["d_new"])
        c["band"] = None
    if bands:
        t = time.time()
        for c in candidates:
            if c["rank"] is not None:
                c["band"] = corridors.band(c["link"], labels, resistance, transform, cfg["band"]["frac"],
                                           cfg["band"]["margin_m"], cfg["band"]["extra_cells"])
        log.info("Corridor bands in %.0f s", time.time() - t)
    for c in candidates:
        del c["link"]

    stats = {
        "study_area_km2": round(float(inside.sum() * res * res / 1e6), 1),
        "forest_ha": round(float(forest.sum() * cell_ha)),
        "reference_forest_ha": cfg["data"].get("reference_forest_ha"),
        "patches": n,
        "patch_area_ha": round(float(areas.sum())),
        "largest_patches_ha": [round(float(a)) for a in np.sort(areas)[::-1][:2]],
        "links": len(links),
        "functional_links": int(sum(np.exp(-theta * l["cost"]) >= 0.5 for l in links)),
        "eca_ha": round(float(eca0)),
        "eca_after_all_ha": round(float(np.sqrt(pc0 + cum_gain))),
        "candidates": len(candidates),
        "prioritized": len(order),
        "total_cost_eur": cum_cost,
    }
    log.info("Stats: %s", stats)
    return {"labels": labels, "areas": areas, "links": links, "candidates": candidates,
            "theta": theta, "stats": stats, "dist": dist}


def perturbed(cfg, rng, spread):
    """A copy of a profile configuration with every resistance except forest scaled by a random
    factor between 1 / (1 + spread) and 1 + spread, uniform on a log scale."""
    out = copy.deepcopy(cfg)
    r = out["resistance"]
    factor = lambda: float(np.exp(rng.uniform(-np.log1p(spread), np.log1p(spread))))
    r["landcover"] = {k: v if k == "10" else v * factor() for k, v in r["landcover"].items()}
    r["roads"] = {k: v * factor() for k, v in r["roads"].items()}
    for k in ("orchard_vineyard", "river", "railway"):
        r[k] *= factor()
    return out


def robustness(cfg, landcover, layers, inside, transform, runs, spread, seed=0):
    """How many of `runs` analyses with perturbed resistances propose each patch pair."""
    rng = np.random.default_rng(seed)
    counts = {}
    level = log.level
    log.setLevel(logging.WARNING)
    try:
        for _ in range(runs):
            result = analyse(perturbed(cfg, rng, spread), landcover, layers, inside, transform, bands=False)
            for c in result["candidates"]:
                if c["rank"] is not None:
                    counts[(c["a"], c["b"])] = counts.get((c["a"], c["b"]), 0) + 1
    finally:
        log.setLevel(level)
    return counts


def shared_corridors(results, min_overlap=0.25):
    """For each ranked corridor, the ranked corridors of other profiles whose band overlaps its own by
    at least min_overlap of the smaller band: shared_with lists the profiles, matches [profile, rank]."""
    bands = {k: [(c["rank"], c["band"]["polygon"]) for c in r["candidates"] if c.get("band")] for k, r in results.items()}
    for k, r in results.items():
        for c in r["candidates"]:
            c["shared_with"], c["matches"] = [], []
            if not c.get("band"):
                continue
            mine = c["band"]["polygon"]
            for other, polys in bands.items():
                if other == k:
                    continue
                hits = [rank for rank, p in polys if mine.intersection(p).area >= min_overlap * min(mine.area, p.area)]
                if hits:
                    c["shared_with"].append(other)
                    c["matches"] += [[other, rank] for rank in hits]


def municipality_stats(municipalities, forest, inside, transform, dem=None, cfg=None):
    """Municipality polygons with area and forest cover inside the study area and, with a DEM, mean
    elevation, altitudinal belt and the native species suggested for it."""
    gdf = grid.polygons(municipalities)[["name", "geometry"]].reset_index(drop=True)
    ids = rasterize([(g, i + 1) for i, g in enumerate(gdf.geometry)], out_shape=forest.shape, transform=transform,
                    fill=0, dtype=np.int32)
    cell_ha = transform.a ** 2 / 1e4
    area = np.bincount(ids[inside], minlength=len(gdf) + 1)[1:] * cell_ha
    wood = np.bincount(ids[inside & forest], minlength=len(gdf) + 1)[1:] * cell_ha
    gdf["area_km2"] = np.round(area / 100, 1)
    gdf["forest_ha"] = np.round(wood)
    gdf["forest_pct"] = np.round(100 * wood / np.maximum(area, 1e-9), 1)
    if dem is not None and cfg is not None:
        ok = inside & np.isfinite(dem)
        count = np.bincount(ids[ok], minlength=len(gdf) + 1)[1:]
        total = np.bincount(ids[ok], weights=dem[ok], minlength=len(gdf) + 1)[1:]
        mean = np.where(count > 0, total / np.maximum(count, 1), np.nan)
        gdf["elevation_m"] = [round(float(z)) if np.isfinite(z) else None for z in mean]
        suggestions = [corridors.planting(z, False, False, cfg) if z is not None else (None, {}) for z in gdf["elevation_m"]]
        gdf["belt"] = [b for b, _ in suggestions]
        gdf["species"] = [s for _, s in suggestions]
    return gdf[gdf["area_km2"] > 0]


def area_config(cfg, entry):
    """The configuration for one study area: catalogue fields in [area], optional per-area settings."""
    out = copy.deepcopy(cfg)
    extra = cfg["areas"].get(entry.slug, {})
    out["area"] = {"slug": entry.slug, "name": entry.name, "kind": entry.kind, "km2": float(entry.km2),
                   "crs": entry.crs, "resolution_m": cfg["areas"]["resolution_m"],
                   "title": extra.get("title", f"Corridoi ecologici – {entry.name}")}
    for key in ("reference_forest_ha", "reference_forest_label"):
        if key in extra:
            out["data"][key] = extra[key]
    out["planting"]["reference"] = extra.get("planting_reference", "cartografia forestale locale")
    return out


def run_area(cfg, entry, osm_gpkg):
    """Full analysis of one study area, written to out_dir/<slug>."""
    slug = cfg["area"]["slug"]
    out_dir = Path(cfg["data"]["out_dir"]) / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    log.info("Area %s (%s, %.0f km2)", cfg["area"]["name"], cfg["area"]["kind"], cfg["area"]["km2"])

    area, tiles, dem_tiles, layers = download.area_inputs(cfg, entry, osm_gpkg)
    crs = cfg["area"]["crs"]
    area_utm = area.to_crs(crs)
    transform, shape = grid.make_grid(area_utm, cfg["area"]["resolution_m"])
    log.info("Grid %d x %d cells at %s m", shape[0], shape[1], cfg["area"]["resolution_m"])
    inside = rasterize([(area_utm.geometry.iloc[0], 1)], out_shape=shape, transform=transform,
                       fill=0, dtype=np.uint8).astype(bool)
    landcover = grid.read_landcover(tiles, transform, shape, crs)
    dem = grid.read_dem(dem_tiles, transform, shape, crs)
    layers_utm = {k: v.to_crs(crs) if hasattr(v, "to_crs") else v for k, v in layers.items()}

    corners = basemap.render(landcover, dem, inside, transform, crs, out_dir / "basemap.jpg",
                             cfg["data"]["basemap_resolution_m"])
    t = time.time()
    n_tiles = basemap.render_tiles(tiles, dem_tiles, area, out_dir / "tiles", cfg["tiles"])
    log.info("%d background tiles in %.0f s", n_tiles, time.time() - t)

    keys = profile_keys(cfg)
    smallest = min(cfg["profiles"][k]["min_patch_ha"] for k in keys)
    _, _, forest, _ = grid.build_layers(landcover, layers_utm, inside, transform, profile_config(cfg, keys[0]))
    labels, areas_ha = analysis.label_patches(forest, transform.a ** 2 / 1e4, smallest)

    results, profiles = {}, {}
    rob = cfg["robustness"]
    for key in keys:
        p = cfg["profiles"][key]
        log.info("Profile %s", p["name"])
        pcfg = profile_config(cfg, key)
        result = analyse(pcfg, landcover, layers_utm, inside, transform, dem)
        if rob["runs"] and result["stats"]["prioritized"]:
            t = time.time()
            counts = robustness(pcfg, landcover, layers_utm, inside, transform, rob["runs"], rob["spread"])
            for c in result["candidates"]:
                c["robustness"] = counts.get((c["a"], c["b"]), 0) / rob["runs"] if c["rank"] is not None else None
            log.info("Robustness over %d runs in %.0f s", rob["runs"], time.time() - t)
        results[key] = result
        profiles[key] = {"name": p["name"], "description": p["description"], "min_patch_ha": p["min_patch_ha"],
                         "median_dispersal_m": p["median_dispersal_m"], "stats": result["stats"]}
    shared_corridors(results)

    gpkg = {}
    for key, result in results.items():
        gpkg.update({f"{name}_{key}": gdf for name, gdf in export.write_profile(out_dir / key, result, crs).items()})
        export.write_network(out_dir / key, result, labels, cfg["site"]["simulator_max_patches"])
    municipalities = municipality_stats(layers_utm["municipalities"], forest, inside, transform, dem, cfg) \
        if len(layers_utm.get("municipalities", [])) else None
    gpkg.update(export.write_shared(out_dir, area_utm, labels, areas_ha, transform, crs, layers_utm, corners,
                                    profiles, cfg, municipalities, robustness_runs=rob["runs"]))
    export.write_gpkg(out_dir / f"joint_forests_{slug}.gpkg", gpkg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--area", help="slug, comma-separated slugs, regioni, parchi or tutte (default: the case study)")
    parser.add_argument("--list", action="store_true", help="prepare the national data and print the selected slugs as JSON")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)

    osm_gpkg = download.national_osm(cfg)
    cat_path = Path(cfg["data"]["raw_dir"]) / "areas.geojson"
    if not cat_path.exists():
        areas.save(areas.catalog(osm_gpkg, cfg["areas"]["min_park_km2"]), cat_path)
    selected = areas.select(areas.load(cat_path), args.area or cfg["areas"]["case_study"])
    if args.list:
        print(areas.slugs_json(selected))
        return
    for entry in selected.itertuples():
        run_area(area_config(cfg, entry), entry, osm_gpkg)
    log.info("Done")


if __name__ == "__main__":
    main()
