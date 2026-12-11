#!/usr/bin/env python3
"""cbuild - a small CMake project bootstrapper with pluggable libraries."""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from lib import cmakegen
from lib.autopath import add_to_path
from lib.config import load_config, save_config
from lib.errors import CbuildError
from lib.library_manager import (
    add_libraries,
    init_project,
    library_details,
    remove_libraries,
    switch_strategy,
)
from lib.registry import STRATEGIES, Registry

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = Path.cwd()
IS_WINDOWS = platform.system().lower() == "windows"


def registry() -> Registry:
    return Registry.load(SCRIPT_DIR, ROOT)


def config():
    return load_config(ROOT, registry())


# --------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------

def run_cmd(cmd: list[str], cwd=None) -> int:
    print(f"Running command: {' '.join(cmd)}")
    return subprocess.call(cmd, cwd=cwd)


def build(args) -> Path:
    """Configure (if needed) and build. Returns the build directory."""
    build_dir = ROOT / "build" / args.build_type
    print(f"Selected build type: {args.build_type}")
    print(f"Selected build directory: {build_dir}")

    if args.clear_build and build_dir.is_dir():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)

    remake = args.remake or not (build_dir / "CMakeFiles").exists()
    if remake:
        configure = [
            "cmake", "-S", str(ROOT), "-B", str(build_dir),
            f"-DCMAKE_BUILD_TYPE={args.build_type}",
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        ]
        if args.generator:
            configure += ["-G", args.generator]
        elif IS_WINDOWS:
            configure += ["-G", "Ninja" if shutil.which("ninja") else "Unix Makefiles"]
        if args.package:
            configure.append("-DCMAKE_CXX_FLAGS=-DWINDOWS_PACKAGED_BUILD")

        code = run_cmd(configure)
        if code != 0:
            print("Configure failed.")
            sys.exit(code)

    start = time.time()
    code = run_cmd(["cmake", "--build", str(build_dir), "--parallel", str(args.jobs)])
    if code != 0:
        print("Build failed.")
        sys.exit(code)
    print(f"Time to build: {time.time() - start:.2f} seconds")

    if args.package:
        package(build_dir)
    return build_dir


def package(build_dir: Path) -> None:
    start = time.time()
    cpack_file = build_dir / "CPackConfig.cmake"
    if not cpack_file.is_file():
        print(f"Packaging failed: {cpack_file} not found (is CPack configured?)")
        sys.exit(1)

    lines = cpack_file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    with cpack_file.open("w", encoding="utf-8") as handle:
        for line in lines:
            if line.startswith("set(CPACK_COMPONENTS_ALL"):
                line = line.replace("-", "_")
            handle.write(line)

    code = run_cmd(["cpack", "--config", "CPackConfig.cmake"], cwd=build_dir)
    if code != 0:
        print("Packaging failed.")
        sys.exit(code)
    print(f"Time to package: {time.time() - start:.2f} seconds")


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_build(args) -> None:
    if not (ROOT / "CMakeLists.txt").is_file():
        raise CbuildError("No CMakeLists.txt here. Run `cbuild init` first.")
    build(args)


def cmd_run(args) -> None:
    cfg = config()
    executable = args.executable or cfg.get("executable")

    if not executable:
        raise CbuildError("No executable specified. Use `cbuild run <name>` once to set it.")

    if cfg.get("executable") != executable:
        cfg["executable"] = executable
        save_config(cfg, ROOT)

    build_dir = build(args)
    if IS_WINDOWS and not executable.lower().endswith(".exe"):
        executable += ".exe"

    path = build_dir / executable
    if not path.is_file():
        raise CbuildError(f"Executable not found: {path}")

    command = [str(path)] + list(args.run_args)
    if args.with_debugger:
        command = ["gdb", "-ex", "run", "--args"] + command

    print(f"Running executable: {command}")
    try:
        sys.exit(subprocess.run(command, cwd=ROOT).returncode)
    except FileNotFoundError as exc:
        raise CbuildError(f"Failed to run executable: {exc}") from exc


def cmd_add(args) -> None:
    add_libraries(
        args.names,
        ROOT,
        registry(),
        strategy=args.strategy,
        tag=args.tag,
        install=args.install,
        yes=args.yes,
    )


def cmd_remove(args) -> None:
    remove_libraries(args.names, ROOT, registry(), yes=args.yes)


def cmd_switch(args) -> None:
    switch_strategy(
        args.name,
        ROOT,
        registry(),
        strategy=args.strategy,
        tag=args.tag,
        install=args.install,
        yes=args.yes,
    )


def cmd_list(args) -> None:
    reg = registry()
    cfg = config()
    installed = cfg.get("libraries", {})

    if args.installed:
        if not installed:
            print("No libraries added yet.")
            return
        for name, entry in installed.items():
            tag = (entry.get("options", {}) or {}).get("tag")
            suffix = f" (tag: {tag})" if tag else ""
            print(f"{name}: {entry.get('strategy', '?')}{suffix}")
        return

    print(f"{'':2}{'NAME':<18}{'STRATEGIES':<28}{'ADDED AS':<10}DESCRIPTION")
    for name in reg.names():
        library = reg.get(name)
        mark = "*" if name in installed else " "
        strategies = ",".join(library.available_strategies)
        added = installed.get(name, {}).get("strategy", "-") if name in installed else "-"
        print(f"{mark} {name:<18}{strategies:<28}{added:<10}{library.description}")

    for name in installed:
        if name not in reg:
            print(f"* {name:<18}{'(unknown library)':<28}{'?':<10}")
    print("\n* = added to this project")


def cmd_info(args) -> None:
    print(library_details(registry().require(args.name)))


def cmd_init(args) -> None:
    init_project(
        ROOT,
        registry(),
        project_name=args.project_name,
        executable=args.executable,
        version_major=args.major,
        version_minor=args.minor,
        libraries=args.library or None,
        yes=args.yes,
    )


def cmd_add_to_path(args) -> None:
    add_to_path(str(SCRIPT_DIR))


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------

def build_flags() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-b", "--build-type", default="Release",
                        choices=["Release", "Debug", "RelWithDebInfo", "MinSizeRel"],
                        help="Build type (default: Release)")
    parser.add_argument("-r", "--remake", action="store_true", help="Force CMake to reconfigure")
    parser.add_argument("-c", "--clear-build", action="store_true", help="Clear the build directory first")
    parser.add_argument("-p", "--package", action="store_true", help="Create an installer with CPack")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 4,
                        help="Parallel build jobs (default: CPU count)")
    parser.add_argument("-g", "--generator", help="CMake generator (default: platform default)")
    return parser


def library_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--strategy", choices=STRATEGIES,
                        help="Integration strategy (default: ask interactively)")
    parser.add_argument("--tag", help="Fetch version/tag (default: registry default)")
    parser.add_argument("--install", action=argparse.BooleanOptionalAction, default=None,
                        help="Run (or skip) the local package install command")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="Use defaults instead of asking questions")


def init_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project-name", help="Project name (default: directory name)")
    parser.add_argument("--executable", help="Executable name (default: main)")
    parser.add_argument("--major", help="Major version (default: 1)")
    parser.add_argument("--minor", help="Minor version (default: 0)")
    parser.add_argument("--library", action="append", default=[], metavar="NAME",
                        help="Library to include; repeatable (default: ask interactively)")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="Use defaults instead of asking questions")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cbuild",
        description="Bootstrap and build CMake projects with selectable library integrations.",
    )
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("init", aliases=["makefile"], help="Create CMakeLists.txt and cbuild.json")
    init_flags(p)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("build", parents=[build_flags()], help="Build the project")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("run", parents=[build_flags()], help="Build, then run the executable")
    p.add_argument("executable", nargs="?", help="Executable name (remembered in cbuild.json)")
    p.add_argument("-w", "--with-debugger", action="store_true", help="Run under gdb")
    p.add_argument("--run-args", nargs=argparse.REMAINDER, default=[],
                   help="Arguments for the executable (must come last)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("add", help="Add libraries and regenerate CMakeLists.txt")
    p.add_argument("names", nargs="*", help="Library names (default: ask interactively)")
    library_flags(p)
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("remove", help="Remove libraries and regenerate CMakeLists.txt")
    p.add_argument("names", nargs="*", help="Library names (default: ask interactively)")
    p.add_argument("-y", "--yes", action="store_true", help="Do not ask questions")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("switch", help="Change how an added library is integrated")
    p.add_argument("name", help="Library name")
    library_flags(p)
    p.set_defaults(func=cmd_switch)

    p = sub.add_parser("list", help="List registered libraries")
    p.add_argument("-i", "--installed", action="store_true", help="Only show added libraries")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("info", help="Show strategies and packages for a library")
    p.add_argument("name", help="Library name")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("add-to-path", help="Add this script's directory to PATH")
    p.set_defaults(func=cmd_add_to_path)

    return parser


def main() -> None:
    parser = make_parser()

    # Bare `cbuild` keeps the old behaviour: build and run the saved executable.
    if len(sys.argv) == 1 and config().get("executable"):
        sys.argv.append("run")

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except CbuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
