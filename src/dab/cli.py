"""Command line interface:  dab init-db | ask | ingest | serve | mcp"""

from __future__ import annotations

import argparse
import json
import sys

from .config import ROUTING_POLICIES, Settings
from .errors import DabError


def _cmd_init_db(args, s: Settings) -> int:
    from .sample_data import build_sample_db

    path = build_sample_db(s.db_path, force=args.force)
    print(f"Sample database ready at {path}")
    return 0


def _cmd_ask(args, s: Settings) -> int:
    from .agent import Analyst
    from .sample_data import build_sample_db

    if not s.db_path.exists():
        build_sample_db(s.db_path)
    result = Analyst(s).run(args.question)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, default=str))
        return 0
    print(result.report)
    u = result.usage
    print(
        f"\n--\nstatus={result.status} verified={result.verified} llm_calls={u['llm_calls']} "
        f"escalations={result.escalations} cost=${u['cost_usd']:.4f} latency={u['latency_s']}s run={result.run_id}"
    )
    for chart in result.charts:
        print(f"chart: {chart}")
    return 0 if result.status in ("ok", "partial") else 2


def _cmd_ingest(args, s: Settings) -> int:
    from .ingest import ingest_csv

    info = ingest_csv(s.db_path, args.csv, args.table or args.csv.rsplit("/", 1)[-1].rsplit(".", 1)[0], replace=args.replace)
    print(f"Loaded {info['rows']} rows into table {info['table']} with columns {info['columns']}")
    return 0


def _cmd_serve(args, s: Settings) -> int:
    import uvicorn

    uvicorn.run("dab.api.app:app", host=args.host, port=args.port, reload=False)
    return 0


def _cmd_mcp(args, s: Settings) -> int:
    from .mcp_server.server import build_server

    build_server(s).run()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="dab", description="Data Analyst Agent")
    p.add_argument("--policy", choices=ROUTING_POLICIES, help="override DAB_ROUTING_POLICY")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("init-db", help="create the synthetic sample database")
    a.add_argument("--force", action="store_true")
    a.set_defaults(fn=_cmd_init_db)

    a = sub.add_parser("ask", help="ask a question")
    a.add_argument("question")
    a.add_argument("--json", action="store_true", help="print the full result as JSON")
    a.set_defaults(fn=_cmd_ask)

    a = sub.add_parser("ingest", help="load a CSV into the database")
    a.add_argument("csv")
    a.add_argument("--table")
    a.add_argument("--replace", action="store_true")
    a.set_defaults(fn=_cmd_ingest)

    a = sub.add_parser("serve", help="run the FastAPI server")
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8000)
    a.set_defaults(fn=_cmd_serve)

    a = sub.add_parser("mcp", help="run the MCP server over stdio")
    a.set_defaults(fn=_cmd_mcp)

    args = p.parse_args(argv)
    s = Settings.from_env()
    if args.policy:
        s = s.with_(routing_policy=args.policy)
    try:
        return args.fn(args, s)
    except DabError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
