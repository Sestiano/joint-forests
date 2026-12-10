"""Forest patches, least-cost links, Probability of Connectivity and corridor priorities.

Effective distances are cost-weighted metres: the sum along a path of the mean
resistance of consecutive cells times the step length.
"""

import heapq

import numpy as np
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from skimage.graph import MCP_Geometric

EPS = 1e-6  # resistance inside patches: movement within a patch is free
SQRT2 = np.sqrt(2.0)
SHIFTS = [(0, 1), (1, 0), (1, 1), (1, -1)]


def label_patches(forest, cell_ha, min_ha):
    """Label 8-connected forest patches of at least min_ha; return labels (0 = none) and areas in ha."""
    labels, n = ndimage.label(forest, structure=np.ones((3, 3)))
    counts = np.bincount(labels.ravel(), minlength=n + 1)
    keep = counts * cell_ha >= min_ha
    keep[0] = False
    new_ids = np.zeros(n + 1, dtype=np.int32)
    new_ids[keep] = np.arange(1, keep.sum() + 1)
    return new_ids[labels], counts[keep] * cell_ha


def allocate(traceback, offsets, labels):
    """Patch of origin of every cell, following the MCP traceback back to its seed."""
    rows, cols = labels.shape
    r, c = np.indices(labels.shape)
    step = offsets[np.clip(traceback, 0, None)]
    moved = traceback >= 0
    pred = np.where(moved, (r - step[..., 0]) * cols + (c - step[..., 1]), r * cols + c).ravel()
    while True:  # pointer jumping: each pass doubles the followed path length
        nxt = pred[pred]
        if np.array_equal(nxt, pred):
            break
        pred = nxt
    alloc = labels.ravel()[pred]
    alloc[traceback.ravel() == -2] = 0  # unreachable cells
    return alloc.reshape(labels.shape)


def _shift(arr, dr, dc):
    """Views of arr at cells (i, j) and (i + dr, j + dc)."""
    rows, cols = arr.shape
    a_cols = slice(0, cols - dc) if dc >= 0 else slice(-dc, cols)
    b_cols = slice(dc, cols) if dc >= 0 else slice(0, cols + dc)
    return arr[: rows - dr, a_cols], arr[dr:, b_cols]


def path_cost(values, path, cellsize):
    v = values[path[:, 0], path[:, 1]]
    step = np.where(np.abs(np.diff(path, axis=0)).sum(axis=1) == 2, SQRT2, 1.0)
    return float(((v[:-1] + v[1:]) / 2 * step).sum() * cellsize)


def path_length(path, cellsize):
    step = np.where(np.abs(np.diff(path, axis=0)).sum(axis=1) == 2, SQRT2, 1.0)
    return float(step.sum() * cellsize)


def least_cost_links(resistance, labels, cellsize):
    """Least-cost path between every pair of cost-adjacent patches (Linkage Mapper style).

    One Dijkstra run grows cost fronts from all patches at once; two patches are
    linked where their fronts meet. Returns dicts with patch ids a < b and the
    path cells from the edge of a to the edge of b.
    """
    costs = np.where(labels > 0, EPS, resistance)
    flat = labels.ravel()
    idx = np.flatnonzero(flat)
    _, first = np.unique(flat[idx], return_index=True)
    seeds = np.column_stack(np.unravel_index(idx[first], labels.shape))
    mcp = MCP_Geometric(costs, fully_connected=True)
    cum, traceback = mcp.find_costs([tuple(s) for s in seeds])
    alloc = allocate(traceback, np.asarray(mcp.offsets), labels)

    cell_ids = np.arange(labels.size).reshape(labels.shape)
    found = []
    for dr, dc in SHIFTS:
        (la, lb), (ca, cb), (ka, kb), (ia, ib) = (_shift(x, dr, dc) for x in (alloc, cum, costs, cell_ids))
        m = (la > 0) & (lb > 0) & (la != lb) & np.isfinite(ca) & np.isfinite(cb)
        step = SQRT2 if dr and dc else 1.0
        total = ca[m] + cb[m] + (ka[m] + kb[m]) / 2 * step
        found.append(np.column_stack([la[m], lb[m], ia[m], ib[m], total]))
    found = np.concatenate(found)
    if not len(found):
        return []
    lo, hi = np.minimum(found[:, 0], found[:, 1]), np.maximum(found[:, 0], found[:, 1])
    key = lo * (labels.max() + 1) + hi
    order = np.lexsort((found[:, 4], key))
    best = order[np.r_[True, key[order][1:] != key[order][:-1]]]

    links = []
    for row in found[best]:
        a, b, ia, ib = (int(x) for x in row[:4])
        path = mcp.traceback(np.unravel_index(ia, labels.shape)) + \
            mcp.traceback(np.unravel_index(ib, labels.shape))[::-1]
        path = np.array(path)
        on_a = np.flatnonzero(labels[path[:, 0], path[:, 1]] == a)
        on_b = np.flatnonzero(labels[path[:, 0], path[:, 1]] == b)
        path = path[on_a.max(): on_b.min() + 1]
        if a > b:
            a, b, path = b, a, path[::-1]
        links.append({"a": a, "b": b, "path": path,
                      "cost": path_cost(costs, path, cellsize),
                      "length_m": path_length(path, cellsize)})
    return links


def all_pairs_distances(n, links, weights):
    a = np.array([l["a"] - 1 for l in links], dtype=int)
    b = np.array([l["b"] - 1 for l in links], dtype=int)
    graph = csr_matrix((np.asarray(weights, dtype=float), (a, b)), shape=(n, n))
    return dijkstra(graph, directed=False)


def theta_from_median(median_m):
    """Decay of p = exp(-theta * d) such that p = 0.5 at the median dispersal distance."""
    return np.log(2.0) / median_m


def pc_numerator(areas, dist, theta):
    """Sum over all patch pairs (i = j included) of a_i * a_j * p*_ij (Saura & Pascual-Hortal 2007)."""
    return float(areas @ np.exp(-theta * dist) @ areas)


def improved_distances(dist, u, v, d_new):
    """All-pairs distances after the edge u-v gets weight d_new (exact update for a decrease)."""
    via = np.minimum(dist[:, u, None] + d_new + dist[None, v, :],
                     dist[:, v, None] + d_new + dist[None, u, :])
    return np.minimum(dist, via)


def pc_gain(dist, weights, theta, u, v, d_new):
    """Increase of the PC numerator if edge u-v gets weight d_new; weights = outer(areas, areas)."""
    new = improved_distances(dist, u, v, d_new)
    changed = new < dist
    if not changed.any():
        return 0.0
    return float((weights[changed] * (np.exp(-theta * new[changed]) - np.exp(-theta * dist[changed]))).sum())


def prioritize(dist, areas, theta, candidates, min_gain=0.0):
    """Greedy order by marginal PC gain per euro, with lazy re-evaluation of gains.

    candidates: dicts with u, v (0-based patch indices), d_new and cost_eur.
    Returns (index, marginal gain) pairs in priority order; candidates whose
    marginal gain is not above min_gain are dropped.
    """
    weights = np.outer(areas, areas)
    heap = []
    for k, c in enumerate(candidates):
        g = pc_gain(dist, weights, theta, c["u"], c["v"], c["d_new"])
        heapq.heappush(heap, (-g / c["cost_eur"], k, 0, g))
    order, round_ = [], 0
    while heap:
        _, k, stamp, g = heapq.heappop(heap)
        c = candidates[k]
        if stamp != round_:
            g = pc_gain(dist, weights, theta, c["u"], c["v"], c["d_new"])
            heapq.heappush(heap, (-g / c["cost_eur"], k, round_, g))
            continue
        if g <= min_gain:
            continue  # dropped: its gain, evaluated on the current network, is negligible
        dist = improved_distances(dist, c["u"], c["v"], c["d_new"])
        order.append((k, g))
        round_ += 1
    return order
