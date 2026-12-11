"""Thin prompt layer: questionary when available, plain input otherwise."""

import sys

from .errors import PromptError

try:  # questionary is optional; the fallback keeps cbuild usable anywhere
    import questionary
except ImportError:  # pragma: no cover - depends on the environment
    questionary = None


def interactive() -> bool:
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _ask(action, *args, **kwargs):
    try:
        return action(*args, **kwargs).ask()
    except (KeyboardInterrupt, EOFError) as exc:
        raise PromptError("Interrupted") from exc


def _read(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except (KeyboardInterrupt, EOFError) as exc:
        raise PromptError("Interrupted") from exc


def select(message: str, choices: list[str], default: str | None = None) -> str:
    choices = [str(choice) for choice in choices]
    if not choices:
        raise PromptError(f"No choices available for: {message}")

    if default is not None and default not in choices:
        default = None

    if questionary is not None and interactive():
        result = _ask(questionary.select, message, choices=choices, default=default)
        if result is None:
            raise PromptError("Cancelled")
        return str(result)

    if not interactive():
        if default is not None:
            print(f"{message} [{default}] (non-interactive: using default)")
            return default
        raise PromptError(f"Cannot ask interactively: {message}")

    print(message)
    for index, choice in enumerate(choices, 1):
        marker = " (default)" if choice == default else ""
        print(f"  {index}. {choice}{marker}")
    while True:
        answer = _read(f"Choose [1-{len(choices)}]: ")
        if not answer and default is not None:
            return default
        if answer.isdigit() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1]
        if answer in choices:
            return answer
        print("Invalid choice.")


def checkbox(message: str, choices: list[str], default: list[str] | None = None) -> list[str]:
    choices = [str(choice) for choice in choices]
    default = [str(item) for item in (default or []) if str(item) in choices]

    if questionary is not None and interactive():
        result = _ask(questionary.checkbox, message, choices=choices, default=default)
        if result is None:
            raise PromptError("Cancelled")
        return [str(item) for item in result]

    if not interactive():
        if default:
            print(f"{message} [{', '.join(default)}] (non-interactive: using defaults)")
            return list(default)
        raise PromptError(f"Cannot ask interactively: {message}")

    if not choices:
        return []
    print(message)
    for index, choice in enumerate(choices, 1):
        mark = "x" if choice in default else " "
        print(f"  {index}. [{mark}] {choice}")
    print("Enter space-separated numbers (empty = none):")
    while True:
        answer = _read("Choose: ")
        if not answer:
            return list(default)
        parts = answer.replace(",", " ").split()
        if all(part.isdigit() and 1 <= int(part) <= len(choices) for part in parts):
            return [choices[int(part) - 1] for part in dict.fromkeys(parts)]
        print("Invalid choice.")


def text(message: str, default: str | None = None) -> str:
    if questionary is not None and interactive():
        result = _ask(questionary.text, message, default=default or "")
        if result is None:
            raise PromptError("Cancelled")
        return str(result).strip()

    suffix = f" [{default}]" if default else ""
    if not interactive():
        if default is not None:
            print(f"{message}{suffix} (non-interactive: using default)")
            return default
        raise PromptError(f"Cannot ask interactively: {message}")

    while True:
        answer = _read(f"{message}{suffix}: ")
        if answer or default is not None:
            return answer or str(default)


def confirm(message: str, default: bool = False) -> bool:
    if questionary is not None and interactive():
        result = _ask(questionary.confirm, message, default=default)
        if result is None:
            raise PromptError("Cancelled")
        return bool(result)

    if not interactive():
        print(f"{message} [{'y' if default else 'n'}] (non-interactive: using default)")
        return default

    while True:
        answer = _read(f"{message} [{'Y/n' if default else 'y/N'}]: ").lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        print("Please answer y or n.")
