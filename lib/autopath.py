"""Add the cbuild script directory to the user's PATH (idempotently)."""

import os
import platform
import shlex
import shutil
import subprocess
from pathlib import Path


def add_to_path(directory: str | Path) -> None:
    directory = str(Path(directory).resolve())
    if platform.system() == "Windows":
        add_to_windows_path(directory)
    else:
        add_to_unix_path(directory)


def add_to_unix_path(directory: str) -> None:
    shell = Path(os.environ.get("SHELL", "")).name
    candidates = {
        "bash": ".bashrc",
        "zsh": ".zshrc",
        "fish": None,
    }

    if shell == "fish":
        config_file = Path.home() / ".config/fish/config.fish"
        line = f'fish_add_path {shlex.quote(directory)}'
    else:
        filename = candidates.get(shell, ".profile")
        config_file = Path.home() / filename
        if not config_file.exists():
            for fallback in (".bashrc", ".zshrc", ".profile"):
                candidate = Path.home() / fallback
                if candidate.exists():
                    config_file = candidate
                    break
        line = f'export PATH="$PATH:{shlex.quote(directory)}"'

    config_file.parent.mkdir(parents=True, exist_ok=True)
    existing = config_file.read_text(encoding="utf-8") if config_file.exists() else ""

    if directory in existing:
        print(f"{directory} is already in {config_file}")
        return

    with config_file.open("a", encoding="utf-8") as handle:
        handle.write(f"\n# Added by cbuild\n{line}\n")
    print(f"Added {directory} to {config_file}")
    print(f"Run `source {config_file}` or open a new shell to use `cbuild`.")


def add_to_windows_path(directory: str) -> None:
    current = os.environ.get("PATH", "")
    entries = [entry for entry in current.split(os.pathsep) if entry]
    if any(os.path.normcase(entry) == os.path.normcase(directory) for entry in entries):
        print(f"{directory} is already in the current PATH")
        return

    quoted = directory.replace("'", "''")
    script = (
        "$old = [Environment]::GetEnvironmentVariable('Path','User'); "
        f"if ($old -notlike '*{quoted}*') {{ "
        f"$new = if ([string]::IsNullOrEmpty($old)) {{ '{quoted}' }} else {{ $old + ';{quoted}' }}; "
        "[Environment]::SetEnvironmentVariable('Path', $new, 'User') }"
    )

    powershell = shutil.which("powershell") or shutil.which("powershell.exe")
    if powershell:
        code = subprocess.call([powershell, "-NoProfile", "-Command", script])
        if code == 0:
            print(f"Added {directory} to the user PATH; restart your shell to use `cbuild`.")
            return

    # Fallback: setx truncates long PATH values, but it is better than nothing.
    print("PowerShell failed; falling back to setx (may truncate very long PATH values).")
    code = subprocess.call(["setx", "PATH", f"{current};{directory}"])
    if code != 0:
        print(f"Could not update PATH automatically. Add {directory} manually.")
