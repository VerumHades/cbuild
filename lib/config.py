"""Project configuration (cbuild.json) and migration from the old format."""

import json
import os
from pathlib import Path

from .errors import CbuildError

CONFIG_NAME = "cbuild.json"
SCHEMA_VERSION = 2


def config_path(path: Path | str | None = None) -> Path:
    return Path(path or os.getcwd()) / CONFIG_NAME


def load_config(path: Path | str | None = None, registry=None) -> dict:
    path = Path(path or os.getcwd())
    file_path = config_path(path)
    if not file_path.is_file():
        return {}

    try:
        with file_path.open(encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise CbuildError(f"Could not read {file_path}: {exc}") from exc

    if not isinstance(config, dict):
        raise CbuildError(f"Expected a JSON object in {file_path}")

    if _migrate(config, registry):
        save_config(config, path)
    return config


def save_config(config: dict, path: Path | str | None = None) -> None:
    file_path = config_path(path)
    with file_path.open("w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2)
        handle.write("\n")


def _migrate(config: dict, registry) -> bool:
    """v1 stored libraries as a list of names; v2 stores the chosen strategy too."""
    changed = False
    libraries = config.get("libraries", [])

    if isinstance(libraries, list):
        migrated = {}
        for name in libraries:
            if not isinstance(name, str):
                continue
            migrated[name] = {"strategy": _infer_strategy(name, registry)}
        config["libraries"] = migrated
        changed = True
    elif isinstance(libraries, dict):
        migrated = {}
        for name, entry in libraries.items():
            if isinstance(entry, str):
                migrated[name] = {"strategy": entry}
                changed = True
            elif isinstance(entry, dict):
                migrated[name] = entry
            else:
                changed = True
        config["libraries"] = migrated
    else:
        config["libraries"] = {}
        changed = True

    if config.get("schema") != SCHEMA_VERSION:
        config["schema"] = SCHEMA_VERSION
        changed = True

    return changed


def _infer_strategy(name: str, registry) -> str:
    if registry is None:
        return "direct"
    library = registry.get(name)
    if library is None:
        return "direct"
    if "direct" in library.strategies and library.data_dir.is_dir():
        return "direct"
    return library.default_strategy


def library_entry(config: dict, name: str) -> dict:
    """Return the mutable entry for one library, creating it if needed."""
    libraries = config.setdefault("libraries", {})
    entry = libraries.setdefault(name, {})
    if not isinstance(entry, dict):
        entry = {"strategy": entry}
        libraries[name] = entry
    return entry


def tracked_files(entry: dict) -> dict[str, str]:
    files = entry.get("files", {})
    return dict(files) if isinstance(files, dict) else {}
