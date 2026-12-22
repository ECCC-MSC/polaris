"""Optional site roots from the environment or gitignored site.local.yaml.

There is no absolute default. Callers skip or raise when a key is unset.
"""
from __future__ import annotations

import os
from pathlib import Path

_ENV = {
    "pixi_ssm": "PIXI_SSM",
    "conda_channel": "CMC_CONDA_CHANNEL",
    "ops_suites_root": "CMC_OPS_SUITES_ROOT",
    "classifier_root": "CMC_CLASSIFIER_ROOT",
    "gdps_fst_dir": "GDPS_FST_DIR",
}

_CACHE: dict | None = None


def _parse(text: str) -> dict:
    out: dict = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip().strip('"').strip("'")
        if value in ("", "null", "~", "None"):
            out[key.strip()] = None
        else:
            out[key.strip()] = value
    return out


def _yaml_file() -> Path | None:
    seen: set[Path] = set()
    seeds = [Path.cwd(), *Path.cwd().parents, *Path(__file__).resolve().parents]
    for cand in seeds:
        if cand in seen:
            continue
        seen.add(cand)
        path = cand / "site.local.yaml"
        if path.is_file():
            return path
    return None


def load() -> dict:
    """Return site keys. Environment variables override the yaml file."""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    data: dict = {}
    found = _yaml_file()
    if found is not None:
        data.update(_parse(found.read_text()))
    for key, env in _ENV.items():
        if os.environ.get(env):
            data[key] = os.environ[env]
    _CACHE = data
    return data


def get(key: str) -> str | None:
    value = load().get(key)
    if value in (None, "", "null"):
        return None
    return str(value)


def join(key: str, *parts: str) -> Path | None:
    root = get(key)
    if not root:
        return None
    return Path(root).joinpath(*parts)
