#!/usr/bin/env python3
"""Historical backfill script.

Runs the pipeline for multiple time periods to build historical data.

Usage:
    python scripts/backfill.py --months 6
    python scripts/backfill.py --start-date 2024-01-01 --end-date 2024-12-31
    python scripts/backfill.py --months 3 --recipients "Lockheed Martin,Raytheon"
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
from loguru import logger
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn

from orchestrator.coordinator import PipelineCoordinator

load_dotenv("config/secrets.env")

console = Console()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Historical backfill for contract research")
    parser.add_argument("--months", type=int, default=3, help="Number of months to backfill")
    parser.add_argument("--recipients", type=str, default="", help="Comma-separated contractor list")
    parser.add_argument("--dry-run", action="store_true", help="Skip LLM calls")
    parser.add_argument("--db-path", type=str, default="db/research.duckdb")
    return parser.parse_args()


async def run_period(
    recipients: list[str],
    days_back: int,
    dry_run: bool,
    db_path: str,
    period_label: str,
) -> dict:
    """Run pipeline for a single time period."""
    logger.info(f"Backfill: starting period {period_label}")
    coordinator = PipelineCoordinator(
        dry_run=dry_run,
        db_path=db_path,
    )
    return await coordinator.run(
        recipients=recipients,
        days_back=days_back,
    )


async def main() -> int:
    args = parse_args()
    recipients = [r.strip() for r in args.recipients.split(",") if r.strip()] if args.recipients else []

    console.print(f"\n[bold blue]Contract Research Historical Backfill[/bold blue]")
    console.print(f"  Periods: {args.months} months")
    console.print(f"  Recipients: {recipients or '(broad search)'}\n")

    results = []
    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}")) as progress:
        for month_offset in range(args.months):
            period_label = f"month_{month_offset + 1}"
            task = progress.add_task(f"Processing {period_label}...", total=None)

            result = await run_period(
                recipients=recipients,
                days_back=(month_offset + 1) * 30,
                dry_run=args.dry_run,
                db_path=args.db_path,
                period_label=period_label,
            )
            results.append(result)
            progress.remove_task(task)

    total_awards = sum(len(r.get("awards", [])) for r in results)
    console.print(f"\n[green]Backfill complete: {len(results)} periods, {total_awards} total awards[/green]")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
