# Third-party software and data

Joint Forests is free software under the GNU Affero General Public License v3.0
(see `LICENSE`). Its results (maps, sheets, tables, GeoPackages) are under CC BY 4.0,
except data derived from OpenStreetMap, which stay under the ODbL 1.0. All
third-party components below are under permissive licences compatible with the AGPL.

## Data

| Source | Licence | Required notice |
|---|---|---|
| ESA WorldCover 2021 v200 | CC BY 4.0 | © ESA WorldCover project / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium |
| Copernicus DEM GLO-30 (WorldDEM-30) | Copernicus WorldDEM-30 licence (free, commercial use allowed) | produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved. The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30. |
| OpenStreetMap | ODbL 1.0 | © OpenStreetMap contributors. Databases derived from OSM and published with the site (the files in `data/`, including `joint_forests.gpkg`) are available under the ODbL. |

## Software shipped with the site

| Component | Licence | Location |
|---|---|---|
| MapLibre GL JS 4.7.1 | BSD-3-Clause | `site/vendor/maplibre-gl.js`, licence in `site/vendor/LICENSE-maplibre-gl.txt` |
| Source Sans 3, Source Serif 4 (Adobe) | SIL Open Font License 1.1 | `site/vendor/fonts/`, licences alongside |

## Software used to build the data (not shipped)

| Component | Licence |
|---|---|
| geopandas, numpy, pandas, rasterio, scikit-image, scipy, shapely | BSD-3-Clause |
| osmnx, pyproj, pytest | MIT |
| pillow | MIT-CMU (HPND) |
| requests | Apache-2.0 |
| GDAL and PROJ (inside the rasterio and pyproj wheels) | MIT |
| llama.cpp (`llama-server`, optional local reports) | MIT |
| Gemma 4 E4B (default model for the optional local reports) | Apache-2.0 |
