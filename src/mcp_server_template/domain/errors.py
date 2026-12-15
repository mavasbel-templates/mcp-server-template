"""mcp-domain: typed errors. Each carries a message key, parameters and an exit code."""

from __future__ import annotations

from typing import ClassVar


class AppError(Exception):
    exit_code: ClassVar[int]

    def __init__(self, key: str, /, **params: str) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


class BadInputError(AppError):
    exit_code = 2


class MissingError(AppError):
    exit_code = 3


class ComplianceError(AppError):
    exit_code = 4
