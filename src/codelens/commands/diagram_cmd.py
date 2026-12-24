"""`codelens diagram` subcommand."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from codelens.commands import ensure_graph_db
from codelens.diagrammer import (
    format_diagram_output,
    generate_class_diagram,
    generate_control_flow_diagram,
    generate_dependency_flowchart,
    generate_expanded_flow_diagram,
    generate_structure_diagram,
)
from codelens.graph_store import load_flows_db, load_graph_db


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `diagram` subcommand."""
    parser = subparsers.add_parser(
        "diagram",
        help="Generate deterministic Mermaid/MD/JSON diagrams from .codelens/graph.db.",
    )
    parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    parser.add_argument(
        "--type",
        "-t",
        dest="diagram_type",
        choices=["class", "deps", "flow", "structure"],
        default="structure",
        help="Diagram type: structure (default), class, deps, or flow.",
    )
    parser.add_argument(
        "--symbol",
        "-s",
        default=None,
        help="Target function or method name (required for --type flow).",
    )
    parser.add_argument(
        "--depth",
        "-d",
        type=int,
        default=0,
        help=(
            "For --type flow: 0=full function, >0=expand called functions N hops, "
            "<0=cap nesting depth to |N|."
        ),
    )
    parser.add_argument(
        "--path",
        default=None,
        help="For --type structure, restrict to files under this folder prefix.",
    )
    parser.add_argument(
        "--with-deps",
        action="store_true",
        help="For --type structure, overlay internal import/include arrows.",
    )
    parser.add_argument(
        "--format",
        "-F",
        dest="output_format",
        choices=["mermaid", "md", "json"],
        default="mermaid",
        help="Output format (default: mermaid).",
    )
    parser.add_argument(
        "--include-external",
        action="store_true",
        help="For --type deps, include external stdlib/third-party nodes (omitted by default).",
    )
    parser.add_argument(
        "--internal-only",
        action="store_true",
        help="(Default behavior) Omit external stdlib/third-party nodes.",
    )
    parser.add_argument(
        "--out",
        "-o",
        nargs="?",
        const="AUTO",
        default=None,
        help="Write output to a file (if omitted value, saves to .codelens/diagrams/<name>.<ext>).",
    )
    parser.set_defaults(handler=run)


def _default_output_path(
    repo_root: Path, diagram_type: str, output_format: str, symbol: str | None
) -> Path:
    """Build a clean default file path under `.codelens/diagrams/`."""
    ext = {"mermaid": "mmd", "md": "md", "json": "json"}[output_format]
    safe_sym = (
        symbol.replace("::", "_").replace(".", "_").replace("/", "_")
        if symbol
        else None
    )
    stem = f"{diagram_type}_{safe_sym}" if (diagram_type == "flow" and safe_sym) else diagram_type
    return repo_root / ".codelens" / "diagrams" / f"{stem}.{ext}"


def run(args: argparse.Namespace) -> int:
    """Execute the `codelens diagram` subcommand."""
    repo_root = Path(args.repo_path).resolve()
    diagram_type = args.diagram_type
    metadata: dict[str, object] = {"diagram_type": diagram_type}

    try:
        db_path = ensure_graph_db(repo_root)
        if diagram_type == "flow":
            if not args.symbol:
                print(
                    "Error: --symbol is required when --type flow is selected.",
                    file=sys.stderr,
                )
                return 1
            flows = load_flows_db(db_path, symbol_name=args.symbol)
            if not flows:
                print(
                    f"Error: No control-flow entry found for symbol {args.symbol!r}.",
                    file=sys.stderr,
                )
                return 1
            if args.depth > 0:
                graph = load_graph_db(db_path)
                all_flows = load_flows_db(db_path)
                flows_by_id = {
                    f"sym:{f.file_path}:{f.symbol_name}:{f.start_line}": f
                    for f in all_flows
                }
                mermaid_text = generate_expanded_flow_diagram(
                    graph, flows_by_id, flows[0], depth=args.depth
                )
            else:
                mermaid_text = generate_control_flow_diagram(
                    flows[0],
                    max_nesting=abs(args.depth) if args.depth < 0 else None,
                )
            title = f"Control Flow: {flows[0].symbol_name}"
            metadata["symbol"] = flows[0].symbol_name
            metadata["file_path"] = flows[0].file_path
            metadata["start_line"] = flows[0].start_line
            metadata["depth"] = args.depth
        elif diagram_type == "class":
            graph = load_graph_db(db_path)
            mermaid_text = generate_class_diagram(graph)
            title = "UML Class Diagram"
        elif diagram_type == "structure":
            graph = load_graph_db(db_path)
            mermaid_text = generate_structure_diagram(
                graph,
                path_prefix=args.path,
                with_deps=args.with_deps,
            )
            title = "Repository Structure Diagram"
            if args.path:
                metadata["path"] = args.path
            metadata["with_deps"] = args.with_deps
        else:
            graph = load_graph_db(db_path)
            internal_only = not (args.include_external and not args.internal_only)
            mermaid_text = generate_dependency_flowchart(graph, internal_only=internal_only)
            title = "Dependency Graph"
            metadata["internal_only"] = internal_only
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    rendered = format_diagram_output(
        diagram_type=diagram_type,
        mermaid_text=mermaid_text,
        output_format=args.output_format,
        title=title,
        metadata=metadata,
    )

    if args.out is not None:
        target = (
            _default_output_path(repo_root, diagram_type, args.output_format, args.symbol)
            if args.out == "AUTO"
            else Path(args.out)
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            rendered + ("\n" if not rendered.endswith("\n") else ""),
            encoding="utf-8",
        )
        print(f"Wrote {diagram_type} diagram ({args.output_format}) -> {target}")
        return 0

    print(rendered)
    return 0
