"""Shared Control-Flow Graph (CFG) builder for AST-to-flowchart extraction."""

from __future__ import annotations

from codelens.ast_models import ControlFlowStep, FlowEdge

START_NODE = -1
END_NODE = -2


class CFGBuilder:
    """Builds ordered ControlFlowStep nodes and directed FlowEdge connections."""

    def __init__(self) -> None:
        self.steps: list[ControlFlowStep] = []
        self.edges: list[FlowEdge] = []

    def add_step(self, kind: str, label: str, line: int, depth: int = 0) -> int:
        """Append a control-flow step and return its 0-based index."""
        idx = len(self.steps)
        self.steps.append(ControlFlowStep(kind=kind, label=label, line=line, depth=depth))
        return idx

    def connect(self, exits: list[tuple[int, str]], target: int) -> None:
        """Connect all open exit (node_idx, label) pairs to target."""
        for src_idx, edge_label in exits:
            self.edges.append(FlowEdge(src=src_idx, dst=target, label=edge_label))

    def finish(self, exits: list[tuple[int, str]]) -> None:
        """Connect any remaining open exits to the function End node."""
        self.connect(exits, END_NODE)
