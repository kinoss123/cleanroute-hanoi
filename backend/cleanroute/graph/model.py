"""In-memory road graph and its on-disk format (.npz + metadata JSON inside)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from ..geo import LocalProjection
from .modes import ALL_MODES, HIGHWAY_CLASSES, Mode

FORMAT_VERSION = 2


@dataclass
class RoadGraph:
    meta: dict
    node_lat: np.ndarray
    node_lon: np.ndarray
    node_osm: np.ndarray
    node_signal: np.ndarray
    edge_u: np.ndarray
    edge_v: np.ndarray
    edge_len: np.ndarray
    edge_way: np.ndarray
    edge_cls: np.ndarray
    edge_name: np.ndarray
    edge_modes: np.ndarray
    edge_time: np.ndarray  # shape (n_modes, E), seconds, inf where not allowed
    edge_twin: np.ndarray
    geom_off: np.ndarray
    geom_lat: np.ndarray
    geom_lon: np.ndarray
    edge_samp_lat: np.ndarray  # (E, 3) points at 25/50/75 % of edge length
    edge_samp_lon: np.ndarray
    r_from_way: np.ndarray
    r_via_node: np.ndarray
    r_to_way: np.ndarray
    r_kind: np.ndarray  # 0 = no_*, 1 = only_*
    r_modes: np.ndarray
    names: list[str]
    node_main: np.ndarray = None  # bitmask: node belongs to largest SCC of mode

    # runtime structures (not persisted)
    _rt: dict = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------------ sizes
    @property
    def n_nodes(self) -> int:
        return int(self.node_lat.shape[0])

    @property
    def n_edges(self) -> int:
        return int(self.edge_u.shape[0])

    # ------------------------------------------------------------- persistence
    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if self.node_main is None:
            self.compute_components()
        meta = dict(self.meta)
        meta["format_version"] = FORMAT_VERSION
        arrays = {k: getattr(self, k) for k in _ARRAY_FIELDS}
        np.savez_compressed(
            path,
            _meta=np.frombuffer(json.dumps(meta).encode(), dtype=np.uint8),
            _names=np.frombuffer(json.dumps(self.names).encode(), dtype=np.uint8),
            **arrays,
        )

    @classmethod
    def load(cls, path: str | Path) -> "RoadGraph":
        with np.load(path, allow_pickle=False) as z:
            meta = json.loads(bytes(z["_meta"]).decode())
            if meta.get("format_version") != FORMAT_VERSION:
                raise ValueError(f"graph format {meta.get('format_version')} != {FORMAT_VERSION}; rebuild the graph")
            names = json.loads(bytes(z["_names"]).decode())
            arrays = {k: z[k] for k in _ARRAY_FIELDS}
        g = cls(meta=meta, names=names, **arrays)
        return g

    # ------------------------------------------------------------- components
    def compute_components(self) -> dict:
        """Mark nodes in the largest strongly connected component per mode."""
        n = self.n_nodes
        main = np.zeros(n, dtype=np.uint8)
        stats = {}
        for mode in ALL_MODES:
            mask = (self.edge_modes & mode.bit) > 0
            u, v = self.edge_u[mask], self.edge_v[mask]
            if len(u) == 0:
                stats[mode.key] = {"components": 0, "largest_nodes": 0, "nodes_with_edges": 0}
                continue
            m = csr_matrix((np.ones(len(u), dtype=np.int8), (u, v)), shape=(n, n))
            ncomp, labels = connected_components(m, directed=True, connection="strong")
            touched = np.zeros(n, dtype=bool)
            touched[u] = True
            touched[v] = True
            counts = np.bincount(labels[touched], minlength=ncomp)
            largest = int(np.argmax(counts))
            in_main = (labels == largest) & touched
            main[in_main] |= mode.bit
            stats[mode.key] = {
                "components": int((counts > 0).sum()),
                "largest_nodes": int(counts[largest]),
                "nodes_with_edges": int(touched.sum()),
            }
        self.node_main = main
        self.meta["components"] = stats
        self._rt.clear()
        return stats

    # ----------------------------------------------------------- runtime prep
    def runtime(self, mode: Mode) -> dict:
        """Python-native adjacency for fast search loops (built lazily, cached)."""
        key = int(mode)
        rt = self._rt.get(key)
        if rt is not None:
            return rt
        if self.node_main is None:
            self.compute_components()
        bit = mode.bit
        ok = ((self.edge_modes & bit) > 0) & ((self.node_main[self.edge_u] & bit) > 0) & ((self.node_main[self.edge_v] & bit) > 0)
        idx = np.nonzero(ok)[0]
        order = idx[np.argsort(self.edge_u[idx], kind="stable")]
        restr: dict[int, list[tuple[int, int, int]]] = {}
        rmask = (self.r_modes & bit) > 0
        for fw, via, tw, kind in zip(self.r_from_way[rmask].tolist(), self.r_via_node[rmask].tolist(),
                                     self.r_to_way[rmask].tolist(), self.r_kind[rmask].tolist()):
            restr.setdefault(via, []).append((fw, tw, kind))
        # CSR arrays for the compiled search kernel
        counts = np.bincount(self.edge_u[order], minlength=self.n_nodes)
        out_off = np.zeros(self.n_nodes + 1, dtype=np.int64)
        np.cumsum(counts, out=out_off[1:])
        r_via = self.r_via_node[rmask].astype(np.int64)
        r_order = np.argsort(r_via, kind="stable")
        r_off = np.zeros(self.n_nodes + 1, dtype=np.int64)
        np.cumsum(np.bincount(r_via, minlength=self.n_nodes), out=r_off[1:])
        main_nodes = np.nonzero((self.node_main & bit) > 0)[0]
        proj = self.projection()
        x, y = proj.xy(self.node_lat[main_nodes], self.node_lon[main_nodes])
        rt = {
            "restr": restr,
            "tree": cKDTree(np.column_stack([x, y])) if len(main_nodes) else None,
            "tree_nodes": main_nodes,
            "out_off": out_off,
            "out_e": order.astype(np.int64),
            "time_np": self.edge_time[key].astype(np.float64),
            "r_off": r_off,
            "r_from": self.r_from_way[rmask][r_order].astype(np.int64),
            "r_to": self.r_to_way[rmask][r_order].astype(np.int64),
            "r_kind": self.r_kind[rmask][r_order].astype(np.int64),
            "max_speed_ms": float(np.max(self.edge_len[idx] / self.edge_time[key][idx])) if len(idx) else 1.0,
        }
        self._rt[key] = rt
        return rt

    def runtime_py(self, mode: Mode) -> dict:
        """runtime() plus Python lists for the pure-Python search and route checks (built on demand)."""
        rt = self.runtime(mode)
        if "out" not in rt:
            out: list[list[int]] = [[] for _ in range(self.n_nodes)]
            off, oe = rt["out_off"], rt["out_e"].tolist()
            for n in range(self.n_nodes):
                a, b = int(off[n]), int(off[n + 1])
                if b > a:
                    out[n] = oe[a:b]
            rt["out"] = out
            rt["time"] = rt["time_np"].tolist()
        return rt

    def shared_py(self) -> dict:
        rt = self._rt.get("shared_py")
        if rt is None:
            rt = self._rt["shared_py"] = {
                "v": self.edge_v.tolist(), "u": self.edge_u.tolist(), "way": self.edge_way.tolist(),
                "twin": self.edge_twin.tolist(), "len": self.edge_len.astype(np.float64).tolist(),
                "lat": self.node_lat.tolist(), "lon": self.node_lon.tolist(),
            }
        return rt

    def shared_runtime(self) -> dict:
        rt = self._rt.get("shared")
        if rt is None:
            rt = {
                "v_np": self.edge_v.astype(np.int64),
                "way_np": self.edge_way.astype(np.int64),
                "twin_np": self.edge_twin.astype(np.int64),
                "lat_np": self.node_lat.astype(np.float64),
                "lon_np": self.node_lon.astype(np.float64),
            }
            self._rt["shared"] = rt
        return rt

    def projection(self) -> LocalProjection:
        return LocalProjection(float(np.mean(self.node_lat)), float(np.mean(self.node_lon)))

    # --------------------------------------------------------------- snapping
    def nearest_node(self, mode: Mode, lat: float, lon: float) -> tuple[int, float]:
        rt = self.runtime(mode)
        if rt["tree"] is None:
            raise LookupError(f"no routable network for mode {mode.key}")
        x, y = self.projection().xy(lat, lon)
        dist, i = rt["tree"].query([x, y])
        return int(rt["tree_nodes"][i]), float(dist)

    # --------------------------------------------------------------- geometry
    def edge_geometry(self, e: int) -> list[list[float]]:
        a, b = int(self.geom_off[e]), int(self.geom_off[e + 1])
        return [[round(float(la), 6), round(float(lo), 6)] for la, lo in zip(self.geom_lat[a:b], self.geom_lon[a:b])]

    def path_geometry(self, edges: list[int]) -> list[list[float]]:
        pts: list[list[float]] = []
        for e in edges:
            g = self.edge_geometry(e)
            pts.extend(g if not pts else g[1:])
        return pts

    def edge_name_str(self, e: int) -> str | None:
        i = int(self.edge_name[e])
        return self.names[i] if i >= 0 else None

    def highway(self, e: int) -> str:
        return HIGHWAY_CLASSES[int(self.edge_cls[e])]


_ARRAY_FIELDS = (
    "node_lat", "node_lon", "node_osm", "node_signal",
    "edge_u", "edge_v", "edge_len", "edge_way", "edge_cls", "edge_name", "edge_modes", "edge_time", "edge_twin",
    "geom_off", "geom_lat", "geom_lon", "edge_samp_lat", "edge_samp_lon",
    "r_from_way", "r_via_node", "r_to_way", "r_kind", "r_modes", "node_main",
)
