"""National index of the study areas and the national database:
python -m joint_forests.national [--config config.toml] [--database joint_forests_italia.gpkg [--sources DIR]].

areas.json lists every area of the catalogue with its outline and, for the areas already computed,
the figures of each species profile. The database merges the GeoPackages of the computed areas,
with a column `area`, in ETRS89-LAEA (EPSG:3035).
"""

import argparse
import json
import logging
import tomllib
from pathlib import Path

import geopandas as gpd
import pyogrio

from . import areas

log = logging.getLogger("joint_forests.national")
STATS = ["forest_ha", "patches", "links", "functional_links", "eca_ha", "eca_after_all_ha", "prioritized",
         "total_cost_eur"]


def index(cfg, data_dir, cat):
    """Write data_dir/areas.json and return it as a dict."""
    public, case = cfg["areas"]["public"], cfg["areas"]["case_study"]
    features = []
    for row in cat.itertuples():
        path = data_dir / row.slug / "summary.json"
        props = {"slug": row.slug, "name": row.name, "kind": row.kind, "km2": row.km2,
                 "public": public == "all" or row.slug in public, "case_study": row.slug == case, "computed": path.exists()}
        if path.exists():
            s = json.loads(path.read_text(encoding="utf-8"))
            props.update(title=s["config"]["area"]["title"], generated=s["generated"],
                         profiles={k: {"name": p["name"], **{x: p["stats"].get(x) for x in STATS}}
                                   for k, p in s["profiles"].items()})
        geom = gpd.GeoSeries([row.geometry], crs="EPSG:4326").simplify(0.003).iloc[0]
        features.append({"type": "Feature", "properties": props, "geometry": geom.__geo_interface__})
    out = {"type": "FeatureCollection", "case_study": case, "default_profile": cfg["profiles"]["default"],
           "product": cfg["product"], "features": features}
    (data_dir / "areas.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return out


def merge_database(sources, path):
    """Append the layers of the area GeoPackages (joint_forests_<slug>.gpkg) to one national GeoPackage."""
    path = Path(path)
    path.unlink(missing_ok=True)
    done = set()
    for src in sorted(sources):
        slug = Path(src).stem.removeprefix("joint_forests_")
        for layer, _ in pyogrio.list_layers(src):
            gdf = gpd.read_file(src, layer=layer).to_crs("EPSG:3035")
            gdf.insert(0, "area", slug)
            gdf.to_file(path, layer=layer, driver="GPKG", mode="a" if layer in done else "w")
            done.add(layer)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--database", type=Path, help="national GeoPackage to write")
    parser.add_argument("--sources", type=Path, help="folder with the area GeoPackages (default: out_dir/<slug>/)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    data_dir = Path(cfg["data"]["out_dir"])
    cat = areas.load(Path(cfg["data"]["raw_dir"]) / "areas.geojson")
    out = index(cfg, data_dir, cat)
    computed = [f["properties"]["slug"] for f in out["features"] if f["properties"]["computed"]]
    log.info("areas.json: %d areas, %d computed", len(out["features"]), len(computed))
    if args.database:
        sources = list(args.sources.glob("joint_forests_*.gpkg")) if args.sources else \
            [data_dir / s / f"joint_forests_{s}.gpkg" for s in computed if (data_dir / s / f"joint_forests_{s}.gpkg").exists()]
        merge_database(sources, args.database)
        log.info("Database written to %s", args.database)


if __name__ == "__main__":
    main()
