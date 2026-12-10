"""Build the downloadable package of one study area, or of several:
python -m joint_forests.package [--config config.toml] [--area SLUG[,SLUG...]] [--out dist].

The zip holds the site with the data of the chosen areas, launchers that serve it locally (Windows,
macOS, Linux), a short guide, the licence and the third-party notices. It works offline.
"""

import argparse
import json
import tomllib
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHERS = Path(__file__).resolve().parent / "launchers"
EXECUTABLE = {"avvia.sh", "Avvia su Mac.command"}
SKIP_SUFFIXES = {".aux.xml"}  # GDAL side files, never part of the site


def build(cfg, out_dir, slugs, site_dir=None, name=None):
    """Write the zip of the given areas and return its path. site/data/areas.json must exist."""
    site_dir = Path(site_dir or ROOT / "site")
    data = site_dir / "data"
    index = json.loads((data / "areas.json").read_text(encoding="utf-8"))
    chosen = [f for f in index["features"] if f["properties"]["slug"] in slugs and f["properties"]["computed"]]
    if not chosen:
        raise ValueError(f"No computed area among {slugs}")
    generated = max(f["properties"]["generated"] for f in chosen)[:10]
    name = name or (slugs[0] if len(slugs) == 1 else "aree")
    top = f"joint-forests-{name}"
    title = chosen[0]["properties"]["title"] if len(chosen) == 1 else "Corridoi ecologici: " + ", ".join(
        f["properties"]["name"] for f in chosen)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{top}-{generated.replace('-', '')}.zip"
    guide = (LAUNCHERS / "LEGGIMI.txt").read_text(encoding="utf-8").format(
        title=title, generated=generated, year=cfg["product"]["year"], owner=cfg["product"]["owner"])
    sub = {**index, "features": [{**f, "properties": {**f["properties"], "public": True}} for f in chosen]}

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        def add(src, arcname, mode=0o644):
            info = zipfile.ZipInfo.from_file(src, f"{top}/{arcname}")
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(src, "rb") as f:
                z.writestr(info, f.read())

        def text(arcname, content):
            info = zipfile.ZipInfo(f"{top}/{arcname}", date.today().timetuple()[:6])
            info.external_attr = 0o100644 << 16
            z.writestr(info, content, zipfile.ZIP_DEFLATED)

        for f in sorted(site_dir.rglob("*")):
            rel = f.relative_to(site_dir)
            if not f.is_file() or any(f.name.endswith(s) for s in SKIP_SUFFIXES):
                continue
            if rel.parts[0] == "data" and (len(rel.parts) < 3 or rel.parts[1] not in slugs):
                continue  # only the chosen areas' folders; areas.json is rewritten below
            add(f, f"sito/{rel.as_posix()}")
        text("sito/data/areas.json", json.dumps(sub, ensure_ascii=False, separators=(",", ":")))
        for f in sorted(LAUNCHERS.iterdir()):
            if f.name != "LEGGIMI.txt":
                add(f, f.name, 0o755 if f.name in EXECUTABLE else 0o644)
        text("LEGGIMI.txt", guide)
        add(ROOT / "LICENSE", "LICENSE")
        add(ROOT / "NOTICE.md", "LICENZE.md")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--area", help="slug or comma-separated slugs (default: the case study)")
    parser.add_argument("--out", default="dist", type=Path)
    args = parser.parse_args()
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    slugs = (args.area or cfg["areas"]["case_study"]).split(",")
    print(build(cfg, args.out, slugs))


if __name__ == "__main__":
    main()
