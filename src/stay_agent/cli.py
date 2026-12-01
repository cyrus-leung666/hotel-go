from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Any

import typer

from .agent import Agent
from .calibration import (
    load_results,
    load_rows,
    load_trace_results,
    run_calibration,
    select_judge_samples,
    write_calibration_json,
    write_calibration_markdown,
    write_label_csv,
    write_pair_csv,
)
from .config import Settings
from .db import connect, init_db, seed
from .gate import compare_reports as gate_compare
from .gate import write_gate_markdown
from .judge import LLMJudge, PairwiseJudge
from .llm import DeepSeekClient, ScriptedLLM
from .product.cache import ProviderCache
from .product.models import TripBrief
from .product.quota import QuotaLedger
from .product.render import render_card_html
from .product.service import ResearchService, snapshot_as_of
from .report import load_report, write_markdown
from .runner import run_suite
from .scenarios import load_suite
from .sources import build_sources
from .sources.base import SourceError
from .tools import ToolRegistry

app = typer.Typer(help="stay-agent: hotel price monitoring agent with eval loop", no_args_is_help=True)

cache_app = typer.Typer(name="cache", help="Provider cache and quota utilities.")


@cache_app.command("stats")
def cache_stats(
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
) -> None:
    """Show cache entries and this month's quota usage."""
    settings = Settings()
    try:
        stats = {
            "cache": ProviderCache(settings.cache_db_path).stats(),
            "quota": QuotaLedger.from_settings(settings).stats(),
        }
    except (sqlite3.Error, OSError) as exc:
        typer.echo(
            f"cache stats unavailable: {type(exc).__name__}: {exc}", err=True
        )
        raise typer.Exit(code=1) from exc
    if as_json:
        typer.echo(json.dumps(stats, ensure_ascii=False, indent=2))
        return
    quota = stats["quota"]
    typer.echo(f"period {quota['period']}  synced_at {quota['synced_at'] or '-'}")
    for item in quota["providers"]:
        budget = item["budget"] if item["budget"] is not None else "-"
        typer.echo(
            f"{item['provider']:<10} used={item['used']:<4} budget={budget} "
            f"cost=¥{item['cost_cny']}"
        )
    daily = quota["daily"]["research"]
    typer.echo(f"research today {daily['used']}/{daily['cap']}")
    cache = stats["cache"]
    typer.echo(
        f"cache entries={cache['entries']} fresh={cache['fresh']} stale={cache['stale']}"
    )


app.add_typer(cache_app, name="cache")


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
    source: str = typer.Option(None, "--source", help="synthetic | live | replay"),
    snapshot: str = typer.Option(None, "--snapshot", help="snapshot id for live recording or replay"),
    record: bool = typer.Option(False, "--record", help="record live responses into the snapshot"),
) -> None:
    """Run one task."""
    settings = Settings()
    settings.fake_llm = fake
    if source:
        settings.data_source = source
    if snapshot:
        settings.snapshot_id = snapshot
    settings.record_snapshot = record
    settings.ensure_dirs()
    conn = connect(settings.database_path)
    init_db(conn)
    try:
        if not conn.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()["n"]:
            seed(conn, settings.data_dir / "seed_hotels.json")
        tools = ToolRegistry(
            conn,
            settings.output_dir,
            sources=build_sources(settings),
        )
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
    results_out: str = typer.Option(None, "--results-out", help="JSONL with every scenario result"),
    fake: bool = typer.Option(True, "--fake/--real"),
    source: str = typer.Option(None, "--source", help="synthetic | live | replay"),
    snapshot: str = typer.Option(None, "--snapshot", help="snapshot id for live recording or replay"),
    record: bool = typer.Option(False, "--record", help="record live responses into the snapshot"),
) -> None:
    """Run a scenario suite and write a JSON report."""
    settings = Settings()
    settings.fake_llm = fake
    if source:
        settings.data_source = source
    if snapshot:
        settings.snapshot_id = snapshot
    settings.record_snapshot = record
    settings.ensure_dirs()
    conn = connect(settings.database_path)
    init_db(conn)
    try:
        if not conn.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()["n"]:
            seed(conn, settings.data_dir / "seed_hotels.json")
        sources = build_sources(settings)

        def factory(scenario, repeat):
            faults = scenario.expected.get("faults") or {}
            tools = ToolRegistry(
                conn,
                settings.output_dir,
                faults=faults,
                sources=sources,
            )
            script = scenario.script if fake else None
            return Agent(_llm(settings, fake, script), tools, settings)

        report, results = run_suite(
            factory,
            suite,
            repeats=repeats,
            model="scripted" if fake else settings.model,
            out_path=out,
        )
        if results_out:
            path = Path(results_out)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", encoding="utf-8") as fh:
                for row in results:
                    fh.write(
                        json.dumps(row.model_dump(), ensure_ascii=False, default=str) + "\n"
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


@app.command("compare")
def compare(
    baseline: str = typer.Option("baselines/core.json", "--baseline"),
    current: str = typer.Option("reports/eval.json", "--current"),
    tolerance: float = typer.Option(0.0, "--tolerance", min=0.0, max=1.0),
    max_cost_per_task: float = typer.Option(0.05, "--max-cost-per-task", min=0.0),
    out: str = typer.Option("reports/gate.md", "--out"),
) -> None:
    """Compare a current report with a locked baseline; exit 1 on regression."""
    result = gate_compare(
        load_report(baseline),
        load_report(current),
        tolerance=tolerance,
        max_cost_per_task_cny=max_cost_per_task,
    )
    path = write_gate_markdown(result, out)
    typer.echo(
        f"gate={'PASS' if result.passed else 'FAIL'} "
        f"checks={len(result.checks)} new_failures={len(result.new_failures)} -> {path}"
    )
    if not result.passed:
        raise typer.Exit(code=1)


@app.command("judge-samples")
def judge_samples(
    results: str = typer.Option(None, "--results", help="JSONL from eval --results-out"),
    traces: str = typer.Option(None, "--traces", help="trace directory, e.g. traces/"),
    report: str = typer.Option(None, "--report", help="eval report used to mark failures"),
    before: str = typer.Option(None, "--before", help="only traces before this ISO timestamp"),
    suite: str = typer.Option("scenarios", "--suite"),
    out: str = typer.Option("data/judge/labels.csv", "--out"),
    pairs_out: str = typer.Option("data/judge/pairs.csv", "--pairs-out"),
    n: int = typer.Option(20, "--n", min=1, max=100),
) -> None:
    """Build human-label CSVs from eval results or trace files."""
    scenarios = {scenario.id: scenario for scenario in load_suite(suite)}
    if results:
        rows = load_results(results)
    elif traces:
        if not report:
            raise typer.BadParameter("--report is required with --traces")
        eval_report = load_report(report)
        failure_ids = {item["scenario_id"] for item in eval_report.failures}
        rows = load_trace_results(
            traces,
            scenarios,
            failure_ids=failure_ids,
            model=eval_report.model,
            before=before,
        )
    else:
        raise typer.BadParameter("one of --results or --traces is required")

    selected = select_judge_samples(rows, scenarios, n=n)
    labels = write_label_csv(selected, out)
    pairs = write_pair_csv(selected, pairs_out)
    typer.echo(f"samples={len(selected)} -> {labels}; pairs -> {pairs}")


@app.command()
def calibrate(
    input: str = typer.Option("data/judge/labels.csv", "--input"),
    pairs: str = typer.Option(None, "--pairs"),
    out: str = typer.Option("reports/judge-calibration.json", "--out"),
    md: str = typer.Option("reports/judge-calibration.md", "--md"),
    real: bool = typer.Option(False, "--real", help="use DeepSeek as the judge"),
) -> None:
    """Calibrate the LLM judge against human scores."""
    if not real:
        raise typer.BadParameter("calibration requires --real (LLM judge)")
    settings = Settings()
    llm = DeepSeekClient(
        settings.deepseek_api_key,
        settings.deepseek_base_url,
        settings.model,
        settings.timeout_s,
    )
    rows = load_rows(input)
    pair_rows = load_rows(pairs) if pairs else []
    result = run_calibration(
        rows,
        LLMJudge(llm),
        pairs=pair_rows,
        pair_judge=PairwiseJudge(llm) if pair_rows else None,
    )
    write_calibration_json(result, out)
    write_calibration_markdown(result, md)
    metrics = result["metrics"]
    typer.echo(
        f"n={result['n']} spearman={metrics['spearman']:.4f} "
        f"icc={metrics['icc_1_1']:.4f} "
        f"qwk={metrics['quadratic_weighted_kappa']} -> {out}"
    )


PRODUCT_SOURCES = ("live", "replay")


def _validate_research_options(
    *,
    fake: bool,
    source: str,
    snapshot: str | None,
    record: bool,
    settings: Settings,
) -> None:
    """Reject ambiguous product modes before any provider or LLM is built."""
    if source not in PRODUCT_SOURCES:
        raise typer.BadParameter(
            f"unsupported source {source!r}; use {' or '.join(PRODUCT_SOURCES)}"
        )
    if source == "replay":
        if not snapshot:
            raise typer.BadParameter("--source replay requires --snapshot")
        if record:
            raise typer.BadParameter("--record is only valid with --source live")
        if not fake:
            raise typer.BadParameter("--source replay only supports --fake (offline)")
    if source == "live":
        if record and not snapshot:
            raise typer.BadParameter("--record requires --snapshot")
        if snapshot and not record:
            raise typer.BadParameter("--snapshot requires --record in live mode")
    if not fake and not settings.deepseek_api_key:
        raise typer.BadParameter("--real requires STAY_DEEPSEEK_API_KEY")


@app.command("research")
def research(
    brief: str = typer.Option(..., "--brief", help="JSON file with a trip brief"),
    out: str = typer.Option(None, "--out", help="write research result JSON here"),
    fake: bool = typer.Option(True, "--fake/--real", help="template card or DeepSeek"),
    source: str = typer.Option("live", "--source", help="live | replay"),
    snapshot: str = typer.Option(None, "--snapshot", help="snapshot id"),
    record: bool = typer.Option(False, "--record", help="record live responses"),
) -> None:
    """Run one product research job for a trip brief."""
    settings = Settings()
    _validate_research_options(
        fake=fake,
        source=source,
        snapshot=snapshot,
        record=record,
        settings=settings,
    )
    settings.fake_llm = fake
    settings.data_source = source
    if snapshot:
        settings.snapshot_id = snapshot
    settings.record_snapshot = record

    try:
        payload = json.loads(Path(brief).read_text(encoding="utf-8"))
    except OSError as exc:
        raise typer.BadParameter(f"cannot read brief {brief!r}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"invalid brief JSON: {exc}") from exc
    validation_context = None
    if source == "replay":
        pinned = snapshot_as_of(settings)
        if pinned is not None:
            validation_context = {"today": pinned}
    try:
        trip = TripBrief.model_validate(payload, context=validation_context)
    except Exception as exc:  # noqa: BLE001 - surface as CLI error
        raise typer.BadParameter(str(exc)) from exc

    try:
        outcome = ResearchService(settings).research(trip)
    except (ValueError, SourceError) as exc:
        raise typer.BadParameter(str(exc)) from exc

    data = {
        "status": outcome.status,
        "source": source,
        "snapshot": snapshot,
        "card": (
            outcome.card.model_dump(mode="json")
            if outcome.card is not None
            else None
        ),
        "steps": [asdict(step) for step in outcome.steps],
        "error": outcome.error,
        "next_action": outcome.next_action,
    }
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        card_id = outcome.card.card_id if outcome.card else "-"
        typer.echo(f"status={outcome.status} card={card_id} -> {path}")
    else:
        typer.echo(text)
    if outcome.status == "failed":
        raise typer.Exit(code=1)


@app.command("render")
def render(
    card: str = typer.Option(..., "--card", help="research result or decision card JSON"),
    out: str = typer.Option(..., "--out", help="write HTML here"),
    base_url: str = typer.Option(None, "--base-url", help="prefix for relative /go links"),
) -> None:
    """Render a decision card JSON as a self-contained HTML page."""
    try:
        payload = json.loads(Path(card).read_text(encoding="utf-8"))
    except OSError as exc:
        raise typer.BadParameter(f"cannot read card {card!r}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"invalid card JSON: {exc}") from exc
    try:
        html_text = render_card_html(payload, base_url=base_url)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_text, encoding="utf-8")
    typer.echo(f"wrote: {path}")


@app.command("web")
def web(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
    reload: bool = typer.Option(False, "--reload"),
) -> None:
    """Run the product web API (FastAPI)."""
    import uvicorn

    uvicorn.run(
        "stay_agent.web.api:create_app",
        factory=True,
        host=host,
        port=port,
        reload=reload,
    )


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
) -> None:
    """Run the FastAPI demo server."""
    import uvicorn

    uvicorn.run("stay_agent.api:app", host=host, port=port, reload=False)
