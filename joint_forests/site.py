"""Prepare the built site for the web: python -m joint_forests.site [--config config.toml] SITE_DIR.

The packages keep everything; the web site must stay well under GitHub Pages' 1 GB, so for every area
it drops background tiles deeper than [site] max_zoom (the map stretches the deepest ones kept) and
the GeoPackage, which is linked from the area's release instead.
"""

import argparse
import json
import shutil
import tomllib
from pathlib import Path


def prepare(site_dir, cfg):
    """Trim each area folder in site_dir/data; return the total size in bytes."""
    max_zoom = cfg["site"]["max_zoom"]
    releases = cfg["product"].get("releases_url")
    for summary_path in sorted(Path(site_dir, "data").glob("*/summary.json")):
        area = summary_path.parent
        for z in (area / "tiles").glob("*"):
            if z.is_dir() and z.name.isdigit() and int(z.name) > max_zoom:
                shutil.rmtree(z)
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if summary.get("tiles"):
            summary["tiles"]["maxzoom"] = min(summary["tiles"]["maxzoom"], max_zoom)
        gpkg = area / f"joint_forests_{area.name}.gpkg"
        if gpkg.exists() and releases:
            gpkg.unlink()
            summary["download"] = f"{releases}/database/{gpkg.name}"
        summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return sum(f.stat().st_size for f in Path(site_dir).rglob("*") if f.is_file())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("site_dir", type=Path)
    args = parser.parse_args()
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    size = prepare(args.site_dir, cfg)
    print(f"Site ready: {size / 1e6:.0f} MB")
    if size > 900e6:
        raise SystemExit("The site is close to GitHub Pages' 1 GB limit: lower [site] max_zoom")


if __name__ == "__main__":
    main()
