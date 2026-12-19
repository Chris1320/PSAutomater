from __future__ import annotations

import functools
import os
import re
import sys
import types
from typing import Final, override


@functools.total_ordering
class LooseVersion:
    """Minimal replacement for stdlib `distutils.version.LooseVersion` removed in Python 3.12."""

    def __init__(self, vstring: str = "") -> None:
        self.vstring: Final[str] = str(vstring)
        self.version: list[int | str] = [
            int(part) if part.isdigit() else part
            for part in re.split(r"[._-]", self.vstring)
            if part
        ]

    @override
    def __repr__(self) -> str:
        return f"LooseVersion('{self.vstring}')"

    @override
    def __str__(self) -> str:
        return self.vstring

    @override
    def __eq__(self, other: object) -> bool:
        other_ver = (
            other.version
            if isinstance(other, LooseVersion)
            else LooseVersion(str(other)).version
        )
        return self.version == other_ver

    def __lt__(self, other: object) -> bool:
        other_ver = (
            other.version
            if isinstance(other, LooseVersion)
            else LooseVersion(str(other)).version
        )
        for left, right in zip(self.version, other_ver):
            if type(left) is not type(right):
                left, right = str(left), str(right)
            if left != right:
                return (
                    left < right
                )  # pyright: ignore[reportOperatorIssue, reportUnknownVariableType]
        return len(self.version) < len(other_ver)


def install_nodegraphqt_compat() -> None:
    """Ensure `Qt.py` selects `PySide6` and `distutils.version` is registered."""
    _ = os.environ.setdefault("QT_PREFERRED_BINDING", "PySide6")
    if "distutils.version" not in sys.modules:
        distutils_mod = sys.modules.get("distutils") or types.ModuleType("distutils")
        version_mod = types.ModuleType("distutils.version")
        version_mod.__dict__["LooseVersion"] = LooseVersion
        distutils_mod.__dict__["version"] = version_mod
        sys.modules["distutils"] = distutils_mod
        sys.modules["distutils.version"] = version_mod
