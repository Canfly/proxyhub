"""Права доступа к файлам: chmod только на POSIX, на Windows — no-op."""
import os


def harden(path, is_dir: bool = False) -> None:
    if os.name == "nt":
        return
    try:
        if is_dir:
            os.chmod(path, 0o700)
        elif os.path.exists(path):
            os.chmod(path, 0o600)
    except OSError:
        pass
