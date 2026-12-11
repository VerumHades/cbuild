"""CMakeLists.txt generation from a project config + the library registry."""

import re
import shutil
from pathlib import Path

from .config import save_config
from .registry import Registry

_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def ensure_project_info(path: Path, config: dict) -> None:
    """Fill in project details, reading an existing CMakeLists.txt if present."""
    if all(key in config for key in ("project_name", "version_major", "version_minor")):
        return

    text = ""
    cmake_file = Path(path) / "CMakeLists.txt"
    if cmake_file.is_file():
        text = cmake_file.read_text(encoding="utf-8", errors="replace")

    name = re.search(r"project\(\s*([^\s)]+)", text)
    version = re.search(r"VERSION\s+(\d+)\.(\d+)", text)

    config.setdefault(
        "project_name",
        name.group(1) if name else Path(path).resolve().name,
    )
    config.setdefault("version_major", version.group(1) if version else "1")
    config.setdefault("version_minor", version.group(2) if version else "0")


def render(config: dict, registry: Registry, path: Path | str = ".") -> str:
    ensure_project_info(Path(path), config)

    executable = config.get("executable") or "main"
    context = {
        "project_name": config.get("project_name", "project"),
        "executable_name": executable,
    }

    blocks: list[str] = []
    post_target: list[str] = []
    links: list[str] = []
    uses_fetch = False

    for name, entry in config.get("libraries", {}).items():
        library = registry.get(name)
        if library is None:
            print(f"Warning: no registry entry for '{name}', skipping it in CMakeLists.txt")
            continue

        strategy_name = (entry or {}).get("strategy") or library.default_strategy
        if strategy_name not in library.strategies:
            print(
                f"Warning: strategy '{strategy_name}' is not available for '{name}', "
                "skipping it in CMakeLists.txt"
            )
            continue

        strategy = library.strategy(strategy_name)
        options = (entry or {}).get("options", {})
        if not isinstance(options, dict):
            options = {}

        components = options.get("components", []) if strategy.supports_components else []
        if not isinstance(components, list):
            components = []
        components = [str(component) for component in components]
        component_list = " ".join(components)

        local_context = dict(
            context,
            name=name,
            tag=options.get("tag", strategy.tag),
            components=f" COMPONENTS {component_list}" if components else "",
            components_list=component_list,
        )

        if strategy_name == "fetch":
            uses_fetch = True

        if strategy.has_custom_cmake:
            body = list(strategy.lines("cmake"))
        elif strategy_name == "direct":
            body = list(strategy.lines("after"))
        elif strategy_name == "local":
            body = list(strategy.lines("find"))
        else:
            body = _fetch_block(name, strategy, options, local_context)

        if strategy_name != "direct":
            body += strategy.lines("after")
        body = [_render(line, local_context) for line in body]

        if body:
            blocks.append(
                f"# ---- {name} ({strategy_name}) ----\n" + "\n".join(body)
            )
        post_target += [_render(line, local_context) for line in strategy.lines("post_target")]
        links.extend(strategy.links)
        links.extend(f"{strategy.component_prefix}{component}" for component in components)

    template = (registry.script_dir / "cmake_template.txt").read_text(encoding="utf-8")
    replacements = {
        "project_name": context["project_name"],
        "version_major": config.get("version_major", "1"),
        "version_minor": config.get("version_minor", "0"),
        "executable_name": executable,
        "c_standard": config.get("c_standard", "11"),
        "cxx_standard": config.get("cxx_standard", "20"),
        "fetch_include": "include(FetchContent)" if uses_fetch else "# No FetchContent dependencies",
        "libraries": "\n\n".join(blocks),
        "post_target": "\n".join(post_target),
        "library_links": (
            f"target_link_libraries({executable} PRIVATE {' '.join(dict.fromkeys(links))})"
            if links
            else ""
        ),
    }
    return _render(template, replacements)


def write(
    path: Path | str,
    config: dict,
    registry: Registry,
    *,
    save: bool = True,
) -> None:
    path = Path(path)
    content = render(config, registry, path)

    output = path / "CMakeLists.txt"
    if output.is_file() and output.read_text(encoding="utf-8") == content:
        if save:
            save_config(config, path)
        return

    if output.is_file():
        shutil.copy2(output, output.with_suffix(output.suffix + ".bak"))
    output.write_text(content, encoding="utf-8")
    if save:
        save_config(config, path)


def _fetch_block(name: str, strategy, options: dict, context: dict) -> list[str]:
    tag = context["tag"]
    source = strategy.repository
    lines = [f"FetchContent_Declare({name}"]

    if source:
        lines.append(f"  GIT_REPOSITORY {source}")
        if tag:
            lines.append(f"  GIT_TAG        {tag}")
        lines.append("  GIT_SHALLOW    TRUE")
    elif strategy.url:
        lines.append(f"  URL {_render(strategy.url, context)}")
    else:
        lines.append(f"  # No download source registered for {name}")

    lines.append(")")
    for key, value in {**strategy.options, **options.get("cmake_options", {})}.items():
        lines.append(f'set({key} {value} CACHE BOOL "" FORCE)')
    if source or strategy.url:
        lines.append(f"FetchContent_MakeAvailable({name})")
    return lines


def _render(text: str, context: dict) -> str:
    return _PLACEHOLDER.sub(lambda match: str(context.get(match.group(1), match.group(0))), text)
