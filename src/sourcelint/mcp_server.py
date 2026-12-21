"""Model Context Protocol (MCP) server exposing SourceLint to AI agents.

Run ``sourcelint-mcp`` (stdio transport) and register it in an MCP client such as
Claude Desktop, Claude Code, Cursor or VS Code. Requires the optional extra::

    pip install "sourcelint[mcp]"

All scanning happens locally inside the server process; no data is sent anywhere.
"""

from __future__ import annotations

import sys
from typing import Any

from . import __version__, agent_tools

SERVER_INSTRUCTIONS = (
    "SourceLint checks local Excel/CSV Source Data for data-integrity anomalies before "
    "journal submission: duplicated or copy-shifted values, leftover seeded random numbers, "
    "GRIM/GRIMMER/SPRITE inconsistencies, summary rows that disagree with raw data, hidden or "
    "hardcoded spreadsheet cells, and journal readiness (Nature, Science, Cell Press, eLife). "
    "Use scan_source_data with a local file or folder path. "
    + agent_tools.PRESENTATION_GUIDANCE
)


def _server_class() -> Any:
    try:  # MCP Python SDK 2.x
        from mcp.server.mcpserver import MCPServer

        return MCPServer
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # MCP Python SDK 1.x

        return FastMCP


def build_server() -> Any:
    """Create the MCP server with all SourceLint tools registered."""
    server = _server_class()(name="sourcelint", instructions=SERVER_INSTRUCTIONS)

    @server.tool()
    def scan_source_data(
        path: str,
        preset: str | None = None,
        scale_min: int | None = None,
        scale_max: int | None = None,
        date_seeds: str | None = None,
        show_values: bool = False,
        max_findings: int = 50,
    ) -> dict[str, Any]:
        """Scan a local Excel/CSV Source Data file or folder for data-integrity anomalies.

        Args:
            path: Local .xlsx/.xlsm/.xls/.csv/.tsv file, or a folder scanned recursively.
            preset: Optional journal checklist: nature, science, cell or elife.
            scale_min: Integer scale lower bound for SPRITE checks (e.g. 1 for Likert 1-5).
            scale_max: Integer scale upper bound for SPRITE checks (e.g. 5 for Likert 1-5).
            date_seeds: Optional YYYYMMDD seed range for PRNG checks, e.g. "2024-2026".
            show_values: Include raw cell values in findings (off by default; keep off for unpublished data).
            max_findings: Maximum findings returned, most severe first.
        """
        return agent_tools.scan_source_data(
            path, preset, scale_min, scale_max, date_seeds, show_values, max_findings
        )

    @server.tool()
    def list_rules() -> dict[str, Any]:
        """List every SourceLint rule ID with title, default severity and rationale."""
        return agent_tools.list_rules()

    @server.tool()
    def explain_rule(rule_id: str) -> dict[str, Any]:
        """Explain one SourceLint rule (e.g. SL-DUP-001) and the recommended human check."""
        return agent_tools.explain_rule(rule_id)

    @server.tool()
    def write_report(
        path: str,
        output_path: str,
        format: str | None = None,  # noqa: A002 - user-facing parameter name
        preset: str | None = None,
        show_values: bool = False,
    ) -> dict[str, Any]:
        """Scan a local Source Data file or folder and write a full report file for the user.

        Args:
            path: Local Source Data file or folder to scan.
            output_path: Report file path; format inferred from .md/.html/.json/.pdf suffix.
            format: Optional explicit format: md, html, json or pdf.
            preset: Optional journal checklist: nature, science, cell or elife.
            show_values: Include raw cell values in the report (off by default).
        """
        return agent_tools.write_report_file(path, output_path, format, preset, show_values)

    return server


def main() -> int:
    """Entry point for the ``sourcelint-mcp`` console script (stdio transport)."""
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-V"):
        print(f"sourcelint-mcp {__version__}")
        return 0
    try:
        server = build_server()
    except ImportError:
        print(
            "sourcelint-mcp requires the MCP Python SDK (Python >= 3.10).\n"
            'Install it with: pip install "sourcelint[mcp]"',
            file=sys.stderr,
        )
        return 1
    server.run()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
