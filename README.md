# Joint Forests

Ecological corridors between forest patches, ranked by connectivity gained per euro for four species profiles, with an interactive map and a sheet for every corridor. It covers Italy area by area: the 19 regions plus the autonomous provinces of Trento and Bolzano, and the national parks. Trentino is the case study.

*In italiano:* Joint Forests individua dove i boschi italiani sono interrotti e quali corridoi ecologici conviene realizzare per primi, regione per regione e parco per parco, con mappa interattiva, schede dei corridoi e dati scaricabili per QGIS. Software libero, dati aperti.

## Licence

- Code: GNU Affero General Public License v3.0 (`LICENSE`). If you run a modified version as a web service, you must offer its source to its users.
- Results (maps, sheets, tables, GeoPackages): CC BY 4.0, credit "Joint Forests, Sebastiano Franchini". Data derived from OpenStreetMap stay under the ODbL 1.0.
- Third-party software and data, with their required notices: `NOTICE.md`.

For a different licence (for example to embed the code in a closed product), support, calibration with local experts or analyses for a specific area, contact the author.

The pipeline finds forest patches in ESA WorldCover land cover, links neighbouring patches with least-cost paths over a resistance surface (land cover plus OSM roads, railways and rivers), measures network connectivity with the Probability of Connectivity index, and orders candidate corridors by the gain in connectivity per euro of restoration. The site in `site/` shows the result on a map with a budget slider.

## How it works

1. **Habitat.** ESA WorldCover 2021 (10 m) is resampled by majority to a 30 m grid in EPSG:32632. Tree cover cells form forest patches (8-connected, at least `min_patch_ha`). OSM orchards and vineyards are removed from the forest mask. Only motorways, trunk roads and railways split patches; tunnels and bridges are ignored.
2. **Resistance.** Each land cover class has a resistance (forest = 1). OSM rivers, main roads and railways are burned on top.
3. **Links.** One multi-source Dijkstra run (`skimage.graph.MCP_Geometric`) grows cost fronts from all patches at once. Patches whose fronts meet are linked by their least-cost path, as in Linkage Mapper. Effective distance is cost-weighted metres.
4. **Connectivity.** Dispersal probability is `exp(-θ d)`, with `p = 0.5` at `median_dispersal_m`. Connectivity is the Probability of Connectivity numerator (Saura & Pascual-Hortal 2007); its square root is the Equivalent Connected Area (ECA).
Steps 2 to 5 run once per species profile (`[profiles]` in `config.toml`: small forest mammals, roe deer, red deer, brown bear), each with its own resistances, dispersal distance and minimum patch area.

5. **Corridors.** Every link that restoration would shorten is a candidate, including links that already work: strengthening one can be worth more than bridging a small patch. Restoring a link means planting native trees on its restorable cells (shrub, grass, crop, bare soil; hedgerows and tree strips in orchards and vineyards, at a higher cost) and building wildlife crossings on roads and railways. The gain of a corridor is the exact change in PC after updating all-pairs shortest paths for the improved edge. Corridors are ordered greedily by marginal gain per euro, with lazy re-evaluation.

6. **Corridor sheets.** Municipalities, elevation from the Copernicus GLO-30 DEM, land cover along the path, named road and railway crossings, protected areas within 1 km, indicative costs, and native species suggested by altitudinal belt (plus riparian species across water and hedgerow shrubs in farmland).
7. **Corridor bands and pinch points.** For each ranked corridor, the band of cells outside patches where the cost from one patch plus the cost to the other is within the larger of `band.frac` (10%) of the least cost and `band.extra_cells` cells of the path's typical resistance, as in Linkage Mapper's least-cost corridors. The band's width along the path is its local thickness (diameter of the largest inscribed disk); the narrowest point is reported and mapped. This is a least-cost approximation, not a circuit-theory pinch point analysis.
8. **Robustness.** Each profile is re-run `robustness.runs` times with every resistance except forest scaled by a random log-uniform factor within ×/÷ (1 + `spread`); a corridor's robustness is the share of runs that still propose the same patch pair.
9. **Several species.** Ranked corridors of different profiles whose bands overlap by at least a quarter of the smaller band are treated as one stretch; the site lists those serving more species first.
10. **Reports (optional, local).** A local open model (Gemma 4 E4B, Q4_0 GGUF, run with llama.cpp; set in `[texts]`) writes a short report for the top corridors of each profile from the sheet data only. Reports naming species outside the sheet's lists are discarded; reports are cached by their input. No API key and no data leave the machine.
12. **Natura 2000 and plants.** EEA Natura 2000 sites (end 2023, CC BY 4.0) within 1 km of each corridor, with the main habitat types of their standard data forms; municipalities get mean elevation, altitudinal belt and suggested native trees and shrubs. The Natura 2000 download is optional.
13. **Simulator and report.** `network.json` (patch areas and all effective distances, for profiles up to `[site] simulator_max_patches` patches) lets the site evaluate a corridor drawn by the user with the same PC update; `rapporto.html#<slug>` is a printable report of an area. `note-legali.html` holds licences, sources, limits of liability and privacy.
11. **Map.** The background is rendered by the pipeline as XYZ JPEG tiles (zoom 7 to 13, drawn from the 10 m WorldCover and the DEM at zoom 13) plus one overview image, and overlaid with OSM rivers, roads, railways, protected areas, municipalities and place names, so the site needs no external tiles. Municipalities carry their area and forest cover for the search.

Resistances, dispersal distances, costs and planting lists in `config.toml` are indicative starting values to calibrate with experts, not measurements.

## Run

```bash
pip install -r requirements.txt
python -m pytest -q
python -m joint_forests --config config.toml --area trentino   # or a list, regioni, parchi, tutte; writes site/data/<slug>
python -m joint_forests --config config.toml --list --area parchi  # prints the slugs of a selection
llama-server -hf ggml-org/gemma-4-E4B-it-GGUF:Q4_0 --no-mmproj --reasoning-budget 0 --port 8080 &   # optional: local model for reports
python -m joint_forests.texts --config config.toml                      # optional: add reports
python -m joint_forests.national --config config.toml                   # site/data/areas.json (national index)
python -m http.server -d site                   # open http://localhost:8000
python -m joint_forests.package --config config.toml --area trentino   # downloadable zip in dist/
```

The first run downloads the Italian OSM extract from Geofabrik (about 2 GB) and turns it with osmium-tool (`apt install osmium-tool`) into one GeoPackage with every layer, `data/raw/osm_italia.gpkg`, and the catalogue of areas, `data/raw/areas.geojson`. Each area then downloads its WorldCover and Copernicus DEM tiles from AWS. A region the size of Trentino needs about 2 GB of RAM; the largest regions about four times as much.

On GitHub, `.github/workflows/pipeline.yml` has three jobs: `plan` (national data, cached for a week, and the list of areas), `area` (one job per area: analysis and package) and `site` (national index and database, published site). A push computes the case study. *Actions → pipeline → Run workflow* computes any selection: a slug, a comma-separated list, `regioni`, `parchi` or `tutte`. Runs on `main` and manual runs put each area's package in the release `sito-<slug>` (stable address `releases/download/sito-<slug>/joint-forests-<slug>.zip`) and the area's summary and GeoPackage in the release `database`, where `joint_forests_italia.gpkg` merges all of them (EPSG:3035). The `pipeline-output` branch holds the published site and the logs.

Runs on `main` deploy the site to GitHub Pages (Settings → Pages → Source: GitHub Actions) with every area computed so far, taken from the release packages. To stay under the Pages limit of 1 GB, `python -m joint_forests.site` drops background tiles deeper than `[site] max_zoom` and links each area's GeoPackage from the `database` release; the packages keep everything. The `pipeline-output` branch holds the logs of the last run and the national index.

## Whole country on your own computer

`scripts/italia.sh [AREAS] [--texts] [--publish]` computes every selected area (default `tutte`) one by one, logging each to `logs/<slug>.log` and skipping those that fail, then builds the national index, the national database and one package per area in `dist/`. With `--texts` it also writes the reports with a local model; with `--publish` it uploads packages, summaries and GeoPackages to the same releases the CI uses, so the next run on `main` shows the new areas on the site. Works on Ubuntu or WSL with `sudo apt install osmium-tool gdal-bin`, Python 3.13 and, for `--publish`, the GitHub CLI logged in. All Italy takes many hours (roughly 10 to 40 minutes per area); the largest regions need about 8 GB of RAM.

Reports run only locally, never in CI. Any OpenAI-compatible server works, for example `llama-server -hf ggml-org/gemma-4-E4B-it-GGUF:Q4_0 --no-mmproj --reasoning-budget 0 --port 8080`, or a larger model on a machine with more memory; set `LLM_URL` and `LLM_MODEL` if the server or the model name differ from `[texts]`.

## Downloadable package

`python -m joint_forests.package` zips the built site with everything it needs to work offline (MapLibre and fonts are vendored in `site/vendor/`), launchers that serve it on `localhost` (`Avvia su Windows.bat` with PowerShell, no installation; `Avvia su Mac.command` and `avvia.sh` with Python 3), an Italian guide, `LICENSE` and the third-party notices. The map needs a local server because browsers block it on `file://`.

## Areas

The catalogue is built from OSM: regions by their ISO 3166-2 code (Trento and Bolzano as separate areas), national parks by `boundary=national_park` or `protect_class=2` and a name starting with "Parco Nazionale", above `min_park_km2`. Each area uses its own UTM zone. Optional per-area settings (title, official forest figure, planting reference) go in `[areas.<slug>]`. Species profiles and planting belts are written for the Alps and Apennines and should be reviewed for Mediterranean areas.

## Outputs (`site/data/<slug>`, plus `site/data/areas.json`)

| File | Content |
|---|---|
| `summary.json` | Profiles with their statistics, basemap and tiles, configuration and attributions |
| `basemap.jpg`, `tiles/{z}/{x}/{y}.jpg` | Shaded relief and land cover background (Web Mercator) |
| `municipalities.json` | Municipalities with area and forest cover |
| `joint_forests_<slug>.gpkg` | All layers of the area for GIS, in its UTM zone |
| `boundary.json`, `patches.json` | Study area and forest patches with area (GeoJSON) |
| `rivers.json`, `roads.json`, `railways.json`, `protected.json`, `places.json` | Map overlays from OSM (GeoJSON) |
| `<profile>/links.json` | Least-cost links with effective distance and dispersal probability |
| `<profile>/corridors.json` | Candidate corridors with rank, costs, crossings, land cover, elevation profile, belt, species, protected areas, PC and ECA gain, narrowest point, robustness, profiles sharing the stretch, and the report when written |
| `<profile>/bands.json` | Least-cost corridor bands of the ranked corridors |

## Limitations

- WorldCover overall accuracy is about 77%; some tree crops may still be classified as forest.
- Each area stops at its boundary: corridors crossing into a neighbouring area are not considered.
- Paths are computed on a 30 m grid: corridors are planning indications, not designs.
- Planting lists depend only on elevation; Natura 2000 habitat types are not yet included.

## Data and attribution

- © ESA WorldCover project / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium, CC BY 4.0.
- Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.
- © OpenStreetMap contributors, ODbL. Derived databases published with the site are subject to the ODbL.

Full notices, including the Copernicus liability statement and the licences of the software shipped with the site, are in `NOTICE.md`.

## Legacy

`legacy/` holds the original exam project (OSM vector analysis, OCR and NLP on habitat sheets, LLM reports). It is kept for reference and is not used by the new pipeline.
