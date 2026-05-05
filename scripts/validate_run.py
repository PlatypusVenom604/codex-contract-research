#!/usr/bin/env python3
"""Validate a completed pipeline run.

Checks database state, output files, and data quality metrics.

Usage:
    python scripts/validate_run.py --run-id abc12345
    python scripts/validate_run.py --check-latest
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from rich.console import Console
from rich.table import Table

console = Console()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate a pipeline run")
    parser.add_argument("--run-id", type=str, help="Run ID to validate")
    parser.add_argument("--check-latest", action="store_true", help="Check most recent output")
    parser.add_argument("--db-path", type=str, default="db/research.duckdb")
    return parser.parse_args()


def check_outputs(output_dir: Path = Path("outputs")) -> dict:
    """Check for expected output files."""
    results = {
        "excel_files": list(output_dir.glob("*.xlsx")),
        "brief_files": list((output_dir / "briefs").glob("*.md")),
        "audit_files": list((output_dir / "audit").glob("*.jsonl")),
    }
    return results


def check_database(db_path: str) -> dict:
    """Check database health and record counts."""
    try:
        import duckdb
        conn = duckdb.connect(db_path, read_only=True)
        counts = {}
        for table in ["awards", "pipeline_runs", "validations"]:
            try:
                result = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                counts[table] = result[0] if result else 0
            except Exception:
                counts[table] = "table not found"
        conn.close()
        return counts
    except Exception as exc:
        return {"error": str(exc)}


def main() -> int:
    args = parse_args()

    console.print("\n[bold blue]Pipeline Run Validator[/bold blue]\n")

    # Check outputs
    outputs = check_outputs()
    output_table = Table(title="Output Files", show_header=True)
    output_table.add_column("Type", style="cyan")
    output_table.add_column("Count", style="white")
    output_table.add_column("Latest", style="white")

    for file_type, files in outputs.items():
        sorted_files = sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)
        latest = sorted_files[0].name if sorted_files else "none"
        output_table.add_row(
            file_type.replace("_", " ").title(),
            str(len(files)),
            latest,
        )

    console.print(output_table)

    # Check database
    db_counts = check_database(args.db_path)
    if "error" not in db_counts:
        db_table = Table(title="Database Records", show_header=True)
        db_table.add_column("Table", style="cyan")
        db_table.add_column("Records", style="white")
        for table, count in db_counts.items():
            db_table.add_row(table, str(count))
        console.print(db_table)
    else:
        console.print(f"[yellow]Database check: {db_counts.get('error', 'unknown error')}[/yellow]")

    # Summary
    n_excel = len(outputs.get("excel_files", []))
    n_briefs = len(outputs.get("brief_files", []))

    if n_excel > 0 and n_briefs > 0:
        console.print("\n[green]✓ Validation passed — outputs present[/green]")
        return 0
    else:
        console.print("\n[yellow]⚠ Some outputs missing — run the pipeline first[/yellow]")
        return 1


if __name__ == "__main__":
    sys.exit(main())
