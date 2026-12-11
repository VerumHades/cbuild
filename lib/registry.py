"""Declarative library registry.

A library entry describes *how* it can be integrated, not a pile of loose
CMake snippets.  Each library offers one or more of three strategies:

``direct``
    Copy cached headers / sources from ``libraries/<name>`` into ``external/``.
``fetch``
    Emit a ``FetchContent`` block into the generated CMakeLists.txt.
``local``
    Find an already installed (or freshly installed) package via find_package.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import CbuildError

STRATEGIES = ("direct", "fetch", "local")

STRATEGY_LABELS = {
    "direct": "direct - copy cached source/headers into external/",
    "fetch": "fetch  - add a FetchContent block to CMakeLists.txt",
    "local": "local  - reference an installed package via find_package()",
}


@dataclass(frozen=True)
class Strategy:
    name: str
    raw: dict[str, Any]

    @property
    def description(self) -> str:
        return self.raw.get("description", STRATEGY_LABELS.get(self.name, self.name))

    @property
    def copy_dirs(self) -> list[str]:
        return list(self.raw.get("copy", []))

    @property
    def repository(self) -> str:
        return self.raw.get("repository", "")

    @property
    def url(self) -> str:
        return self.raw.get("url", "")

    @property
    def tag(self) -> str:
        return self.raw.get("tag", "")

    @property
    def options(self) -> dict[str, str]:
        return dict(self.raw.get("options", {}))

    @property
    def has_custom_cmake(self) -> bool:
        return "cmake" in self.raw

    @property
    def links(self) -> list[str]:
        return list(self.raw.get("links", []))

    def lines(self, key: str) -> list[str]:
        return list(self.raw.get(key, []))

    @property
    def packages(self) -> dict[str, list[str]]:
        return {system: list(specs) for system, specs in self.raw.get("packages", {}).items()}

    @property
    def note(self) -> str:
        return self.raw.get("note", "")

    @property
    def supports_components(self) -> bool:
        return bool(self.raw.get("components", False))

    @property
    def component_prefix(self) -> str:
        return self.raw.get("component_prefix", "")


@dataclass(frozen=True)
class Library:
    name: str
    description: str
    homepage: str
    strategies: dict[str, Strategy]
    default_strategy: str
    requires: tuple[str, ...]
    has_main_templates: bool
    data_dir: Path

    @property
    def available_strategies(self) -> list[str]:
        return [name for name in STRATEGIES if name in self.strategies]

    def strategy(self, name: str) -> Strategy:
        if name not in self.strategies:
            raise CbuildError(
                f"'{name}' is not available for {self.name} "
                f"(available: {', '.join(self.available_strategies)})"
            )
        return self.strategies[name]


class Registry:
    def __init__(self, libraries: dict[str, Library], script_dir: Path):
        self.libraries = libraries
        self.script_dir = Path(script_dir)

    @classmethod
    def load(cls, script_dir: Path | str, project_root: Path | str | None = None) -> "Registry":
        script_dir = Path(script_dir)
        config_path = script_dir / "libraries.json"
        if not config_path.is_file():
            raise CbuildError(f"Library registry not found: {config_path}")

        data = _read_json(config_path)
        base_dir = script_dir / data.get("library_dir", "libraries")
        libraries = _parse_libraries(data, base_dir, str(config_path))

        if project_root is not None:
            local_path = Path(project_root) / "cbuild.libraries.json"
            if local_path.is_file():
                extra = _read_json(local_path)
                extra_base = Path(project_root) / extra.get("library_dir", "cbuild_libraries")
                for name, library in _parse_libraries(extra, extra_base, str(local_path)).items():
                    if name in libraries:
                        raise CbuildError(
                            f"{name} is defined twice (built-in registry and {local_path})"
                        )
                    libraries[name] = library

        return cls(libraries, script_dir)

    def get(self, name: str) -> Library | None:
        return self.libraries.get(name)

    def require(self, name: str) -> Library:
        library = self.get(name)
        if library is None:
            raise CbuildError(f"Unknown library: {name} (see `cbuild list`)")
        return library

    def names(self) -> list[str]:
        return sorted(self.libraries, key=str.casefold)

    def __iter__(self):
        return iter(self.names())

    def __contains__(self, name: str) -> bool:
        return name in self.libraries


def _read_json(path: Path) -> dict:
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise CbuildError(f"Could not read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CbuildError(f"Expected a JSON object in {path}")
    return data


def _parse_libraries(data: dict, base_dir: Path, source: str) -> dict[str, Library]:
    entries = data.get("libraries", {})
    if not isinstance(entries, dict):
        raise CbuildError(f"'libraries' must be an object in {source}")

    libraries: dict[str, Library] = {}
    for name, entry in entries.items():
        libraries[name] = _parse_library(name, entry, base_dir, source)
    return libraries


def _parse_library(name: str, entry: Any, base_dir: Path, source: str) -> Library:
    if not isinstance(entry, dict):
        raise CbuildError(f"Library '{name}' in {source} must be an object")

    raw_strategies = entry.get("strategies", {})
    if not isinstance(raw_strategies, dict) or not raw_strategies:
        raise CbuildError(f"Library '{name}' in {source} needs at least one strategy")

    strategies: dict[str, Strategy] = {}
    for strategy_name, raw in raw_strategies.items():
        if strategy_name not in STRATEGIES:
            raise CbuildError(
                f"Unknown strategy '{strategy_name}' for {name} in {source} "
                f"(expected one of {', '.join(STRATEGIES)})"
            )
        _check_fields(raw, name, strategy_name, source)
        strategies[strategy_name] = Strategy(strategy_name, raw)

    default = entry.get("default_strategy")
    if default is None:
        default = next(s for s in STRATEGIES if s in strategies)
    if default not in strategies:
        raise CbuildError(f"Invalid default strategy '{default}' for {name} in {source}")

    requires = entry.get("requires", [])
    if not isinstance(requires, list) or not all(isinstance(item, str) for item in requires):
        raise CbuildError(f"'requires' for {name} in {source} must be a list of names")

    return Library(
        name=name,
        description=entry.get("description", ""),
        homepage=entry.get("homepage", ""),
        strategies=strategies,
        default_strategy=default,
        requires=tuple(requires),
        has_main_templates=bool(entry.get("main_templates", False)),
        data_dir=base_dir / name,
    )


_LIST_FIELDS = ("copy", "links", "after", "post_target", "cmake", "find")
_DICT_FIELDS = ("options", "packages")


def _check_fields(raw: Any, name: str, strategy: str, source: str) -> None:
    if not isinstance(raw, dict):
        raise CbuildError(f"Strategy '{strategy}' of {name} in {source} must be an object")

    for field in _LIST_FIELDS:
        value = raw.get(field, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise CbuildError(f"'{field}' for {name}/{strategy} in {source} must be a list of strings")

    for field in _DICT_FIELDS:
        value = raw.get(field, {})
        if not isinstance(value, dict):
            raise CbuildError(f"'{field}' for {name}/{strategy} in {source} must be an object")

    packages = raw.get("packages", {})
    for system, specs in packages.items():
        if not isinstance(specs, list) or not all(isinstance(item, str) for item in specs):
            raise CbuildError(
                f"'packages.{system}' for {name}/{strategy} in {source} must be a list "
                "of 'manager:package' strings"
            )

    for field in ("repository", "url", "tag", "description", "note", "component_prefix"):
        if field in raw and not isinstance(raw[field], str):
            raise CbuildError(f"'{field}' for {name}/{strategy} in {source} must be a string")

    if "components" in raw and not isinstance(raw["components"], bool):
        raise CbuildError(f"'components' for {name}/{strategy} in {source} must be a boolean")
