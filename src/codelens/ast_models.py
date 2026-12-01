"""Shared AST data models for extracted symbols and dependencies."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Symbol:
    """Represents an extracted code symbol with exact source spans."""

    name: str
    kind: str
    file_path: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    parameters: list[str] = field(default_factory=list)
    return_type: str | None = None
    parent: str | None = None
    bases: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize symbol to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class ImportRef:
    """Represents an import or #include reference in a source file."""

    target: str
    kind: str
    file_path: str
    line: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize import reference to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class ParsedFile:
    """Aggregated AST extraction result for a single source file."""

    file_path: str
    language: str
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize parsed file result to a JSON-compatible dictionary."""
        return {
            "file_path": self.file_path,
            "language": self.language,
            "symbols": [s.to_dict() for s in self.symbols],
            "imports": [i.to_dict() for i in self.imports],
        }
