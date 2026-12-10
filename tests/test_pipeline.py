import json
import tomllib
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
from rasterio.transform import from_origin
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from shapely.geometry import LineString, box

from joint_forests import analysis, areas, basemap, corridors, download, export, grid, osm, texts
from joint_forests.__main__ import (analyse, municipality_stats, profile_config, profile_keys, robustness,
                                    shared_corridors)

ROOT = Path(__file__).resolve().parents[1]
RES = 30
CRS = "EPSG:32632"
TRANSFORM = from_origin(600000, 5100000, RES, RES)


@pytest.fixture
def raw_cfg():
    with open(ROOT / "config.toml", "rb") as f:
        cfg = tomllib.load(f)
    return cfg


@pytest.fixture
def cfg(raw_cfg):
    return profile_config(raw_cfg, "capriolo")


def two_forests(shape=(60, 100)):
    """Forest on the left and right, cropland in between."""
    lc = np.full(shape, 40, dtype=np.uint8)
    lc[:, :30] = 10
    lc[:, 70:] = 10
    return lc


def test_worldcover_tiles_for_trentino():
    assert download.worldcover_tiles((10.45, 45.67, 11.98, 46.53)) == ["N45E009"]
    assert download.worldcover_tiles((8.5, 44.5, 9.5, 45.5)) == ["N42E006", "N42E009", "N45E006", "N45E009"]


def test_tunnels_and_bridges_are_not_barriers():
    roads = gpd.GeoDataFrame({"tunnel": ["yes", None, "no", None], "bridge": [None, "viaduct", None, None]},
                             geometry=[LineString([(0, i), (1, i)]) for i in range(4)])
    assert len(osm.drop_passable(roads)) == 2


def test_label_patches_drops_small_patches():
    forest = np.zeros((20, 20), dtype=bool)
    forest[0:10, 0:10] = True      # 100 cells
    forest[15:17, 15:17] = True    # 4 cells
    labels, areas = analysis.label_patches(forest, cell_ha=0.09, min_ha=1.0)
    assert labels.max() == 1
    assert areas.tolist() == pytest.approx([9.0])
    assert labels[15, 15] == 0


def test_least_cost_link_crosses_the_gap():
    lc = two_forests()
    resistance = np.where(lc == 10, 1.0, 40.0)
    labels, _ = analysis.label_patches(lc == 10, 0.09, 1.0)
    links = analysis.least_cost_links(resistance, labels, RES)
    assert len(links) == 1
    link = links[0]
    path = link["path"]
    assert (link["a"], link["b"]) == (1, 2)
    assert labels[tuple(path[0])] == 1 and labels[tuple(path[-1])] == 2
    assert (labels[path[1:-1, 0], path[1:-1, 1]] == 0).all()
    # Straight crossing: 40 cells of resistance 40, plus two half steps into the edges.
    assert link["length_m"] == pytest.approx(41 * RES)
    assert link["cost"] == pytest.approx((40 * 40 - 40 + (40 + analysis.EPS)) * RES, rel=1e-6)


def test_allocation_splits_the_gap_between_patches():
    lc = two_forests()
    resistance = np.where(lc == 10, 1.0, 40.0)
    labels, _ = analysis.label_patches(lc == 10, 0.09, 1.0)
    costs = np.where(labels > 0, analysis.EPS, resistance)
    from skimage.graph import MCP_Geometric
    mcp = MCP_Geometric(costs)
    seeds = [(30, 5), (30, 95)]
    _, tb = mcp.find_costs(seeds)
    alloc = analysis.allocate(tb, np.asarray(mcp.offsets), labels)
    assert (alloc[:, :45] == 1).all() and (alloc[:, 55:] == 2).all()


def test_pc_numerator_matches_definition():
    areas = np.array([10.0, 5.0, 2.0])
    links = [{"a": 1, "b": 2}, {"a": 2, "b": 3}]
    dist = analysis.all_pairs_distances(3, links, [100.0, 300.0])
    theta = analysis.theta_from_median(200.0)
    p = lambda d: np.exp(-theta * d)
    expected = (100 + 25 + 4) + 2 * (10 * 5 * p(100) + 5 * 2 * p(300) + 10 * 2 * p(400))
    assert analysis.pc_numerator(areas, dist, theta) == pytest.approx(expected)
    assert analysis.theta_from_median(200.0) * 200.0 == pytest.approx(np.log(2))


def test_improved_distances_equals_recomputation():
    rng = np.random.default_rng(0)
    n = 30
    edges = {(i, j): rng.uniform(1, 10) for i in range(n) for j in range(i + 1, n) if rng.random() < 0.15}
    links = [{"a": i + 1, "b": j + 1} for i, j in edges]
    dist = analysis.all_pairs_distances(n, links, list(edges.values()))
    (u, v), w = next(iter(edges.items()))
    updated = analysis.improved_distances(dist, u, v, w / 5)
    edges[(u, v)] = w / 5
    recomputed = analysis.all_pairs_distances(n, links, list(edges.values()))
    assert np.allclose(updated, recomputed)


def test_prioritize_prefers_gain_per_euro():
    areas = np.array([100.0, 100.0, 100.0, 1.0])
    links = [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    dist = analysis.all_pairs_distances(4, links, [5000.0, 5000.0])
    theta = analysis.theta_from_median(2000.0)
    cands = [{"u": 0, "v": 1, "d_new": 500.0, "cost_eur": 1e6},
             {"u": 2, "v": 3, "d_new": 500.0, "cost_eur": 1e5}]
    order = analysis.prioritize(dist, areas, theta, cands)
    assert [k for k, _ in order] == [0, 1]
    assert all(g > 0 for _, g in order)


def synthetic_layers():
    x_road = TRANSFORM.c + 50 * RES
    road = gpd.GeoDataFrame({"highway": ["motorway", "motorway"], "name": ["A22", "A22"]},
                            geometry=[LineString([(x_road, 5100000), (x_road, 5098200)]),
                                      LineString([(x_road + 20, 5100000), (x_road + 20, 5098200)])], crs=CRS)
    town = gpd.GeoDataFrame({"name": ["Comune di Prova"], "admin_level": ["8"]},
                            geometry=[box(600000, 5098200, 603000, 5100000)], crs=CRS)
    empty = gpd.GeoDataFrame({"name": []}, geometry=[], crs=CRS)
    return {"roads": road, "railways": empty, "rivers": empty, "orchards": empty, "municipalities": town}


def test_minor_road_does_not_split_a_forest(cfg):
    lc = np.full((40, 40), 10, dtype=np.uint8)
    layers = synthetic_layers()
    layers["roads"] = layers["roads"].assign(highway="secondary")
    _, _, forest, _ = grid.build_layers(lc, layers, np.ones(lc.shape, dtype=bool), TRANSFORM, cfg)
    assert forest.all()


def test_orchards_are_not_forest_but_restorable(cfg):
    lc = np.full((40, 40), 10, dtype=np.uint8)
    layers = synthetic_layers()
    layers["roads"] = layers["roads"].iloc[:0]
    layers["orchards"] = gpd.GeoDataFrame({"landuse": ["orchard"]}, geometry=[box(600300, 5098800, 600600, 5100000)], crs=CRS)
    resistance, restored, forest, restore_class = grid.build_layers(lc, layers, np.ones(lc.shape, dtype=bool), TRANSFORM, cfg)
    orchard = restore_class == grid.ORCHARD_CLASS
    assert orchard.any() and not forest[orchard].any()
    assert (resistance[orchard] == cfg["resistance"]["orchard_vineyard"]).all() and (restored[orchard] == 1).all()


def test_functional_link_can_be_strengthened(cfg):
    lc = two_forests()
    lc[:, 30:70] = 20  # shrubland gap: 40 cells x 5 = effective distance 6000 m
    cfg["connectivity"]["median_dispersal_m"] = 20000  # p ~ 0.81: already functional
    layers = synthetic_layers()
    layers["roads"] = layers["roads"].iloc[:0]
    result = analyse(cfg, lc, layers, np.ones(lc.shape, dtype=bool), TRANSFORM)
    [corridor] = result["candidates"]
    assert corridor["d_new"] < corridor["d_current"] and corridor["gain_pct"] > 0


def test_end_to_end_on_synthetic_landscape(cfg, tmp_path):
    lc = two_forests()
    inside = np.ones(lc.shape, dtype=bool)
    result = analyse(cfg, lc, synthetic_layers(), inside, TRANSFORM)
    assert result["stats"]["patches"] == 2
    assert result["stats"]["links"] == 1
    [corridor] = result["candidates"]
    assert corridor["rank"] == 1 and corridor["gain_pct"] > 0
    assert [c["kind"] for c in corridor["crossings"]] == ["motorway"]  # dual carriageway counted once
    assert corridor["crossing_eur"] == cfg["restoration"]["crossing_cost"]["motorway"]
    assert corridor["planting_eur"] > 0
    assert corridor["d_new"] < corridor["d_current"]
    assert corridor["municipalities"] == ["Comune di Prova"]

    assert corridor["belt"] == "collinare" and corridor["elevation_m"] is None  # no DEM: lowest belt
    assert "hedgerow" in corridor["species"]

    assert corridor["band"]["area_ha"] > 0 and corridor["band"]["narrowest"]["width_m"] >= RES

    area = gpd.GeoDataFrame(geometry=[box(600000, 5098200, 603000, 5100000)], crs=CRS)
    layers = export.write_profile(tmp_path / "capriolo", result, CRS)
    town = municipality_stats(synthetic_layers()["municipalities"], result["labels"] > 0, inside, TRANSFORM)
    layers |= export.write_shared(tmp_path, area, result["labels"], result["areas"], TRANSFORM, CRS, synthetic_layers(),
                                  [[0, 0]] * 4, {"capriolo": {"stats": result["stats"]}},
                                  cfg | {"profiles": {"default": "capriolo"}}, town)
    export.write_gpkg(tmp_path / "out.gpkg", layers)
    saved = json.loads((tmp_path / "capriolo" / "corridors.json").read_text())
    first = saved["features"][0]["properties"]
    assert first["rank"] == 1 and first["band_ha"] > 0 and 10 < first["narrowest"]["lon"] < 11
    assert len(json.loads((tmp_path / "capriolo" / "bands.json").read_text())["features"]) == 1
    [comune] = json.loads((tmp_path / "municipalities.json").read_text())["features"]
    assert comune["properties"]["forest_pct"] == pytest.approx(60, abs=0.5)  # 60 of 100 columns are forest
    import pyogrio
    assert {"corridoi", "fasce", "macchie", "comuni"} <= {name for name, _ in pyogrio.list_layers(tmp_path / "out.gpkg")}
    patches = json.loads((tmp_path / "patches.json").read_text())
    assert len(patches["features"]) == 2
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["profiles"]["capriolo"]["stats"]["patches"] == 2 and summary["default_profile"] == "capriolo"
    assert (tmp_path / "roads.json").exists()


def test_profiles_set_the_parameters_the_analysis_reads(raw_cfg):
    keys = profile_keys(raw_cfg)
    assert raw_cfg["profiles"]["default"] in keys and len(keys) == 4
    bear = profile_config(raw_cfg, "orso")
    assert bear["habitat"]["min_patch_ha"] == 500 and bear["connectivity"]["median_dispersal_m"] == 40000
    assert bear["resistance"]["roads"]["motorway"] == 2000
    assert "resistance" not in raw_cfg  # the original is not modified


def test_planting_follows_elevation_and_context(raw_cfg):
    assert corridors.planting(500, False, False, raw_cfg)[0] == "collinare"
    belt, species = corridors.planting(1200, True, True, raw_cfg)
    assert belt == "montana" and "Fagus sylvatica" in species["trees"]
    assert set(species) == {"trees", "shrubs", "riparian", "hedgerow"}
    assert corridors.planting(2600, False, False, raw_cfg)[0] == "subalpina"  # above the last belt: the last one


def test_texts_are_cached_by_their_input(raw_cfg, monkeypatch):
    calls = []

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "Piantare *Fagus sylvatica*." + " parola" * 100}}]}

    monkeypatch.setattr(texts.requests, "post", lambda url, json, timeout: calls.append(json) or Reply())
    cache = {}
    corridor = {"rank": 1, "species": {"trees": ["Fagus sylvatica"]}, "length_m": 300}
    assert texts.write([corridor], "Capriolo", raw_cfg, cache) == 1 and "Fagus" in corridor["text"]
    again = {"rank": 1, "species": {"trees": ["Fagus sylvatica"]}, "length_m": 300}
    assert texts.write([again], "Capriolo", raw_cfg, cache) == 1 and len(calls) == 1  # second time from the cache
    assert calls[0]["model"] == raw_cfg["texts"]["model"]


def test_generated_texts_must_stay_within_the_species_lists():
    corridor = {"species": {"trees": ["Fagus sylvatica"], "shrubs": ["Corylus avellana"]}}
    body = " parola" * 100
    assert texts.valid(f"Piantare *Fagus sylvatica* e *Corylus avellana*.{body}", corridor)
    assert not texts.valid(f"Piantare *Quercus alba*.{body}", corridor)
    assert not texts.valid("Troppo breve con *Fagus sylvatica*.", corridor)


def test_dem_tiles_for_trentino():
    assert download.dem_tiles((10.45, 45.67, 11.98, 46.53)) == [
        "Copernicus_DSM_COG_10_N45_00_E010_00_DEM", "Copernicus_DSM_COG_10_N45_00_E011_00_DEM",
        "Copernicus_DSM_COG_10_N46_00_E010_00_DEM", "Copernicus_DSM_COG_10_N46_00_E011_00_DEM"]


def test_basemap_is_a_jpeg_in_the_right_place(tmp_path):
    lc = two_forests()
    dem = np.tile(np.linspace(200, 800, lc.shape[1], dtype=np.float32), (lc.shape[0], 1))
    corners = basemap.render(lc, dem, np.ones(lc.shape, dtype=bool), TRANSFORM, CRS, tmp_path / "b.jpg", 30)
    assert (tmp_path / "b.jpg").read_bytes()[:2] == b"\xff\xd8"
    assert not list(tmp_path.glob("*.aux.xml"))
    (w, n), _, (e, s), _ = corners
    assert 10.25 < w < e < 10.4 and 46.0 < s < n < 46.1  # UTM 32N: 600 km easting, 5100 km northing


def test_band_finds_the_narrow_point(cfg):
    lc = two_forests()
    lc[:, 30:70] = 50                  # built-up gap
    lc[20:41, 30:70] = 40              # a cropland passage 21 cells wide...
    lc[:, 49:52][(np.arange(60) < 29) | (np.arange(60) > 31)] = 50  # ...squeezed to 3 cells in the middle
    layers = synthetic_layers()
    layers["roads"] = layers["roads"].iloc[:0]
    result = analyse(cfg, lc, layers, np.ones(lc.shape, dtype=bool), TRANSFORM)
    [corridor] = result["candidates"]
    narrowest = corridor["band"]["narrowest"]
    assert narrowest["width_m"] == 3 * RES
    assert abs(narrowest["x"] - (TRANSFORM.c + 50.5 * RES)) <= RES
    assert corridor["band"]["polygon"].bounds[1] >= 5100000 - 41 * RES  # the band stays in the passage


def test_robustness_counts_the_runs_that_propose_a_corridor(cfg):
    counts = robustness(cfg, two_forests(), synthetic_layers(), np.ones((60, 100), dtype=bool), TRANSFORM, 3, 0.5)
    assert counts == {(1, 2): 3}


def test_corridors_shared_between_profiles():
    square = lambda x: {"rank": 1, "band": {"polygon": box(x, 0, x + 10, 10)}}
    results = {"a": {"candidates": [square(0)]}, "b": {"candidates": [square(5)]}, "c": {"candidates": [square(9)]}}
    shared_corridors(results, min_overlap=0.25)
    assert results["a"]["candidates"][0]["shared_with"] == ["b"]
    assert results["b"]["candidates"][0]["shared_with"] == ["a", "c"]
    assert results["b"]["candidates"][0]["matches"] == [["a", 1], ["c", 1]]


def test_background_tiles(tmp_path, raw_cfg):
    import rasterio
    from rasterio.transform import from_bounds
    profile = {"driver": "GTiff", "width": 400, "height": 400, "count": 1, "crs": "EPSG:4326",
               "transform": from_bounds(11.0, 46.0, 11.2, 46.2, 400, 400)}
    lc = np.full((400, 400), 10, dtype=np.uint8)
    lc[:, 200:] = 40
    with rasterio.open(tmp_path / "lc.tif", "w", dtype="uint8", nodata=0, **profile) as dst:
        dst.write(lc, 1)
    dem = np.tile(np.linspace(300, 1500, 400, dtype=np.float32), (400, 1))
    with rasterio.open(tmp_path / "dem.tif", "w", dtype="float32", **profile) as dst:
        dst.write(dem, 1)
    area = gpd.GeoDataFrame(geometry=[box(11.05, 46.05, 11.15, 46.15)], crs="EPSG:4326")
    cfg = raw_cfg["tiles"] | {"min_zoom": 10, "max_zoom": 12, "context_m": 1000}
    n = basemap.render_tiles([tmp_path / "lc.tif"], [tmp_path / "dem.tif"], area, tmp_path / "tiles", cfg)
    files = sorted((tmp_path / "tiles").rglob("*.jpg"))
    assert n == len(files) and {p.parts[-3] for p in files} == {"10", "11", "12"}
    assert files[0].read_bytes()[:2] == b"\xff\xd8"
    from PIL import Image
    z12 = [p for p in files if p.parts[-3] == "12"]
    img = np.asarray(Image.open(z12[len(z12) // 2]))
    assert img.shape == (256, 256, 3) and img.std() > 0


def test_package_holds_one_area_launchers_and_licences(tmp_path, raw_cfg):
    import zipfile
    from joint_forests import package
    site = tmp_path / "site"
    for slug in ("trentino", "veneto"):
        (site / "data" / slug / "tiles" / "7").mkdir(parents=True)
        (site / "data" / slug / "tiles" / "7" / "1.jpg").write_bytes(b"\xff\xd8")
    (site / "index.html").write_text("<!DOCTYPE html>")
    (site / "data" / "trentino" / "x.tif.aux.xml").write_text("")
    feature = lambda slug, computed: {"type": "Feature", "geometry": None, "properties": {
        "slug": slug, "name": slug.title(), "computed": computed, "public": False, "title": f"Corridoi {slug}",
        "generated": "2026-12-10T10:00:00+00:00"}}
    (site / "data" / "areas.json").write_text(json.dumps({"type": "FeatureCollection", "features": [
        feature("trentino", True), feature("veneto", True), feature("lazio", False)]}))
    path = package.build(raw_cfg, tmp_path / "dist", ["trentino"], site)
    assert path.name == "joint-forests-trentino-20261210.zip"
    top = "joint-forests-trentino"
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        assert {f"{top}/sito/index.html", f"{top}/sito/data/trentino/tiles/7/1.jpg", f"{top}/Avvia su Windows.bat",
                f"{top}/avvia.ps1", f"{top}/avvia.sh", f"{top}/LICENSE", f"{top}/LICENZE.md", f"{top}/LEGGIMI.txt"} <= names
        assert not any("/veneto/" in n for n in names) and f"{top}/sito/data/trentino/x.tif.aux.xml" not in names
        index = json.loads(z.read(f"{top}/sito/data/areas.json"))
        assert [f["properties"]["slug"] for f in index["features"]] == ["trentino"]
        assert index["features"][0]["properties"]["public"]
        assert (z.getinfo(f"{top}/avvia.sh").external_attr >> 16) & 0o111
        guide = z.read(f"{top}/LEGGIMI.txt").decode()
        assert "Corridoi trentino" in guide and raw_cfg["product"]["owner"] in guide and "{" not in guide


def test_area_selection_and_settings(raw_cfg):
    from joint_forests.__main__ import area_config
    cat = gpd.GeoDataFrame({"slug": ["trentino", "veneto", "parco-stelvio"], "name": ["Trentino", "Veneto", "Parco Nazionale dello Stelvio"],
                            "kind": ["regione", "regione", "parco"], "crs": ["EPSG:32632"] * 3, "km2": [6207.0, 18345.0, 1346.0]},
                           geometry=[box(10.4, 45.6, 12, 46.5), box(10.6, 44.7, 13.1, 46.7), box(10.2, 46.2, 10.9, 46.7)], crs="EPSG:4326")
    assert areas.select(cat, "parchi")["slug"].tolist() == ["parco-stelvio"]
    assert areas.select(cat, "veneto,trentino")["slug"].tolist() == ["trentino", "veneto"]
    with pytest.raises(ValueError):
        areas.select(cat, "atlantide")
    trentino = area_config(raw_cfg, next(cat.itertuples()))
    assert trentino["area"]["title"] == raw_cfg["areas"]["trentino"]["title"] and trentino["data"]["reference_forest_ha"]
    veneto = area_config(raw_cfg, list(cat.itertuples())[1])
    assert veneto["area"]["title"] == "Corridoi ecologici – Veneto" and "reference_forest_ha" not in veneto["data"]
    assert areas.utm_crs(box(12.4, 41.8, 12.6, 42.0)) == "EPSG:32633" and areas.slugify("Valle d'Aosta") == "valle-d-aosta"


@pytest.mark.skipif(not __import__("shutil").which("osmium"), reason="osmium-tool not installed")
def test_national_osm_and_catalogue(tmp_path):
    import subprocess
    xml = """<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">
 <node id="1" version="1" lat="46.0" lon="11.0"/><node id="2" version="1" lat="46.0" lon="11.2"/>
 <node id="3" version="1" lat="46.2" lon="11.2"/><node id="4" version="1" lat="46.2" lon="11.0"/>
 <node id="5" version="1" lat="46.1" lon="11.05"/><node id="6" version="1" lat="46.1" lon="11.15"/>
 <node id="7" version="1" lat="46.15" lon="11.1"><tag k="place" v="town"/><tag k="name" v="Paese"/></node>
 <way id="10" version="1"><nd ref="5"/><nd ref="6"/><tag k="highway" v="motorway"/><tag k="name" v="A22"/></way>
 <way id="11" version="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="motorway"/><tag k="tunnel" v="yes"/></way>
 <way id="12" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/></way>
 <relation id="100" version="1"><member type="way" ref="12" role="outer"/><tag k="type" v="boundary"/>
  <tag k="boundary" v="administrative"/><tag k="admin_level" v="6"/><tag k="name" v="Trentino"/><tag k="ISO3166-2" v="IT-TN"/></relation>
 <relation id="101" version="1"><member type="way" ref="12" role="outer"/><tag k="type" v="boundary"/>
  <tag k="boundary" v="national_park"/><tag k="protect_class" v="2"/><tag k="name" v="Parco Nazionale dello Stelvio"/></relation>
</osm>"""
    (tmp_path / "t.osm").write_text(xml)
    subprocess.run(["osmium", "cat", str(tmp_path / "t.osm"), "-o", str(tmp_path / "t.osm.pbf")], check=True)
    osm.build(tmp_path / "t.osm.pbf", tmp_path / "italia.gpkg")
    roads = osm.read(tmp_path / "italia.gpkg", "roads", (10, 45, 12, 47))
    assert roads["name"].tolist() == ["A22"]  # the tunnel is not a barrier
    cat = areas.catalog(tmp_path / "italia.gpkg", min_park_km2=30)
    assert cat["slug"].tolist() == ["trentino", "parco-stelvio"] and set(cat["crs"]) == {"EPSG:32632"}


def test_national_index(tmp_path, raw_cfg):
    from joint_forests import national
    (tmp_path / "trentino").mkdir()
    (tmp_path / "trentino" / "summary.json").write_text(json.dumps({"generated": "2026-12-10T10:00:00+00:00",
        "config": {"area": {"title": "T"}}, "profiles": {"capriolo": {"name": "Capriolo", "stats": {"forest_ha": 10, "prioritized": 3}}}}))
    cat = gpd.GeoDataFrame({"slug": ["trentino", "veneto"], "name": ["Trentino", "Veneto"], "kind": ["regione"] * 2,
                            "km2": [1.0, 2.0]}, geometry=[box(11, 46, 11.1, 46.1), box(12, 45, 12.1, 45.1)], crs="EPSG:4326")
    out = national.index(raw_cfg | {"areas": raw_cfg["areas"] | {"public": ["trentino"]}}, tmp_path, cat)
    assert all(f["properties"]["public"] for f in national.index(raw_cfg | {"areas": raw_cfg["areas"] | {"public": "all"}}, tmp_path, cat)["features"])
    first, second = (f["properties"] for f in out["features"])
    assert first["computed"] and first["public"] and first["case_study"] and first["profiles"]["capriolo"]["prioritized"] == 3
    assert not second["computed"] and not second["public"] and "profiles" not in second
    assert json.loads((tmp_path / "areas.json").read_text())["case_study"] == "trentino"


def test_short_corridor_keeps_a_band(cfg):
    lc = np.full((60, 100), 10, dtype=np.uint8)
    lc[:, 48:52] = 40  # a 4-cell cropland gap, uniform along its length
    layers = synthetic_layers()
    layers["roads"] = layers["roads"].iloc[:0]
    result = analyse(cfg, lc, layers, np.ones(lc.shape, dtype=bool), TRANSFORM)
    [corridor] = result["candidates"]
    assert corridor["band"]["narrowest"]["width_m"] > 3 * RES  # not just the path


def test_cut_short_or_wrong_reports_are_not_kept(monkeypatch, raw_cfg):
    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"finish_reason": "length", "message": {"content": "Piantare *Fagus sylvatica*"}}]}

    sent = []
    monkeypatch.setattr(texts.requests, "post", lambda url, json, timeout: sent.append(json) or Reply())
    corridor = {"rank": 1, "species": {"trees": ["Fagus sylvatica"]}, "municipalities": ["Trento"]}
    cache = {}
    assert texts.write([corridor], "Capriolo", raw_cfg, cache) == 0 and cache == {} and "text" not in corridor
    assert sent[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert texts.problems("Si piantino *Quercus rubra*." + " parola" * 90, corridor) == \
        ["species not in the sheet: Quercus rubra"]



def test_site_is_trimmed_for_the_web(tmp_path, raw_cfg):
    from joint_forests import site
    area = tmp_path / "data" / "veneto"
    for z in (11, 12, 13):
        (area / "tiles" / str(z) / "1").mkdir(parents=True)
        (area / "tiles" / str(z) / "1" / "1.jpg").write_bytes(b"x" * 10)
    (area / "joint_forests_veneto.gpkg").write_bytes(b"x" * 100)
    (area / "summary.json").write_text(json.dumps({"tiles": {"maxzoom": 13}, "download": "joint_forests_veneto.gpkg"}))
    cfg = raw_cfg | {"site": {"max_zoom": 11}}
    assert site.prepare(tmp_path, cfg) < 1000
    s = json.loads((area / "summary.json").read_text())
    assert sorted(p.name for p in (area / "tiles").iterdir()) == ["11"] and s["tiles"]["maxzoom"] == 11
    assert s["download"] == f"{raw_cfg['product']['releases_url']}/database/joint_forests_veneto.gpkg"
    assert not (area / "joint_forests_veneto.gpkg").exists()


def test_natura2000_sites_and_habitats(tmp_path):
    import zipfile
    from joint_forests import natura
    sites = gpd.GeoDataFrame({"SITECODE": ["IT3120001", "AT1"], "SITENAME": ["Alta Val di Rabbi", "X"], "SITETYPE": ["B", "A"],
                              "MS": ["IT", "AT"]}, geometry=[box(600000, 5098000, 601000, 5099000), box(0, 0, 1, 1)], crs=CRS)
    sites.to_file(tmp_path / "n2k.gpkg", driver="GPKG")
    with zipfile.ZipFile(tmp_path / "vector.zip", "w") as z:
        z.write(tmp_path / "n2k.gpkg", "Natura2000_end2023.gpkg")
    with zipfile.ZipFile(tmp_path / "tabular.zip", "w") as z:
        z.writestr("Natura2000_end2023_HABITATS.csv",
                   "COUNTRY_CODE,SITECODE,HABITATCODE,DESCRIPTION,COVER_HA\n"
                   "IT,IT3120001,9410,Acidophilous Picea forests,120.5\nIT,IT3120001,6430,Hydrophilous tall herb,3\n"
                   "AT,AT1,9110,Luzulo-Fagetum,10\n")
    got = natura.sites_from_zip(tmp_path / "vector.zip", "IT")
    assert got["code"].tolist() == ["IT3120001"] and got.crs.to_epsg() == 4326
    habitats = natura.habitats_from_zip(tmp_path / "tabular.zip", "IT")
    assert habitats == {"IT3120001": [["9410", "Acidophilous Picea forests", 120.5], ["6430", "Hydrophilous tall herb", 3.0]]}
    near = natura.near(got.to_crs(CRS), habitats, box(601500, 5098000, 601600, 5098100), 1000, top=1)
    assert near == [{"code": "IT3120001", "name": "Alta Val di Rabbi", "type": "B", "habitats": [["9410", "Acidophilous Picea forests", 120.5]]}]


def test_network_for_the_simulator(tmp_path, cfg):
    result = analyse(cfg, two_forests(), synthetic_layers(), np.ones((60, 100), dtype=bool), TRANSFORM)
    shared = result["labels"].copy()
    assert export.write_network(tmp_path, result, shared, max_patches=10)
    net = json.loads((tmp_path / "network.json").read_text())
    assert len(net["areas"]) == 2 and net["dist"][0][0] == 0 and net["dist"][0][1] > 0 and net["ids"][1:] == [0, 1]
    assert not export.write_network(tmp_path, result, shared, max_patches=1) and not (tmp_path / "network.json").exists()


def test_municipality_plants(raw_cfg):
    from joint_forests.__main__ import municipality_stats
    forest = two_forests() == 10
    dem = np.full(forest.shape, 1200.0)
    towns = municipality_stats(synthetic_layers()["municipalities"], forest, np.ones(forest.shape, bool), TRANSFORM, dem, raw_cfg)
    row = towns.iloc[0]
    assert row["elevation_m"] == 1200 and row["belt"] == "montana" and row["species"]["trees"]
