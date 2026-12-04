"""Command-line entrypoint for CodeLens-Local."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from codelens import __version__
from codelens.ast_models import ParsedFile
from codelens.diagrammer import (
    format_diagram_output,
    generate_class_diagram,
    generate_control_flow_diagram,
    generate_dependency_flowchart,
    generate_expanded_flow_diagram,
    generate_structure_diagram,
)
from codelens.graph_store import (
    load_flows_db,
    load_graph_db,
    query_k_hop,
    save_graph_db,
)
from codelens.parsers.c_cpp_parser import parse_c_cpp_file
from codelens.parsers.libclang_enricher import enrich_parsed_files
from codelens.parsers.python_parser import parse_python_file
from codelens.scanner import scan_repository


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="codelens",
        description=(
            "CodeLens-Local: Air-gapped codebase understanding and documentation "
            "engine for C, C++, and Python."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command")

    scan_parser = subparsers.add_parser(
        "scan",
        help="Scan a repository for C, C++, and Python source files.",
    )
    scan_parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    scan_parser.add_argument(
        "--include-tests",
        action="store_true",
        help="Include test directories (tests/, test/), which are ignored by default.",
    )
    scan_parser.add_argument(
        "--json",
        action="store_true",
        help="Output discovered files as JSON.",
    )

    symbols_parser = subparsers.add_parser(
        "symbols",
        help="Extract AST symbols and imports from supported source files.",
    )
    symbols_parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    symbols_parser.add_argument(
        "--include-tests",
        action="store_true",
        help="Include test directories (tests/, test/), which are ignored by default.",
    )
    symbols_parser.add_argument(
        "--json",
        action="store_true",
        help="Output extracted symbols as JSON.",
    )

    index_parser = subparsers.add_parser(
        "index",
        help="Build and persist the AST + dependency graph in .codelens/graph.db.",
    )
    index_parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    index_parser.add_argument(
        "--include-tests",
        action="store_true",
        help="Include test directories (tests/, test/), which are ignored by default.",
    )
    index_parser.add_argument(
        "--json",
        action="store_true",
        help="Output graph summary statistics as JSON.",
    )

    graph_parser = subparsers.add_parser(
        "graph",
        help="Query nodes and k-hop neighbors from .codelens/graph.db.",
    )
    graph_parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    graph_parser.add_argument(
        "--query",
        "-q",
        default=None,
        help="Symbol name, qualified name, file path, or node ID to inspect.",
    )
    graph_parser.add_argument(
        "--hops",
        type=int,
        default=1,
        help="Number of k-hop neighbor steps to expand (default: 1).",
    )
    graph_parser.add_argument(
        "--include-external",
        action="store_true",
        help="Include external stdlib/third-party nodes (omitted by default).",
    )
    graph_parser.add_argument(
        "--json",
        action="store_true",
        help="Output graph query results as JSON.",
    )

    flow_parser = subparsers.add_parser(
        "flow",
        help="Inspect extracted control-flow sequences from .codelens/graph.db.",
    )
    flow_parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    flow_parser.add_argument(
        "--symbol",
        "-s",
        default=None,
        help="Filter control-flow sequences by function or method name.",
    )
    flow_parser.add_argument(
        "--json",
        action="store_true",
        help="Output control-flow sequences as JSON.",
    )

    diagram_parser = subparsers.add_parser(
        "diagram",
        help="Generate deterministic Mermaid/MD/JSON diagrams from .codelens/graph.db.",
    )
    diagram_parser.add_argument(
        "repo_path",
        nargs="?",
        default=".",
        help="Path to the repository root (defaults to current directory).",
    )
    diagram_parser.add_argument(
        "--type",
        "-t",
        dest="diagram_type",
        choices=["class", "deps", "flow", "structure"],
        default="class",
        help="Diagram type: class, deps, flow, or structure (folder/file/symbols).",
    )
    diagram_parser.add_argument(
        "--symbol",
        "-s",
        default=None,
        help="Target function or method name (required for --type flow).",
    )
    diagram_parser.add_argument(
        "--depth",
        type=int,
        default=0,
        help=(
            "For --type flow: 0=full function, >0=expand called functions N hops, "
            "<0=cap nesting depth to |N|."
        ),
    )
    diagram_parser.add_argument(
        "--path",
        default=None,
        help="For --type structure, restrict to files under this folder prefix.",
    )
    diagram_parser.add_argument(
        "--with-deps",
        action="store_true",
        help="For --type structure, overlay internal import/include arrows.",
    )
    diagram_parser.add_argument(
        "--format",
        "-f",
        dest="output_format",
        choices=["mermaid", "md", "json"],
        default="mermaid",
        help="Output format (default: mermaid).",
    )
    diagram_parser.add_argument(
        "--include-external",
        action="store_true",
        help="For --type deps, include external stdlib/third-party nodes (omitted by default).",
    )
    diagram_parser.add_argument(
        "--internal-only",
        action="store_true",
        help="(Default behavior) Omit external stdlib/third-party nodes.",
    )
    diagram_parser.add_argument(
        "--out",
        default=None,
        help="Optional file path to write the generated output to.",
    )

    return parser


def _parse_repository(repo_path: str, include_tests: bool = False) -> list[ParsedFile]:
    """Scan and parse all supported source files in a repository."""
    root = Path(repo_path).resolve()
    files = scan_repository(root, include_tests=include_tests)
    parsed_files: list[ParsedFile] = []
    for item in files:
        rel = item.relative_path.as_posix()
        if item.language == "python":
            parsed_files.append(parse_python_file(item.path, display_path=rel))
        elif item.language in ("c", "cpp"):
            parsed_files.append(
                parse_c_cpp_file(item.path, language=item.language, display_path=rel)
            )
    enriched, _ = enrich_parsed_files(root, parsed_files)
    return enriched


def _cmd_scan(repo_path: str, include_tests: bool, as_json: bool) -> int:
    """Execute the `codelens scan` subcommand."""
    try:
        files = scan_repository(Path(repo_path), include_tests=include_tests)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if as_json:
        payload = [
            {
                "relative_path": item.relative_path.as_posix(),
                "language": item.language,
            }
            for item in files
        ]
        print(json.dumps(payload, indent=2))
        return 0

    for item in files:
        print(f"[{item.language}] {item.relative_path.as_posix()}")
    print(f"\nTotal: {len(files)} file(s)")
    return 0


def _cmd_symbols(repo_path: str, include_tests: bool, as_json: bool) -> int:
    """Execute the `codelens symbols` subcommand."""
    try:
        parsed_files = _parse_repository(repo_path, include_tests=include_tests)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps([pf.to_dict() for pf in parsed_files], indent=2))
        return 0

    total_symbols = 0
    for pf in parsed_files:
        print(f"{pf.file_path} ({pf.language})")
        for imp in pf.imports:
            print(f"  import {imp.target} ({pf.file_path}:{imp.line})")
        for sym in pf.symbols:
            total_symbols += 1
            owner = f"{sym.parent}." if sym.parent else ""
            params = (
                f"({', '.join(sym.parameters)})"
                if sym.kind in ("function", "method")
                else ""
            )
            ret = f" -> {sym.return_type}" if sym.return_type else ""
            print(
                f"  [{sym.kind}] {owner}{sym.name}{params}{ret} "
                f"({sym.file_path}:{sym.start_line}-{sym.end_line})"
            )

    print(f"\nTotal: {total_symbols} symbol(s) across {len(parsed_files)} file(s)")
    return 0


def _cmd_index(repo_path: str, include_tests: bool, as_json: bool) -> int:
    """Execute the `codelens index` subcommand."""
    root = Path(repo_path).resolve()
    try:
        parsed_files = _parse_repository(repo_path, include_tests=include_tests)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    db_path = root / ".codelens" / "graph.db"
    stats = save_graph_db(db_path, parsed_files)

    if as_json:
        print(
            json.dumps(
                {
                    "db_path": str(stats.db_path),
                    "file_count": stats.file_count,
                    "node_count": stats.node_count,
                    "edge_count": stats.edge_count,
                    "edge_counts_by_kind": stats.edge_counts_by_kind,
                },
                indent=2,
            )
        )
        return 0

    print(f"Indexed {stats.file_count} file(s) -> {stats.db_path}")
    print(f"Nodes: {stats.node_count} | Edges: {stats.edge_count}")
    for kind, count in stats.edge_counts_by_kind.items():
        print(f"  {kind}: {count}")
    return 0


def _cmd_graph(
    repo_path: str,
    query: str | None,
    hops: int,
    include_external: bool,
    as_json: bool,
) -> int:
    """Execute the `codelens graph` subcommand."""
    db_path = Path(repo_path).resolve() / ".codelens" / "graph.db"
    try:
        graph = load_graph_db(db_path)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if query is None:
        summary = {
            "db_path": str(db_path),
            "node_count": graph.number_of_nodes(),
            "edge_count": graph.number_of_edges(),
        }
        if as_json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"Graph: {db_path}")
            print(f"Nodes: {summary['node_count']} | Edges: {summary['edge_count']}")
        return 0

    try:
        result = query_k_hop(
            graph,
            query=query,
            hops=hops,
            include_external=include_external,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    if not result["seeds"]:
        print(f"No matching nodes found for {query!r}.")
        return 0

    print(f"Query: {query!r} (hops={hops}) -> {len(result['seeds'])} seed(s)")
    print("Nodes:")
    for node in result["nodes"]:
        loc = f" ({node['file_path']}:{node['start_line']})" if node.get("file_path") else ""
        print(f"  [{node['kind']}] {node['id']}{loc}")
    print("Edges:")
    for edge in result["edges"]:
        print(f"  {edge['src']} --[{edge['kind']}]--> {edge['dst']}")
    return 0


def _cmd_flow(repo_path: str, symbol: str | None, as_json: bool) -> int:
    """Execute the `codelens flow` subcommand."""
    db_path = Path(repo_path).resolve() / ".codelens" / "graph.db"
    try:
        flows = load_flows_db(db_path, symbol_name=symbol)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps([f.to_dict() for f in flows], indent=2))
        return 0

    if not flows:
        msg = f"No control-flow entries found for {symbol!r}." if symbol else "No control-flow entries found."
        print(msg)
        return 0

    for flow in flows:
        print(f"{flow.symbol_name} ({flow.file_path}:{flow.start_line})")
        if not flow.steps:
            print("  (empty body)")
            continue
        for step in flow.steps:
            print(f"  L{step.line}: [{step.kind}] {step.label}")
    return 0


def _cmd_diagram(
    repo_path: str,
    diagram_type: str,
    symbol: str | None,
    depth: int,
    output_format: str,
    include_external: bool,
    path_prefix: str | None,
    with_deps: bool,
    out_path: str | None,
) -> int:
    """Execute the `codelens diagram` subcommand."""
    db_path = Path(repo_path).resolve() / ".codelens" / "graph.db"
    metadata: dict[str, object] = {"diagram_type": diagram_type}

    try:
        if diagram_type == "flow":
            if not symbol:
                print("Error: --symbol is required when --type flow is selected.", file=sys.stderr)
                return 1
            flows = load_flows_db(db_path, symbol_name=symbol)
            if not flows:
                print(f"Error: No control-flow entry found for symbol {symbol!r}.", file=sys.stderr)
                return 1
            if depth > 0:
                graph = load_graph_db(db_path)
                all_flows = load_flows_db(db_path)
                flows_by_id = {
                    f"sym:{f.file_path}:{f.symbol_name}:{f.start_line}": f
                    for f in all_flows
                }
                mermaid_text = generate_expanded_flow_diagram(
                    graph, flows_by_id, flows[0], depth=depth
                )
            else:
                mermaid_text = generate_control_flow_diagram(
                    flows[0],
                    max_nesting=abs(depth) if depth < 0 else None,
                )
            title = f"Control Flow: {flows[0].symbol_name}"
            metadata["symbol"] = flows[0].symbol_name
            metadata["file_path"] = flows[0].file_path
            metadata["start_line"] = flows[0].start_line
            metadata["depth"] = depth
        elif diagram_type == "class":
            graph = load_graph_db(db_path)
            mermaid_text = generate_class_diagram(graph)
            title = "UML Class Diagram"
        elif diagram_type == "structure":
            graph = load_graph_db(db_path)
            mermaid_text = generate_structure_diagram(
                graph,
                path_prefix=path_prefix,
                with_deps=with_deps,
            )
            title = "Repository Structure Diagram"
            if path_prefix:
                metadata["path"] = path_prefix
            metadata["with_deps"] = with_deps
        else:
            graph = load_graph_db(db_path)
            internal_only = not include_external
            mermaid_text = generate_dependency_flowchart(graph, internal_only=internal_only)
            title = "Dependency Graph"
            metadata["internal_only"] = internal_only
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    rendered = format_diagram_output(
        diagram_type=diagram_type,
        mermaid_text=mermaid_text,
        output_format=output_format,
        title=title,
        metadata=metadata,
    )

    if out_path:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + ("\n" if not rendered.endswith("\n") else ""), encoding="utf-8")
        print(f"Wrote {diagram_type} diagram ({output_format}) -> {target}")
        return 0

    print(rendered)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CodeLens-Local CLI and return an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "scan":
        return _cmd_scan(args.repo_path, args.include_tests, args.json)
    if args.command == "symbols":
        return _cmd_symbols(args.repo_path, args.include_tests, args.json)
    if args.command == "index":
        return _cmd_index(args.repo_path, args.include_tests, args.json)
    if args.command == "graph":
        return _cmd_graph(
            args.repo_path,
            args.query,
            args.hops,
            args.include_external,
            args.json,
        )
    if args.command == "flow":
        return _cmd_flow(args.repo_path, args.symbol, args.json)
    if args.command == "diagram":
        return _cmd_diagram(
            args.repo_path,
            args.diagram_type,
            args.symbol,
            args.depth,
            args.output_format,
            args.include_external and not args.internal_only,
            args.path,
            args.with_deps,
            args.out,
        )

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
