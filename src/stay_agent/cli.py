from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer

from .agent import Agent
from .config import Settings
from .db import connect, seed
from .llm import DeepSeekClient, ScriptedLLM
from .report import load_report, write_markdown
from .runner import run_suite
from .tools import ToolRegistry

app = typer.Typer(help="stay-agent: hotel price monitoring agent with eval loop", no_args_is_help=True)


def _demo_script() -> list[dict[str, Any]]:
    return [
        {
            "tool_call": "search_hotels",
            "arguments": {
                "district": "南山区",
                "checkin": "2026-12-20",
                "checkout": "2026-12-22",
                "max_price": 500,
                "min_rating": 4.5,
                "limit": 3,
            },
        },
        {
            "final": "（脚本演示）已查询深圳南山区 2026-12-20 至 2026-12-22、"
            "每晚 500 元以内、评分 4.5 以上的酒店。价格与来源见 trace。"
        },
    ]


def _llm(settings: Settings, fake: bool, script: list[dict[str, Any]] | None = None):
    if fake:
        return ScriptedLLM(script or _demo_script())
    return DeepSeekClient(
        settings.deepseek_api_key,
        settings.deepseek_base_url,
        settings.model,
        settings.timeout_s,
    )


@app.command("seed")
def seed_db(
    db: str = typer.Option(None, "--db", help="override database path"),
    seed_file: str = typer.Option("data/seed_hotels.json", "--seed-file"),
) -> None:
    """Create the SQLite database and load synthetic hotel data."""
    settings = Settings()
    if db:
        settings.db_path = Path(db)
    settings.ensure_dirs()
    conn = connect(settings.database_path)
    try:
        seed(conn, seed_file)
    finally:
        conn.close()
    typer.echo(f"seeded: {settings.database_path}")


@app.command()
def run(
    message: str = typer.Argument(..., help="user request"),
    fake: bool = typer.Option(True, "--fake/--real", help="use the scripted LLM or DeepSeek"),
    script: str = typer.Option(None, "--script", help="JSON file with a scripted LLM trajectory"),
) -> None:
    """Run one task."""
    settings = Settings()
    settings.fake_llm = fake
    settings.ensure_dirs()
    conn = connect(settings.database_path)
    try:
        if not conn.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()["n"]:
            from .db import seed as do_seed

            do_seed(conn, settings.data_dir / "seed_hotels.json")
        tools = ToolRegistry(conn, settings.output_dir)
        script_data = json.loads(Path(script).read_text(encoding="utf-8")) if script else None
        agent = Agent(_llm(settings, fake, script_data), tools, settings)
        result = agent.run(message)
        typer.echo(result.answer or f"ERROR: {result.error}")
        typer.echo(
            f"steps={result.steps} cost=¥{result.cost_cny:.4f} "
            f"latency={result.latency_s:.2f}s trace={result.trace_path}"
        )
    finally:
        conn.close()


@app.command("eval")
def eval_suite(
    suite: str = typer.Option("scenarios", "--suite"),
    repeats: int = typer.Option(1, "--repeats", min=1, max=20),
    out: str = typer.Option("reports/eval.json", "--out"),
    fake: bool = typer.Option(True, "--fake/--real"),
) -> None:
    """Run a scenario suite and write a JSON report."""
    settings = Settings()
    settings.fake_llm = fake
    settings.ensure_dirs()
    conn = connect(settings.database_path)
    try:
        if not conn.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()["n"]:
            from .db import seed as do_seed

            do_seed(conn, settings.data_dir / "seed_hotels.json")

        def factory(scenario, repeat):
            faults = scenario.expected.get("faults") or {}
            tools = ToolRegistry(conn, settings.output_dir, faults=faults)
            script = scenario.script if fake else None
            return Agent(_llm(settings, fake, script), tools, settings)

        report, _ = run_suite(
            factory,
            suite,
            repeats=repeats,
            model="scripted" if fake else settings.model,
            out_path=out,
        )
        typer.echo(
            f"pass@1={report.pass_at_1:.1%} "
            f"CI={report.pass_at_1_ci[0]:.1%}-{report.pass_at_1_ci[1]:.1%} "
            f"pass^k={report.pass_at_k:.1%} "
            f"cost=¥{report.total_cost_cny:.4f} -> {out}"
        )
    finally:
        conn.close()


@app.command()
def report(
    input: str = typer.Option("reports/eval.json", "--input"),
    out: str = typer.Option("reports/eval.md", "--out"),
) -> None:
    """Render a JSON report as Markdown."""
    path = write_markdown(load_report(input), out)
    typer.echo(f"wrote: {path}")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
) -> None:
    """Run the FastAPI demo server."""
    import uvicorn

    uvicorn.run("stay_agent.api:app", host=host, port=port, reload=False)
