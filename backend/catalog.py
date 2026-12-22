"""Browse operational FST products the same way mogc-api peeks families."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import yaml

from backend.site_config import get as site_get

_META_VARS = {"areacell", "rotated_pole", "crs", "crs_latlon", "polar_stereo", "!!", "P0"}
_META_NOMVARS = {"!!", "P0", "^^", ">>"}
_COMMENT_N = re.compile(r"\s+#\s*n=\d+\s*$")
_STYLE_BLOCK = re.compile(r"<style\b[^>]*>.*?</style>", re.IGNORECASE | re.DOTALL)
_XR_VAR_DATA = re.compile(
    r"<div class=['\"]xr-var-data['\"]>.*?</div>",
    re.IGNORECASE | re.DOTALL,
)
_PATTERNS_NAME = "fst_path_patterns.yaml"

_lock = threading.RLock()
_yaml_cache: tuple[float, dict[str, Any]] | None = None
_samples_cache: dict[str, tuple[float, list[str]]] = {}
_SAMPLES_TTL_S = 120.0


def patterns_path() -> Path:
    raw = os.environ.get("MOGC_FST_PATTERNS")
    if raw:
        return Path(raw)
    root = site_get("classifier_root")
    if root:
        return Path(root) / _PATTERNS_NAME
    raise RuntimeError(
        "Set MOGC_FST_PATTERNS or CMC_CLASSIFIER_ROOT / classifier_root "
        "(site.local.yaml) to the fst path-patterns YAML"
    )


def _strip_n_comment(text: str) -> str:
    return _COMMENT_N.sub("", text).strip()


def load_patterns() -> dict[str, Any]:
    global _yaml_cache
    path = patterns_path()
    mtime = path.stat().st_mtime if path.is_file() else 0.0
    with _lock:
        if _yaml_cache is not None and _yaml_cache[0] == mtime:
            return _yaml_cache[1]
        data: dict[str, Any] = {}
        if path.is_file():
            data = yaml.safe_load(path.read_text()) or {}
        _yaml_cache = (mtime, data)
        return data


def list_suites() -> list[dict[str, Any]]:
    data = load_patterns()
    out: list[dict[str, Any]] = []
    for suite_id, body in data.items():
        if not isinstance(body, dict):
            continue
        groups = body.get("specifications_by_file_group") or {}
        n_products = sum(1 for group in groups.values() if isinstance(group, dict) and group.get("paths"))
        if n_products == 0 and not (body.get("patterns_summary") or []):
            continue
        out.append({"id": suite_id, "comment": body.get("comment") or "", "n_products": n_products})
    out.sort(key=lambda item: item["id"])
    return out


def _product_dirs(paths: list[str], *, check_exists: bool) -> list[Path]:
    dirs: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        parent = Path(raw).parent
        key = str(parent)
        if "{" in key or "}" in key or key in seen:
            continue
        seen.add(key)
        if check_exists and not parent.is_dir():
            continue
        dirs.append(parent)
    return dirs


def _spread_names(names: list[str], limit: int) -> list[str]:
    names = sorted(names)
    if len(names) <= limit:
        return names
    step = max(1, len(names) // limit)
    picked = names[::step][:limit]
    if names[-1] not in picked:
        picked[-1] = names[-1]
    return picked


def _live_samples(dirs: list[Path], *, limit: int = 48) -> list[str]:
    cache_key = "|".join(str(d) for d in dirs) + f"|{limit}"
    now = time.monotonic()
    with _lock:
        hit = _samples_cache.get(cache_key)
        if hit is not None and (now - hit[0]) < _SAMPLES_TTL_S:
            return list(hit[1])
    by_run: dict[str, list[str]] = {}
    other: list[str] = []
    for directory in dirs:
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    prefix = name.split("_", 1)[0]
                    if len(prefix) >= 10 and prefix[:10].isdigit():
                        by_run.setdefault(prefix[:10], []).append(name)
                    else:
                        other.append(name)
        except OSError:
            continue
    if by_run:
        picked = _spread_names(by_run[max(by_run)], limit)
    elif other:
        picked = _spread_names(other, limit)
    else:
        picked = []
    with _lock:
        _samples_cache[cache_key] = (time.monotonic(), list(picked))
    return picked


def list_products(suite: str) -> list[dict[str, Any]]:
    body = load_patterns().get(suite)
    if not isinstance(body, dict):
        raise KeyError(f"unknown suite={suite!r}")
    groups = body.get("specifications_by_file_group") or {}
    out: list[dict[str, Any]] = []
    for product_id, spec in groups.items():
        if not isinstance(spec, dict):
            continue
        paths = [_strip_n_comment(p) for p in (spec.get("paths") or [])]
        if not paths:
            continue
        out.append({"id": product_id, "paths": paths, "yaml_sample_count": len(spec.get("samples") or [])})
    out.sort(key=lambda item: item["id"])
    return out


def _product(suite: str, product: str) -> dict[str, Any]:
    for item in list_products(suite):
        if item["id"] == product:
            return item
    raise KeyError(f"unknown product={product!r} in suite={suite!r}")


def list_samples(suite: str, product: str) -> dict[str, Any]:
    rec = _product(suite, product)
    body = load_patterns().get(suite) or {}
    spec = (body.get("specifications_by_file_group") or {}).get(product) or {}
    yaml_samples = list(spec.get("samples") or []) if isinstance(spec, dict) else []
    dirs = _product_dirs(rec["paths"], check_exists=True)
    live = _live_samples(dirs)
    samples = live or yaml_samples
    return {
        "suite": suite,
        "product": product,
        "dirs": [str(d) for d in dirs],
        "samples": samples,
        "samples_source": "live" if live else ("yaml" if yaml_samples else "none"),
    }


def resolve_sample(suite: str, product: str, sample: str) -> Path:
    rec = _product(suite, product)
    sample = Path(sample).name
    dirs = _product_dirs(rec["paths"], check_exists=True)
    for directory in dirs:
        cand = directory / sample
        if cand.is_file():
            return cand.resolve()
    for tmpl in rec["paths"]:
        parent = Path(_strip_n_comment(tmpl)).parent
        run = sample.split("_")[0] if "_" in sample else ""
        rendered = str(parent)
        if run and len(run) >= 10:
            rendered = rendered.replace("{YYYYMMDDZZ}", run[:10])
        cand = Path(rendered) / sample
        if cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(f"sample {sample!r} not found")


def _nomvar_of(da: Any, name: str) -> str:
    attrs = getattr(da, "attrs", {}) or {}
    for key in ("fst_nomvar", "nomvar"):
        val = attrs.get(key)
        if val:
            return str(val).strip()
    return str(name).split("_", 1)[0]


def _is_meta(name: str, da: Any) -> bool:
    if name in _META_VARS:
        return True
    nom = _nomvar_of(da, name)
    return nom in _META_NOMVARS or nom in _META_VARS


def _entries(ds: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for name, da in ds.data_vars.items():
        if _is_meta(str(name), da) or getattr(da, "ndim", 0) < 2:
            continue
        attrs = getattr(da, "attrs", {}) or {}
        out.append({
            "name": str(name),
            "nomvar": _nomvar_of(da, str(name)),
            "long_name": str(attrs.get("long_name") or attrs.get("description") or name),
            "units": str(attrs.get("units") or ""),
        })
    return out


def _sanitize_xr_html(html: str) -> str:
    html = _STYLE_BLOCK.sub("", html)
    html = _XR_VAR_DATA.sub("<div class='xr-var-data'></div>", html)
    return html


def peek_families(path: str | Path) -> list[dict[str, Any]]:
    from boreal.io import open_fst

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(str(path))
    datasets = open_fst(
        str(path),
        decode_metadata=True,
        open_data_mapping=True,
        chunks="record",
        engine="mojo",
        cell_measures=False,
        apply_masks=False,
        group5005=False,
    )
    cards: list[dict[str, Any]] = []
    for index, ds in enumerate(datasets or []):
        entries = _entries(ds)
        nomvars = [entry["nomvar"] for entry in entries]
        vctype = str(ds.attrs.get("vctype", ds.attrs.get("vertical_type", "")) or "")
        try:
            html = _sanitize_xr_html(ds._repr_html_())
        except Exception:
            html = f"<pre>{ds!r}</pre>"
        cards.append({
            "index": index,
            "fingerprint": vctype + "|" + ",".join(sorted(set(nomvars))),
            "vctype": vctype,
            "dims": {str(k): int(v) for k, v in dict(ds.sizes).items()},
            "vars": nomvars,
            "var_meta": entries,
            "html": html,
            "default_nomvar": next((n for n in nomvars if n.upper() == "TT"), nomvars[0] if nomvars else None),
        })
    return cards
