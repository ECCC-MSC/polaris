"""Open one GDPS cycle, derive humidex, and regrid onto a 0.5° globe grid."""

from __future__ import annotations

import hashlib
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr

from backend.colorize import colorize, normalize_cmap, north_up

FST_FILL = 1.0e30
LEAD_RE = re.compile(r"^(?P<cycle>\d{10})_(?P<lead>\d{3})$")
DLON = 0.5
DLAT = 0.5
HEADER = struct.Struct("<4sHHHHiffffffII32s")
assert HEADER.size == 80

FIELDS: dict[str, dict[str, Any]] = {
    "TT": {
        "label": "2 m temperature",
        "units": "°C",
        "derived": False,
        "formula": "GDPS surface / near-surface air temperature (TT)",
        "cmap": "TT",
    },
    "TD": {
        "label": "2 m dewpoint",
        "units": "°C",
        "derived": False,
        "formula": "GDPS dewpoint (TD)",
        "cmap": "TD",
    },
    "UV": {
        "label": "10 m wind speed",
        "units": "kn",
        "derived": True,
        "formula": "WindModulus: hypot(UU, VV), knots",
        "cmap": "UV",
    },
    "HMX": {
        "label": "Humidex",
        "units": "°C",
        "derived": True,
        "formula": "Humidex: max(TT + 0.55555*(e_s(TD) - 10), TT)",
        "cmap": "HMX",
    },
}


def pres_dir() -> Path:
    env = os.environ.get("GDPS_FST_DIR", "").strip()
    if env:
        path = Path(env)
        if not path.is_dir():
            raise FileNotFoundError(f"GDPS_FST_DIR is not a directory: {path}")
        return path
    from boreal.io.site_config import join

    root = join("ops_suites_root")
    if root is None:
        raise FileNotFoundError(
            "Set GDPS_FST_DIR or ops_suites_root (CMC_OPS_SUITES_ROOT / site.local.yaml)"
        )
    found = sorted(p for p in root.glob("gdps_*/g1/gridpt.usr/prog/pres") if p.is_dir())
    if not found:
        raise FileNotFoundError(f"No gdps_*/g1/gridpt.usr/prog/pres under {root}")
    return found[-1]


def _leads(directory: Path) -> tuple[str, list[int], list[Path]]:
    grouped: dict[str, list[tuple[int, Path]]] = {}
    for path in directory.iterdir():
        if not path.is_file():
            continue
        match = LEAD_RE.match(path.name)
        if match is None:
            continue
        grouped.setdefault(match.group("cycle"), []).append((int(match.group("lead")), path))
    if not grouped:
        raise FileNotFoundError(f"No GDPS lead files (YYYYMMDDHH_HHH) in {directory}")
    cycle = max(grouped)
    pairs = sorted(grouped[cycle], key=lambda item: item[0])
    return cycle, [lead for lead, _ in pairs], [path for _, path in pairs]


def _nomvars(path: Path) -> set[str]:
    from boreal.io import scan

    return {str(row.get("nomvar", "")).strip() for row in scan(str(path), decode="none").rows}


def _missing_from_exc(exc: BaseException) -> list[str] | None:
    text = str(exc)
    marker = "requested vars not found in file(s):"
    if marker not in text:
        return None
    tail = text.split(marker, 1)[1].strip()
    try:
        import ast

        parsed = ast.literal_eval(tail.splitlines()[0])
    except (SyntaxError, ValueError):
        return None
    if isinstance(parsed, list):
        return [str(v) for v in parsed]
    return None


def _open_vars(path: Path, wanted: list[str]) -> list[xr.Dataset]:
    from boreal.io import open_fst

    remaining = list(wanted)
    last: BaseException | None = None
    while remaining:
        try:
            return list(open_fst([str(path)], vars=remaining, chunks="record"))
        except Exception as exc:
            last = exc
            missing = _missing_from_exc(exc)
            if missing:
                remaining = [name for name in remaining if name not in missing]
                continue
            if "VV" in remaining or "UU" in remaining:
                remaining = [name for name in remaining if name not in ("UU", "VV")]
                continue
            if "TD" in remaining:
                remaining = [name for name in remaining if name != "TD"]
                continue
            raise
    if last is not None:
        raise last
    raise FileNotFoundError(f"No requested fields in {path}")


def _mask(values: np.ndarray) -> np.ndarray:
    out = np.asarray(values, dtype=np.float32)
    bad = ~np.isfinite(out) | (np.abs(out) >= FST_FILL * 0.1)
    if bad.any():
        out = out.copy()
        out[bad] = np.nan
    return out


def _find_var(ds: xr.Dataset, nomvar: str) -> str | None:
    if nomvar in ds.data_vars:
        return nomvar
    for name, da in ds.data_vars.items():
        code = str(da.attrs.get("fst_nomvar") or da.attrs.get("nomvar") or name).strip().upper()
        if code == nomvar:
            return name
    return None


def _to_2d(da: xr.DataArray) -> xr.DataArray:
    out = da
    guard = 0
    while out.ndim > 2 and guard < 8:
        guard += 1
        dropped = False
        for dim in list(out.dims):
            if int(out.sizes[dim]) == 1:
                out = out.isel({dim: 0}, drop=True)
                dropped = True
                break
        if dropped:
            continue
        vdims = [d for d in out.dims if d == "vertical" or str(d).startswith("vertical")]
        if vdims:
            out = out.isel({vdims[0]: 0}, drop=True)
            continue
        dim = next(d for d in out.dims if d not in ("y", "x", "lat", "lon", "rlat", "rlon"))
        out = out.isel({dim: 0}, drop=True)
    return out


def _celsius(da: xr.DataArray) -> xr.DataArray:
    unit = str(da.attrs.get("units") or "").lower()
    if unit in {"k", "kelvin"} or "kelvin" in unit:
        return da.astype(np.float32) - np.float32(273.15)
    return da


class GDPSStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._native: dict[int, list[xr.Dataset]] = {}
        self._grids: dict[tuple[int, str], np.ndarray] = {}
        self._rg: Any = None
        self._root: Path | None = None
        self._family: list[dict[str, Any]] | None = None
        self._epoch = 0
        self._weights = Path(os.environ.get("POLARIS_WEIGHTS", ".cache/polaris/gdps_0p5.parquet"))

    def epoch(self) -> int:
        return self._epoch

    def directory(self) -> Path:
        if self._root is not None:
            return self._root
        return pres_dir()

    def use_directory(self, directory: Path, variables: list[dict[str, Any]]) -> dict[str, Any]:
        directory = Path(directory)
        if not directory.is_dir():
            raise FileNotFoundError(f"not a directory: {directory}")
        with self._lock:
            self._root = directory
            self._family = list(variables)
            self._native.clear()
            self._grids.clear()
            self._rg = None
            self._epoch += 1
            digest = hashlib.sha1(str(directory.resolve()).encode()).hexdigest()[:16]
            cache = os.environ.get("POLARIS_WEIGHTS_DIR")
            if cache:
                weights_dir = Path(cache)
            elif os.environ.get("POLARIS_WEIGHTS"):
                weights_dir = Path(os.environ["POLARIS_WEIGHTS"]).parent
            else:
                weights_dir = Path(".cache/polaris")
            self._weights = weights_dir / f"{digest}.parquet"
        return self.describe()

    def _variables(self, present: set[str]) -> dict[str, Any]:
        variables: dict[str, Any] = {}
        if self._family:
            for entry in self._family:
                nom = str(entry.get("nomvar") or "").strip()
                if not nom:
                    continue
                if present and nom not in present:
                    continue
                variables[nom] = {
                    "label": str(entry.get("long_name") or nom),
                    "units": str(entry.get("units") or ""),
                    "derived": False,
                    "formula": str(entry.get("long_name") or nom),
                }
        else:
            for key, spec in FIELDS.items():
                if key in ("HMX", "UV") or key not in present:
                    continue
                variables[key] = {k: spec[k] for k in ("label", "units", "derived", "formula")}
        if "TT" in present and ("TD" in present or "HMX" in present):
            variables["HMX"] = {k: FIELDS["HMX"][k] for k in ("label", "units", "derived", "formula")}
        if "UU" in present and "VV" in present:
            variables["UV"] = {k: FIELDS["UV"][k] for k in ("label", "units", "derived", "formula")}
        if not variables and "TT" in FIELDS:
            variables["TT"] = {k: FIELDS["TT"][k] for k in ("label", "units", "derived", "formula")}
        return variables

    def describe(self) -> dict[str, Any]:
        directory = self.directory()
        cycle, leads, paths = _leads(directory)
        present = _nomvars(paths[0])
        diag = directory.parent / "diag" / paths[0].name
        if diag.is_file():
            present |= _nomvars(diag)
        if self._family:
            present |= {str(entry.get("nomvar") or "") for entry in self._family}
        return {
            "model": "GDPS",
            "cycle": cycle,
            "pres_dir": str(directory),
            "fhours": leads,
            "grid": "0.5° global lat/lon",
            "colormaps": ["gray", "bwr", "jet"],
            "variables": self._variables(present),
        }

    def _lead_path(self, fhour: int) -> tuple[int, Path]:
        directory = self.directory()
        _cycle, leads, paths = _leads(directory)
        if fhour in leads:
            return fhour, paths[leads.index(fhour)]
        return leads[0], paths[0]

    def _datasets(self, fhour: int) -> tuple[int, list[xr.Dataset]]:
        lead, path = self._lead_path(fhour)
        cached = self._native.get(lead)
        if cached is not None:
            return lead, cached
        if self._family:
            from boreal.io import open_fst

            datasets = list(
                open_fst(
                    str(path),
                    decode_metadata=True,
                    open_data_mapping=True,
                    chunks="record",
                    engine="mojo",
                    cell_measures=False,
                    apply_masks=False,
                    group5005=False,
                )
                or []
            )
        else:
            wanted = ["TT", "TD", "UU", "VV"]
            datasets = _open_vars(path, wanted)
        have = set()
        for ds in datasets:
            for name in ds.data_vars:
                code = str(ds[name].attrs.get("fst_nomvar") or name).strip().upper()
                have.add(code)
        if "TD" not in have and path.parent.name != "diag":
            diag = path.parent.parent / "diag" / path.name
            if diag.is_file():
                try:
                    datasets.extend(_open_vars(diag, ["TD", "TT"]))
                except Exception:
                    pass
        self._native[lead] = datasets
        return lead, datasets

    def _dataset_with(self, datasets: list[xr.Dataset], *nomvars: str) -> xr.Dataset:
        for ds in datasets:
            if all(_find_var(ds, nom) is not None for nom in nomvars):
                return ds
        raise KeyError(f"GDPS file has no {', '.join(nomvars)}")

    def _native_field(self, datasets: list[xr.Dataset], variable: str) -> tuple[xr.DataArray, xr.Dataset]:
        if variable == "HMX":
            from boreal.postproc.spooki import Humidex

            try:
                grid_ds = self._dataset_with(datasets, "TT", "TD")
            except KeyError:
                grid_ds = self._dataset_with(datasets, "HMX")
            out = Humidex.from_sources(datasets).compute()
            name = _find_var(out, "HMX")
            if name is None:
                raise KeyError("Humidex did not return HMX")
            return _to_2d(out[name]), grid_ds
        if variable == "UV":
            from boreal.postproc.spooki import WindModulus

            ds = self._dataset_with(datasets, "UU", "VV")
            out = WindModulus.from_sources([ds]).compute()
            name = _find_var(out, "UV")
            if name is None:
                raise KeyError("WindModulus did not return UV")
            return _to_2d(out[name]), ds
        ds = self._dataset_with(datasets, variable)
        name = _find_var(ds, variable)
        assert name is not None
        da = _to_2d(ds[name])
        if variable in ("TT", "TD", "HMX"):
            da = _celsius(da)
        return da, ds

    def _regridder(self, grid_ds: xr.Dataset) -> Any:
        if self._rg is not None:
            return self._rg
        import aether
        from aether import Regridder, grids

        dst = grids.global_latlon(dlon=DLON, dlat=DLAT)
        src = grid_ds
        if hasattr(aether, "weights_store"):
            store = aether.weights_store.WeightsStore.from_config(cache_override=self._weights.parent)
            self._rg = Regridder(
                src,
                dst,
                method="bilinear",
                extrap="undef",
                weights_db=store,
            )
            return self._rg

        self._weights.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self._weights.is_file():
                self._rg = Regridder(
                    src,
                    dst,
                    method="bilinear",
                    extrap="undef",
                    filename=self._weights,
                    reuse_weights=True,
                )
                return self._rg
        except Exception:
            self._rg = None
        self._rg = Regridder(
            src,
            dst,
            method="bilinear",
            extrap="undef",
            filename=self._weights,
            reuse_weights=False,
        )
        return self._rg

    def latlon(self, fhour: int, variable: str) -> tuple[int, np.ndarray]:
        if variable not in FIELDS and not (self._family and any(entry.get("nomvar") == variable for entry in self._family)):
            raise KeyError(f"Unknown field {variable}")
        with self._lock:
            lead, datasets = self._datasets(fhour)
            key = (lead, variable)
            cached = self._grids.get(key)
            if cached is not None:
                return lead, cached
            native, grid_ds = self._native_field(datasets, variable)
            remapped = self._regridder(grid_ds)(native)
            grid = _mask(np.asarray(remapped.values, dtype=np.float32))
            if grid.ndim != 2:
                grid = np.squeeze(grid)
            self._grids[key] = grid
            return lead, grid

    def packet(
        self,
        variable: str,
        fhour: int,
        slot: int,
        include_float: bool,
        cmap: str = "jet",
    ) -> bytes:
        t0 = time.perf_counter()
        lead, grid = self.latlon(fhour, variable)
        spec = FIELDS.get(variable) or {"units": "", "label": variable}
        if self._family:
            for entry in self._family:
                if entry.get("nomvar") == variable:
                    spec = {"units": entry.get("units") or "", "label": entry.get("long_name") or variable}
                    break
        rgba, vmin, vmax = colorize(grid, normalize_cmap(cmap))
        finite = np.isfinite(grid)
        if finite.any():
            lat = -90.0 + DLAT * np.arange(grid.shape[0], dtype=np.float64)
            weights = np.cos(np.deg2rad(lat))[:, None]
            w = np.where(finite, weights, 0.0)
            g_min = float(np.nanmin(grid))
            g_max = float(np.nanmax(grid))
            g_mean = float(np.sum(np.where(finite, grid, 0.0) * w) / np.sum(w))
        else:
            g_min = g_max = g_mean = float("nan")
        north = north_up(grid) if include_float else None
        rgba_bytes = np.ascontiguousarray(rgba).tobytes()
        f32_bytes = np.ascontiguousarray(north, dtype="<f4").tobytes() if north is not None else b""
        tag = f"GDPS:{variable}:{spec['units']}".encode("utf-8")[:32].ljust(32, b"\x00")
        height, width = rgba.shape[0], rgba.shape[1]
        header = HEADER.pack(
            b"MGLB",
            1,
            int(slot) & 0xFFFF,
            int(width) & 0xFFFF,
            int(height) & 0xFFFF,
            int(lead),
            float(vmin),
            float(vmax),
            float(g_min),
            float(g_max),
            float(g_mean),
            float((time.perf_counter() - t0) * 1000.0),
            len(rgba_bytes),
            len(f32_bytes),
            tag,
        )
        return header + rgba_bytes + f32_bytes

    def warm(self, variables: list[str], fhours: list[int], epoch: int) -> None:
        for fhour in fhours:
            if self._epoch != epoch:
                return
            for variable in variables:
                if self._epoch != epoch:
                    return
                try:
                    self.latlon(int(fhour), str(variable))
                except Exception:
                    continue


STORE = GDPSStore()
