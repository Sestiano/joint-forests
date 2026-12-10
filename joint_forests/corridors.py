"""Candidate corridors: geometry, land cover along the path, crossings, indicative cost."""

import numpy as np
from affine import Affine
from rasterio.features import shapes
from scipy import ndimage
from shapely.geometry import LineString, shape
from shapely.ops import unary_union
from skimage.graph import MCP_Geometric

from .analysis import EPS, SQRT2, path_cost
from .grid import ORCHARD_CLASS
from .natura import near as natura_near

LANDCOVER_NAMES = {10: "Bosco", 20: "Arbusteto", 30: "Prateria", 40: "Seminativo", 50: "Urbanizzato",
                   60: "Suolo nudo", 70: "Neve e ghiaccio", 80: "Acqua", 90: "Zona umida",
                   95: "Mangrovie", 100: "Muschi e licheni", ORCHARD_CLASS: "Frutteti e vigneti"}
CROSSING_MERGE_M = 100  # dual carriageways and parallel tracks count as one structure
MAX_WIDTH_M = 1500  # band widths are measured up to this value


def cells_to_line(path, transform):
    x = transform.c + (path[:, 1] + 0.5) * transform.a
    y = transform.f + (path[:, 0] + 0.5) * transform.e
    return LineString(np.column_stack([x, y]))


def crossings(line, infra):
    """Roads and railways crossed by the line, merging hits of the same kind closer than 100 m.

    infra: GeoDataFrame of lines with columns kind and name, in the line's CRS.
    """
    hits = []
    for i in infra.sindex.query(line, predicate="intersects"):
        row = infra.iloc[i]
        inter = line.intersection(row.geometry)
        for part in getattr(inter, "geoms", [inter]):
            if not part.is_empty:
                hits.append((line.project(part.centroid), row["kind"], row["name"]))
    merged = []
    for pos, kind, name in sorted(hits, key=lambda h: h[0]):
        if merged and merged[-1]["kind"] == kind and pos - merged[-1]["pos_m"] < CROSSING_MERGE_M:
            continue
        merged.append({"pos_m": round(pos), "kind": kind, "name": name if isinstance(name, str) else None})
    return merged


def planting(elevation_m, crosses_water, farmland, cfg):
    """Altitudinal belt and suggested native species for a corridor at the given mean elevation."""
    belts = cfg["planting"]["belts"]
    belt = next((b for b in belts if elevation_m is None or elevation_m <= b["max_m"]), belts[-1])
    species = {"trees": belt["trees"], "shrubs": belt["shrubs"]}
    if crosses_water:
        species["riparian"] = cfg["planting"]["riparian"]
    if farmland:
        species["hedgerow"] = cfg["planting"]["hedgerow"]
    return belt["name"], species


def near(gdf, geom, distance_m=0):
    """Rows of gdf within distance_m of geom."""
    if gdf is None or gdf.empty:
        return gdf
    area = geom.buffer(distance_m) if distance_m else geom
    return gdf.iloc[gdf.sindex.query(area, predicate="intersects")]


def names_near(gdf, geom, distance_m=0):
    hit = near(gdf, geom, distance_m)
    return [] if hit is None else sorted({n for n in hit.get("name", []) if isinstance(n, str)})


def elevation_profile(dem, path, cellsize, points=60):
    """Elevation along the path as [[distance m, elevation m], ...], at most `points` samples."""
    step = np.where(np.abs(np.diff(path, axis=0)).sum(axis=1) == 2, SQRT2, 1.0) * cellsize
    dist = np.r_[0, np.cumsum(step)]
    z = dem[path[:, 0], path[:, 1]]
    pick = np.unique(np.linspace(0, len(path) - 1, min(points, len(path))).round().astype(int))
    return [[round(float(dist[i])), round(float(z[i]))] for i in pick if np.isfinite(z[i])]


def band(link, labels, resistance, transform, frac, margin_m, extra_cells=5):
    """Least-cost corridor band around a link and its narrowest point.

    The band holds the cells outside patches through which a route between the two
    patches costs at most the least cost plus the larger of frac times the least cost and
    the cost of extra_cells cells of the path's typical resistance (cost-weighted distance
    from patch a plus from patch b). The second term keeps short corridors from shrinking
    to the path itself. Its width along the path is measured with a distance
    transform in which the two patches count as open ground. Returns the band polygon,
    its area and the narrowest point on the path, or None if the band is empty.
    """
    path, a, b = link["path"], link["a"], link["b"]
    res = transform.a
    pad = int(np.ceil(max(margin_m, link["length_m"]) / res))
    r0, c0 = np.maximum(path.min(axis=0) - pad, 0)
    r1, c1 = np.minimum(path.max(axis=0) + pad + 1, labels.shape)
    lab = labels[r0:r1, c0:c1]
    costs = np.where(lab > 0, EPS, resistance[r0:r1, c0:c1])
    local = path - [r0, c0]

    def cost_from(patch):
        starts = np.argwhere(lab == patch)
        cum, _ = MCP_Geometric(costs, fully_connected=True).find_costs([tuple(s) for s in starts])
        return cum * res

    total = cost_from(a) + cost_from(b)
    best = total[local[:, 0], local[:, 1]].min()
    on_path = costs[local[:, 0], local[:, 1]][lab[local[:, 0], local[:, 1]] == 0]
    typical = float(np.median(on_path)) if len(on_path) else 0.0
    slack = max(frac * best, extra_cells * typical * res)
    inside = np.isfinite(total) & (total <= best + slack) & (lab == 0)
    comp, _ = ndimage.label(inside, structure=np.ones((3, 3)))
    ids = np.unique(comp[local[:, 0], local[:, 1]])
    inside = np.isin(comp, ids[ids > 0])
    if not inside.any():
        return None

    win = transform @ Affine.translation(c0, r0)
    polygon = unary_union([shape(g) for g, _ in shapes(inside.astype(np.uint8), mask=inside, transform=win)])
    free = np.flatnonzero(lab[local[:, 0], local[:, 1]] == 0)
    if not len(free):
        return None
    width = local_width(inside | (lab == a) | (lab == b), local[free], int(MAX_WIDTH_M / res / 2)) * res
    k = np.argmin(width)
    i = free[k]
    step = np.where(np.abs(np.diff(path, axis=0)).sum(axis=1) == 2, SQRT2, 1.0) * res
    along = np.r_[0, np.cumsum(step)]
    x, y = transform @ (path[i, 1] + 0.5, path[i, 0] + 0.5)
    return {"polygon": polygon.simplify(res / 2), "area_ha": round(float(inside.sum() * res * res / 1e4), 1),
            "narrowest": {"width_m": round(float(width[k])), "pos_m": round(float(along[i])), "x": x, "y": y}}


def local_width(open_ground, cells, kmax):
    """Width in cells of open ground at the given cells: the diameter of the largest disk inside
    the open ground that covers each cell (local thickness), capped at 2 * kmax - 1."""
    edt = ndimage.distance_transform_edt(open_ground)
    radius = np.zeros(len(cells))
    for k in range(1, kmax + 1):
        centres = edt >= k
        if not centres.any():
            break
        radius[ndimage.distance_transform_edt(~centres)[cells[:, 0], cells[:, 1]] < k] = k
    return 2 * radius - 1


def describe(link, landcover, restore_class, restored_costs, transform, layers, dem, cfg):
    """Metrics of the corridor that restores the link's least-cost path.

    layers: infra (roads and railways with kind, name), municipalities, protected, rivers.
    """
    path = link["path"]
    cellsize = transform.a
    inner = path[1:-1]  # first and last cells are the patch edges
    restore = restore_class[inner[:, 0], inner[:, 1]]
    classes = np.where(restore == ORCHARD_CLASS, ORCHARD_CLASS, landcover[inner[:, 0], inner[:, 1]])
    cell_ha = cellsize * cfg["restoration"]["corridor_width_m"] / 1e4

    to_plant = restore > 0
    price = cfg["restoration"]["cost_per_ha"]
    planting_eur = sum(price[str(c)] for c in restore[to_plant]) * cell_ha

    line = cells_to_line(path, transform)
    crossed = crossings(line, layers["infra"])
    crossing_eur = sum(cfg["restoration"]["crossing_cost"][c["kind"]] for c in crossed)

    values, counts = np.unique(classes, return_counts=True)
    composition = {LANDCOVER_NAMES.get(int(v), str(v)): round(100 * n / max(len(classes), 1), 1)
                   for v, n in zip(values, counts)}
    elevation = None
    if dem is not None:
        z = dem[path[:, 0], path[:, 1]]
        z = z[np.isfinite(z)]
        if len(z):
            elevation = {"min": round(float(z.min())), "mean": round(float(z.mean())), "max": round(float(z.max()))}
    profile = elevation_profile(dem, path, cellsize) if elevation else []
    rivers = near(layers["rivers"], line)
    crosses_water = bool((classes == 80).any()) or (rivers is not None and len(rivers) > 0)
    farmland = bool(np.isin(classes, [40, ORCHARD_CLASS]).any())
    belt, species = planting(elevation["mean"] if elevation else None, crosses_water, farmland, cfg)
    return {
        "geometry": line.simplify(cellsize / 2),
        "length_m": round(link["length_m"]),
        "d_current": link["cost"],
        "d_new": path_cost(restored_costs, path, cellsize),
        "landcover_pct": composition,
        "reforest_ha": round(float(to_plant.sum() * cell_ha), 2),
        "urban_m": round(float((classes == 50).sum() * cellsize)),
        "crossings": crossed,
        "planting_eur": round(planting_eur),
        "crossing_eur": round(crossing_eur),
        "cost_eur": round(planting_eur + crossing_eur),
        "municipalities": names_near(layers["municipalities"], line),
        "protected_areas": names_near(layers["protected"], line, cfg["restoration"]["protected_buffer_m"]),
        "natura2000": natura_near(layers["natura2000"], layers.get("habitats", {}), line,
                                  cfg["restoration"]["protected_buffer_m"]) if layers.get("natura2000") is not None else [],
        "elevation_m": elevation,
        "profile": profile,
        "belt": belt,
        "species": species,
    }
