"""Add, remove and switch library integrations for a project."""

import hashlib
import os
import platform
import shutil
import subprocess
from pathlib import Path

from . import cmakegen, prompts
from .config import library_entry, load_config, save_config, tracked_files
from .errors import CbuildError
from .registry import Library, Registry, Strategy

_SYSTEM = {
    "Linux": "linux",
    "Darwin": "darwin",
    "Windows": "windows",
}


def current_system() -> str:
    return _SYSTEM.get(platform.system(), platform.system().lower())


def add_libraries(
    names: list[str],
    root: Path | str,
    registry: Registry,
    *,
    strategy: str | None = None,
    tag: str | None = None,
    install: bool | None = None,
    yes: bool = False,
) -> None:
    root = Path(root)
    if not names:
        if yes:
            raise CbuildError("Pass at least one library name, or run `cbuild add` interactively")
        names = prompts.checkbox("Select libraries to add:", registry.names())

    if strategy is not None:
        for name in names:
            library = registry.require(name)
            if strategy not in library.available_strategies:
                raise CbuildError(
                    f"Strategy '{strategy}' is not available for {name} "
                    f"(available: {', '.join(library.available_strategies)})"
                )

    config = load_config(root, registry)
    queue = list(names)
    processed: set[str] = set()

    while queue:
        name = queue.pop(0)
        if name in processed:
            continue
        processed.add(name)

        library = registry.require(name)
        if name in config.get("libraries", {}):
            print(f"{name} is already added (use `cbuild switch {name}` to change it)")
            continue

        chosen = choose_strategy(library, strategy)
        strategy_obj = library.strategy(chosen)
        chosen_tag = choose_tag(name, strategy_obj, tag, yes)

        entry = library_entry(config, name)
        entry["strategy"] = chosen
        try:
            apply_strategy(library, strategy_obj, config, root, entry, chosen_tag, install)
            _maybe_main_template(library, root, entry, yes)
        except Exception:
            _undo_strategy(strategy_obj, root, entry)
            config["libraries"].pop(name, None)
            raise
        print(f"Added {name} ({chosen})")

        for required in library.requires:
            if required in config.get("libraries", {}) or required in queue:
                continue
            if registry.get(required) is None:
                print(f"Warning: {name} requires unknown library '{required}'")
                continue
            if yes or prompts.confirm(f"{name} requires {required}. Add it too?", default=True):
                queue.append(required)
            else:
                print(f"Skipping {required}; {name} may not work without it")

    cmakegen.write(root, config, registry)
    print("Regenerated CMakeLists.txt")


def remove_libraries(
    names: list[str],
    root: Path | str,
    registry: Registry,
    *,
    yes: bool = False,
) -> None:
    root = Path(root)
    config = load_config(root, registry)
    installed = list(config.get("libraries", {}))

    if not names:
        if not installed:
            print("No libraries added yet.")
            return
        if yes:
            raise CbuildError("Pass at least one library name, or run `cbuild remove` interactively")
        names = prompts.checkbox("Select libraries to remove:", installed)

    changed = False
    for name in names:
        if name not in config.get("libraries", {}):
            print(f"{name} is not in this project")
            continue
        entry = config["libraries"][name]
        library = registry.get(name)
        if library and entry.get("strategy") == "direct":
            _remove_cached(root, entry)
        del config["libraries"][name]
        changed = True
        print(f"Removed {name}")

    if changed:
        cmakegen.write(root, config, registry)
        print("Regenerated CMakeLists.txt")


def switch_strategy(
    name: str,
    root: Path | str,
    registry: Registry,
    *,
    strategy: str | None = None,
    tag: str | None = None,
    install: bool | None = None,
    yes: bool = False,
) -> None:
    root = Path(root)
    config = load_config(root, registry)
    if name not in config.get("libraries", {}):
        raise CbuildError(f"{name} is not in this project (see `cbuild list -i`)")

    library = registry.require(name)
    entry = config["libraries"][name]
    old = entry.get("strategy")
    new = choose_strategy(library, strategy)

    old_library = library.strategy(old) if old in library.strategies else None
    if old != new:
        if old_library is not None:
            _undo_strategy(old_library, root, entry)
        print(f"{name}: {old or 'none'} -> {new}")

    new_strategy = library.strategy(new)
    chosen_tag = choose_tag(name, new_strategy, tag, yes)
    entry["strategy"] = new
    try:
        apply_strategy(library, new_strategy, config, root, entry, chosen_tag, install)
    except Exception:
        if old_library is not None:
            apply_strategy(library, old_library, config, root, entry, None, False)
        entry["strategy"] = old
        raise

    cmakegen.write(root, config, registry)
    print("Regenerated CMakeLists.txt")


def init_project(
    root: Path | str,
    registry: Registry,
    *,
    project_name: str | None = None,
    executable: str | None = None,
    version_major: str | None = None,
    version_minor: str | None = None,
    libraries: list[str] | None = None,
    yes: bool = False,
) -> None:
    root = Path(root)
    default_name = root.resolve().name

    def ask(label: str, default: str) -> str:
        return default if yes else prompts.text(label, default)

    config = load_config(root, registry)
    config.update({
        "schema": 2,
        "project_name": project_name or config.get("project_name") or ask("Project name:", default_name),
        "executable": executable or config.get("executable") or ask("Executable name:", "main"),
        "version_major": version_major or config.get("version_major") or ask("Major version:", "1"),
        "version_minor": version_minor or config.get("version_minor") or ask("Minor version:", "0"),
    })
    config.setdefault("libraries", {})

    for folder in ("src", "include", "external/src", "external/include"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    main_file = root / "src" / "main.cpp"
    if not main_file.exists():
        shutil.copy2(registry.script_dir / "template" / "src" / "main.cpp", main_file)

    save_config(config, root)
    if libraries is None:
        if prompts.interactive() and not yes:
            selected = prompts.checkbox("Select libraries to include:", registry.names())
        else:
            selected = []
            print("No libraries selected (use --library to add some)")
    else:
        selected = libraries
    if selected:
        add_libraries(selected, root, registry, yes=yes)
    else:
        cmakegen.write(root, config, registry)
    print(f"Initialised {config['project_name']} in {root}")


def choose_strategy(library: Library, explicit: str | None = None) -> str:
    available = library.available_strategies
    if explicit is not None:
        if explicit not in available:
            raise CbuildError(
                f"Strategy '{explicit}' is not available for {library.name} "
                f"(available: {', '.join(available)})"
            )
        return explicit

    if len(available) == 1:
        print(f"{library.name}: using its only strategy ({available[0]})")
        return available[0]

    choices = [f"{name} - {library.strategy(name).description}" for name in available]
    default = next((c for c in choices if c.startswith(f"{library.default_strategy} - ")), choices[0])
    selected = prompts.select(f"How should {library.name} be added?", choices, default=default)
    return selected.split(" - ", 1)[0]


def choose_tag(name: str, strategy: Strategy, explicit: str | None, yes: bool) -> str | None:
    if not strategy.tag:
        return explicit
    if explicit is not None:
        return explicit
    if not yes and prompts.interactive():
        return prompts.text(f"Version/tag for {name}:", strategy.tag)
    return strategy.tag


def apply_strategy(
    library: Library,
    strategy: Strategy,
    config: dict,
    root: Path,
    entry: dict,
    tag: str | None,
    install: bool | None,
) -> None:
    if strategy.name == "direct":
        _copy_cached(library, strategy, root, entry)
    elif strategy.name == "fetch":
        options = entry.setdefault("options", {})
        if tag:
            options["tag"] = tag
    elif strategy.name == "local":
        _handle_local_install(library, strategy, root, entry, install)


def _undo_strategy(strategy: Strategy, root: Path, entry: dict) -> None:
    if strategy.name == "direct":
        _remove_cached(root, entry)
    entry.pop("package", None)


def _copy_cached(library: Library, strategy: Strategy, root: Path, entry: dict) -> None:
    if not library.data_dir.is_dir():
        raise CbuildError(f"No cached files for {library.name} at {library.data_dir}")

    for folder in strategy.copy_dirs:
        source = library.data_dir / folder
        if not source.is_dir():
            raise CbuildError(f"Missing cached directory: {source}")

        destination = root / "external" / folder
        destination.mkdir(parents=True, exist_ok=True)
        tracked = tracked_files(entry)

        for file in sorted(source.rglob("*")):
            if not file.is_file():
                continue
            relative = file.relative_to(source)
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            key = str(target.relative_to(root))

            if target.is_file() and target.read_bytes() != file.read_bytes():
                overwrite = prompts.confirm(f"{key} exists and was modified. Overwrite?", default=False)
                if not overwrite:
                    tracked.pop(key, None)
                    continue

            shutil.copy2(file, target)
            tracked[key] = _checksum(target)

        entry["files"] = tracked


def _remove_cached(root: Path, entry: dict) -> None:
    for relative, checksum in tracked_files(entry).items():
        file = root / relative
        if not file.is_file():
            continue
        if _checksum(file) == checksum:
            file.unlink()
        else:
            print(f"Warning: {relative} was modified; keeping it")
    entry.pop("files", None)

    for folder in (root / "external/include", root / "external/src"):
        if not folder.is_dir():
            continue
        for directory in sorted(folder.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()


def _maybe_main_template(library: Library, root: Path, entry: dict, yes: bool) -> None:
    folder = library.data_dir / "main_templates"
    if not library.has_main_templates or not folder.is_dir() or entry.get("main_template"):
        return

    choices = ["None"] + sorted(file.name for file in folder.iterdir() if file.is_file())
    if len(choices) == 1:
        return
    selected = choices[0] if yes else prompts.select(
        f"Use a main.cpp template for {library.name}?", choices, default="None"
    )
    if selected != "None":
        target = root / "src" / "main.cpp"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(folder / selected, target)
        entry["main_template"] = selected
        print(f"Applied main.cpp template: {selected}")


def _handle_local_install(
    library: Library,
    strategy: Strategy,
    root: Path,
    entry: dict,
    install: bool | None,
) -> None:
    system = current_system()
    specs = strategy.packages.get(system, [])

    if not specs:
        if strategy.note:
            print(strategy.note)
        else:
            print(f"No package command registered for {system}; make sure {library.name} is installed.")
        return

    spec = specs[0]
    if len(specs) > 1 and not install and prompts.interactive():
        spec = prompts.select(f"Package provider for {library.name} on {system}:", specs, default=specs[0])
    entry["package"] = spec

    manager, separator, package = spec.partition(":")
    if not separator:
        print(f"No install command known for '{spec}'; install {library.name} manually.")
        return

    command = install_command(manager, package)
    if command is None:
        print(f"No install command known for '{manager}'; run your package manager manually.")
        return

    printable = " ".join(command)
    print(f"Install command: {printable}")

    should_install = install
    if should_install is None:
        if prompts.interactive():
            should_install = prompts.confirm("Run this command now?", default=True)
        else:
            should_install = False
            print("Non-interactive session: not installing automatically.")

    if not should_install:
        print(f"Skipped installation. Run manually if needed: {printable}")
        return

    print(f"Running: {printable}")
    code = subprocess.call(command)
    if code != 0:
        raise CbuildError(f"Installation failed with exit code {code}")


def install_command(manager: str, package: str) -> list[str] | None:
    manager = manager.lower()
    needs_sudo = (
        hasattr(os, "geteuid")
        and os.geteuid() != 0
        and shutil.which("sudo") is not None
    )
    sudo = ["sudo"] if needs_sudo else []

    if manager == "apt":
        return sudo + ["apt-get", "install", "-y", package]
    if manager in ("dnf", "yum"):
        return sudo + [manager, "install", "-y", package]
    if manager == "pacman":
        return sudo + ["pacman", "-S", "--noconfirm", package]
    if manager == "apk":
        return sudo + ["apk", "add", package]
    if manager == "zypper":
        return sudo + ["zypper", "install", "-y", package]
    if manager == "brew":
        return ["brew", "install", package]
    if manager == "port":
        return ["port", "install", package]
    if manager == "vcpkg":
        return ["vcpkg", "install", package]
    if manager == "msys2":
        return ["pacman", "-S", "--noconfirm", f"mingw-w64-x86_64-{package}"]
    if manager == "winget":
        return [
            "winget", "install", "--id", package, "-e",
            "--accept-source-agreements", "--accept-package-agreements",
        ]
    if manager == "choco":
        return ["choco", "install", package, "-y"]
    return None


def library_details(library: Library) -> str:
    lines = [
        f"{library.name} - {library.description}",
        f"  homepage: {library.homepage or '-'}",
        f"  strategies: {', '.join(library.available_strategies)}",
    ]
    if library.requires:
        lines.append(f"  requires: {', '.join(library.requires)}")
    lines.append("")
    for strategy_name in library.available_strategies:
        strategy = library.strategy(strategy_name)
        lines.append(f"  [{strategy_name}] {strategy.description}")
        if strategy.links:
            lines.append(f"    links: {', '.join(strategy.links)}")
        if strategy.copy_dirs:
            lines.append(f"    cached: {', '.join(strategy.copy_dirs)}")
        if strategy.repository:
            lines.append(f"    repository: {strategy.repository} (tag: {strategy.tag or 'default'})")
        if strategy.url:
            lines.append(f"    url: {strategy.url}")
        packages = strategy.packages.get(current_system(), [])
        if packages:
            lines.append(f"    packages on {current_system()}: {', '.join(packages)}")
        if strategy.supports_components:
            prefix = strategy.component_prefix or ""
            lines.append(
                "    components: set options.components in cbuild.json "
                f"(links {prefix}<component>)"
            )
        if strategy.note:
            lines.append(f"    note: {strategy.note}")
        lines.append("")
    return "\n".join(lines).rstrip()


def _checksum(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()
