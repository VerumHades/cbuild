#!/usr/bin/python3

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time

from lib.autopath import add_to_path
from lib.cmakebuilder import (
    generate, add_libraries, remove_libraries, library_templates,
    library_template_path,
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.getcwd()
CONFIG_PATH = os.path.join(ROOT, "cbuild.json")
IS_WINDOWS = platform.system().lower() == "windows"


# --------------------------------------------------------------------------
# Config (cbuild.json)
# --------------------------------------------------------------------------

def load_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            return json.load(f)
    return {}


def save_config(config):
    with open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=4)


# --------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------

def run_cmd(cmd, cwd=None):
    print(f"Running command: {' '.join(cmd)}")
    return subprocess.call(cmd, cwd=cwd)


def build(args):
    """Configure (if needed) and build. Returns the build directory."""
    build_type = args.build_type
    build_dir = os.path.join(ROOT, "build", build_type)

    print(f"Selected build type: {build_type}")
    print(f"Selected build directory: {build_dir}")

    if args.clear_build and os.path.isdir(build_dir):
        shutil.rmtree(build_dir)
    os.makedirs(build_dir, exist_ok=True)

    remake = args.remake or not os.path.exists(
        os.path.join(build_dir, "CMakeFiles")
    )

    if remake:
        print("Remaking...")
        configure = [
            "cmake", ROOT,
            f"-DCMAKE_BUILD_TYPE={build_type}",
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        ]
        if IS_WINDOWS:
            configure += ["-DCMAKE_COLOR_MAKEFILE=ON", "-G", "Unix Makefiles"]
        if args.package:
            configure.append("-DCMAKE_CXX_FLAGS=-DWINDOWS_PACKAGED_BUILD")

        code = run_cmd(configure, cwd=build_dir)
        if code != 0:
            print("Configure failed.")
            sys.exit(code)

    start = time.time()
    code = run_cmd(["cmake", "--build", build_dir, "-j", str(args.jobs)])
    if code != 0:
        print("Build failed.")
        sys.exit(code)
    print(f"Time to build: {time.time() - start} seconds")

    if args.package:
        package(build_dir)

    return build_dir


def package(build_dir):
    start = time.time()
    cpack_file = os.path.join(build_dir, "CPackConfig.cmake")

    with open(cpack_file, "r") as f:
        lines = f.readlines()

    with open(cpack_file, "w") as f:
        for line in lines:
            if line.startswith("set(CPACK_COMPONENTS_ALL"):
                line = line.replace("-", "_")
            f.write(line)

    code = run_cmd(["cpack", "--config", "CPackConfig.cmake"], cwd=build_dir)
    if code != 0:
        print("Packaging failed.")
        sys.exit(code)

    print(f"Time to package: {time.time() - start} seconds")


# --------------------------------------------------------------------------
# Subcommands
# --------------------------------------------------------------------------

def cmd_build(args):
    build(args)


def cmd_run(args):
    config = load_config()
    executable = args.executable or config.get("executable")

    if not executable:
        print("No executable specified. Use `cbuild run <name>` once to set it.")
        sys.exit(1)

    # Remember the executable (same behaviour as the old --autorun).
    if config.get("executable") != executable and not config.get("executable"):
        config["executable"] = executable
        save_config(config)

    build_dir = build(args)

    if IS_WINDOWS and not executable.lower().endswith(".exe"):
        executable += ".exe"

    path = os.path.join(build_dir, executable)
    if not os.path.isfile(path):
        print(f"Executable not found: {path}")
        sys.exit(1)

    run_command = [path] + args.run_args
    if args.with_debugger:
        run_command = ["gdb", "-ex", "run", "--args"] + run_command

    print(f"Running executable: {run_command}")
    try:
        sys.exit(subprocess.run(run_command, cwd=ROOT).returncode)
    except FileNotFoundError as e:
        print(f"Failed to run executable: {e}")
        sys.exit(1)


def cmd_add(args):
    add_libraries(args.names, ROOT)


def cmd_remove(args):
    remove_libraries(args.names, ROOT)


def cmd_list(args):
    added = load_config().get("libraries", [])

    if args.installed:
        if not added:
            print("No libraries added yet.")
        for name in added:
            print(name)
        return

    print(f"{'':2}{'NAME':<18}{'PROVIDES':<26}DESCRIPTION")
    for name, template in sorted(library_templates.items()):
        folder = os.path.join(library_template_path, name)
        provides = [
            label for label, sub in (
                ("src", "src"), ("include", "include"),
                ("make", "make.txt"), ("main", "main_templates"),
            ) if os.path.exists(os.path.join(folder, sub))
        ]
        mark = "*" if name in added else " "
        print(f"{mark} {name:<18}{', '.join(provides):<26}{template.get('description', '')}")

    for name in added:
        if name not in library_templates:
            print(f"* {name:<18}(template missing)")
    print("\n* = added to this project")


def cmd_makefile(args):
    generate(ROOT)


def cmd_add_to_path(args):
    add_to_path(SCRIPT_DIR)


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------

def build_flags():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("-b", "--build-type", default="Release",
                   choices=["Release", "Debug", "RelWithDebInfo", "MinSizeRel"],
                   help="Build type (default: Release)")
    p.add_argument("-r", "--remake", action="store_true",
                   help="Force CMake to reconfigure")
    p.add_argument("-c", "--clear-build", action="store_true",
                   help="Clear the build directory first")
    p.add_argument("-p", "--package", action="store_true",
                   help="Build and create an installer in the build directory")
    p.add_argument("-j", "--jobs", type=int, default=8,
                   help="Parallel build jobs (default: 8)")
    return p


def make_parser():
    parser = argparse.ArgumentParser(prog="cbuild")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("build", parents=[build_flags()],
                       help="Build the project")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("run", parents=[build_flags()],
                       help="Build, then run the executable")
                       
    p.add_argument("executable", nargs="?",
                   help="Executable name (remembered in cbuild.json)")
    p.add_argument("-w", "--with-debugger", action="store_true",
                   help="Run under gdb")
    p.add_argument("--run-args", nargs=argparse.REMAINDER, default=[],
                   help="Arguments passed to the executable (must come last)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("add", help="Add libraries and regenerate CMakeLists.txt")
    p.add_argument("names", nargs="+", help="Library name(s), see `cbuild list`")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("remove", help="Remove libraries and regenerate CMakeLists.txt")
    p.add_argument("names", nargs="+")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("list", help="List available libraries")
    p.add_argument("-i", "--installed", action="store_true",
                   help="Only show libraries added to this project")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("makefile", help="Open the CMakeLists.txt builder")
    p.set_defaults(func=cmd_makefile)

    p = sub.add_parser("add-to-path", help="Add the scripts location to PATH")
    p.set_defaults(func=cmd_add_to_path)

    return parser


def main():
    parser = make_parser()

    # Bare `cbuild` keeps the old behaviour: build and run the saved executable.
    if len(sys.argv) == 1:
        if load_config().get("executable"):
            sys.argv.append("run")
        else:
            parser.print_help()
            return

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
