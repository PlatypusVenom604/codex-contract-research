#!/usr/bin/env python3
"""Main entry point for the contract research pipeline.

Usage:
    python scripts/run_monthly.py
    python scripts/run_monthly.py --dry-run
    python scripts/run_monthly.py --recipients "Lockheed Martin,Raytheon,Northrop Grumman"
    python scripts/run_monthly.py --days-back 60 --min-amount 500000
    python scripts/run_monthly.py --resume abc12345
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
from loguru import logger
from rich.console import Console
from rich.table import Table

from observability.logger import setup_logger
from orchestrator.coordinator import PipelineCoordinator

load_dotenv("config/secrets.env")
load_dotenv(".env")

console = Console()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Codex Contract Research Pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run pipeline without LLM calls; use minimal data for testing",
    )
    parser.add_argument(
        "--recipients",
        type=str,
        default="",
        help="Comma-separated list of contractor names to research",
    )
    parser.add_argument(
        "--recipients-file",
        type=str,
        default=None,
        help="Path to a file with one contractor name per line (supports names with commas)",
    )
    parser.add_argument(
        "--days-back",
        type=int,
        default=30,
        help="Number of days of history to fetch (default: 30)",
    )
    parser.add_argument(
        "--min-amount",
        type=float,
        default=100_000,
        help="Minimum award amount in USD (default: 100000)",
    )
    parser.add_argument(
        "--resume",
        type=str,
        default=None,
        help="Resume a previous run by run_id",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="outputs",
        help="Output directory (default: outputs)",
    )
    parser.add_argument(
        "--db-path",
        type=str,
        default="db/research.duckdb",
        help="DuckDB path (default: db/research.duckdb)",
    )
    return parser.parse_args()


def print_summary(context: dict) -> None:
    """Print a rich summary table after pipeline completion."""
    console.print("\n[bold green]Pipeline Complete![/bold green]\n")

    # Metrics table
    metrics = context.get("metrics", {})
    table = Table(title="Pipeline Metrics", show_header=True, header_style="bold blue")
    table.add_column("Metric", style="cyan", width=35)
    table.add_column("Value", style="white")

    table.add_row("Run ID", context.get("run_id", "unknown"))
    table.add_row("Awards Fetched", str(len(context.get("awards", []))))
    table.add_row("Entities Resolved", str(len(context.get("entities", []))))
    table.add_row("Public Companies", str(sum(1 for e in context.get("entities", []) if e.get("is_public"))))
    table.add_row("Validation Issues", str(len(context.get("validations", []))))
    table.add_row("Anomalies", str(len(context.get("anomalies", []))))
    table.add_row("API Calls", str(metrics.get("total_api_calls", 0)))
    table.add_row("LLM Calls", str(metrics.get("llm_calls", 0)))
    table.add_row("LLM Cost ($)", f"${metrics.get('estimated_llm_cost_usd', 0):.4f}")
    table.add_row("Duration (s)", str(metrics.get("elapsed_seconds", 0)))

    if context.get("excel_path"):
        table.add_row("Excel Report", context["excel_path"])
    if context.get("brief_path"):
        table.add_row("Brief Report", context["brief_path"])

    console.print(table)

    # Top contractors
    summary = context.get("summary", {})
    top = summary.get("top_contractors", [])[:5]
    if top:
        console.print("\n[bold]Top 5 Contractors:[/bold]")
        for i, c in enumerate(top):
            console.print(
                f"  {i+1}. [cyan]{c['name'][:40]}[/cyan] — "
                f"[green]${c['total_value']:,.0f}[/green] "
                f"({c['award_count']} awards)"
            )

    errors = context.get("errors", [])
    if errors:
        console.print(f"\n[yellow]Warnings: {len(errors)} agent errors occurred[/yellow]")
        for err in errors[:3]:
            console.print(f"  - {err.get('agent')}: {err.get('error', '')[:100]}")


async def main() -> int:
    args = parse_args()

    # Parse recipients
    recipients: list[str] = []
    if getattr(args, "recipients_file", None):
        with open(args.recipients_file) as f:
            recipients = [line.strip() for line in f if line.strip()]
    elif args.recipients:
        recipients = [r.strip() for r in args.recipients.split(",") if r.strip()]

    # Setup logging
    from datetime import datetime
    run_label = args.resume or datetime.now().strftime("%Y%m%d_%H%M%S")
    setup_logger(run_id=run_label, audit_dir=str(Path(args.output_dir) / "audit"))

    console.print(f"\n[bold blue]Codex Contract Research Pipeline[/bold blue]")
    console.print(f"  Mode: {'DRY RUN' if args.dry_run else 'LIVE'}")
    console.print(f"  Recipients: {recipients or '(broad search)'}")
    console.print(f"  Days back: {args.days_back}")
    console.print(f"  Min amount: ${args.min_amount:,.0f}\n")

    if args.dry_run:
        console.print("[yellow]DRY RUN: LLM calls skipped, minimal data fetched[/yellow]\n")

    coordinator = PipelineCoordinator(
        dry_run=args.dry_run,
        run_id=args.resume,
        db_path=args.db_path,
    )

    try:
        context = await coordinator.run(
            recipients=recipients,
            days_back=args.days_back,
            min_amount=args.min_amount,
        )
        print_summary(context)
        return 0
    except KeyboardInterrupt:
        console.print("\n[yellow]Pipeline interrupted by user[/yellow]")
        return 1
    except Exception as exc:
        logger.exception(f"Pipeline failed: {exc}")
        console.print(f"\n[bold red]Pipeline failed: {exc}[/bold red]")
        return 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
