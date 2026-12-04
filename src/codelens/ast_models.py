"""Shared AST data models for extracted symbols, dependencies, calls, and flows."""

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
    names: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize import reference to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class CallRef:
    """Represents a function or method call inside a function body."""

    caller_name: str
    caller_line: int
    callee_name: str
    file_path: str
    line: int
    callee_file: str | None = None
    callee_line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize call reference to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class ControlFlowStep:
    """Represents a single control-flow step inside a function body."""

    kind: str
    label: str
    line: int
    depth: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize control-flow step to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class FlowEdge:
    """Directed control-flow edge between step indices (-1=start, -2=end)."""

    src: int
    dst: int
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize flow edge to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class FunctionFlow:
    """Represents the ordered control-flow sequence and CFG edges for a function."""

    symbol_name: str
    file_path: str
    start_line: int
    steps: list[ControlFlowStep] = field(default_factory=list)
    edges: list[FlowEdge] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize function control flow to a JSON-compatible dictionary."""
        return {
            "symbol_name": self.symbol_name,
            "file_path": self.file_path,
            "start_line": self.start_line,
            "steps": [step.to_dict() for step in self.steps],
            "edges": [edge.to_dict() for edge in self.edges],
        }


@dataclass(frozen=True)
class ParsedFile:
    """Aggregated AST extraction result for a single source file."""

    file_path: str
    language: str
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)
    calls: list[CallRef] = field(default_factory=list)
    flows: list[FunctionFlow] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize parsed file result to a JSON-compatible dictionary."""
        return {
            "file_path": self.file_path,
            "language": self.language,
            "symbols": [s.to_dict() for s in self.symbols],
            "imports": [i.to_dict() for i in self.imports],
            "calls": [c.to_dict() for c in self.calls],
            "flows": [f.to_dict() for f in self.flows],
        }
