"""Apply the same evidence filters during Windows collection and offline replay."""

AUTOMATION_NAMES = {"bot", "selenium", "playwright", "autohotkey", "robot"}
SHELL_NAMES = {"powershell", "pwsh", "cmd", "bash", "sh", "zsh"}
PROCESS_NAMES = AUTOMATION_NAMES | SHELL_NAMES
_INTERNAL_DIRS = {".git", ".hg", ".svn", "__pycache__", ".pytest_cache",
                  ".venv", "node_modules", ".vite", ".next", ".mypy_cache"}


def ignore_path(path: str) -> bool:
    parts = path.replace("\\", "/").casefold().split("/")
    return bool(_INTERNAL_DIRS.intersection(parts)) or parts[-1].endswith(".lock")
