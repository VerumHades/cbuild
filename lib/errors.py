class CbuildError(Exception):
    """An error that should be shown to the user without a traceback."""


class PromptError(CbuildError):
    """Raised when a question cannot be asked non-interactively."""
