"""MCP server: exposes the guarded data tools to any MCP client (Claude Desktop, Claude Code, IDEs).

Run over stdio:   python -m dab.mcp_server.server
Claude Desktop config example is in the README.
"""

from __future__ import annotations

import json

try:  # mcp >= 2.0 renamed FastMCP to MCPServer; the decorator API is the same
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

from ..agent import Analyst
from ..config import Settings
from ..errors import DabError
from ..tools import SQLTool, make_chart, schema_text


def build_server(settings: Settings | None = None) -> FastMCP:
    s = settings or Settings.from_env()
    mcp = FastMCP("data-analyst")
    sql = SQLTool(s.db_path, s.sql_timeout_s)

    @mcp.tool()
    def describe_schema() -> str:
        """Describe every table and column in the connected database."""
        return schema_text(s.db_path)

    @mcp.tool()
    def run_sql(query: str, max_rows: int = 50) -> str:
        """Run ONE read-only SELECT query. Writes, PRAGMA, ATTACH and multiple statements are rejected."""
        try:
            return sql.run(query).to_text(max(1, min(max_rows, 500)))
        except DabError as e:
            return f"ERROR: {e}"

    @mcp.tool()
    def chart_from_sql(query: str, kind: str, x: str, y: str, title: str) -> str:
        """Run a SELECT and render a bar/line/barh chart PNG. Returns the file path."""
        try:
            res = sql.run(query)
            out = s.output_dir / f"mcp_{abs(hash(query)) % 10**8}.png"
            return str(make_chart(res.columns, res.rows, kind=kind, x=x, y=y, title=title, out_path=out))
        except DabError as e:
            return f"ERROR: {e}"

    @mcp.tool()
    def analyze(question: str) -> str:
        """Run the full planner/executor/verifier agent and return its markdown report plus usage."""
        try:
            r = Analyst(s).run(question)
        except DabError as e:
            return f"ERROR: {e}"
        return r.report + "\n\n" + json.dumps({"status": r.status, "verified": r.verified, **r.usage})

    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
