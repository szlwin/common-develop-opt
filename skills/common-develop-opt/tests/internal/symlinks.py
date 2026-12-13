"""Create real test links when the Windows account has symlink privileges."""
from pathlib import Path
import unittest


def symlink_or_skip(link: Path, target: Path, *, target_is_directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        raise unittest.SkipTest(
            "WinError 1314: creating symbolic links requires Windows Developer Mode or symlink privileges"
        ) from exc
