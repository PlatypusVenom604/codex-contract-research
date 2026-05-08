"""Excel and output export pipeline stage.

Produces a multi-sheet Excel workbook with:
- Summary: top contractors, agency breakdown, metrics
- Contracts: full award records
- Recipients: unique recipient entities
- Validation_Issues: all data quality findings
- Anomalies: statistical anomalies
- Run_Metadata: pipeline execution details
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent

try:
    import openpyxl
    from openpyxl.styles import (
        Alignment,
        Font,
        PatternFill,
        numbers,
    )
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False
    logger.warning("openpyxl not installed; Excel export disabled")

try:
    import pandas as pd
    PANDAS_AVAILABLE = True
except ImportError:
    PANDAS_AVAILABLE = False


def _autofit_columns(ws: Any, min_width: int = 10, max_width: int = 60) -> None:
    """Auto-size column widths based on content.

    Args:
        ws: openpyxl worksheet.
        min_width: Minimum column width in characters.
        max_width: Maximum column width in characters.
    """
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            try:
                if cell.value is not None:
                    max_len = max(max_len, len(str(cell.value)))
            except Exception:
                pass
        adjusted = max(min_width, min(max_width, max_len + 2))
        ws.column_dimensions[col_letter].width = adjusted


def _apply_header_style(ws: Any, row: int = 1) -> None:
    """Apply bold + colored header style to a row.

    Args:
        ws: openpyxl worksheet.
        row: Row number (1-indexed) to style as header.
    """
    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)

    for cell in ws[row]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _write_sheet_from_records(
    wb: Any,
    sheet_name: str,
    records: list[dict[str, Any]],
    columns: list[str] | None = None,
) -> Any:
    """Write a list of record dicts to a new worksheet.

    Args:
        wb: openpyxl Workbook.
        sheet_name: Name for the new sheet.
        records: List of record dicts.
        columns: Column order. If None, uses keys from first record.

    Returns:
        Created worksheet.
    """
    ws = wb.create_sheet(title=sheet_name[:31])

    if not records:
        ws.append(["No data available"])
        return ws

    if columns is None:
        # Collect all keys
        all_keys: list[str] = []
        seen_keys: set[str] = set()
        for record in records:
            for k in record.keys():
                if k not in seen_keys:
                    all_keys.append(k)
                    seen_keys.add(k)
        columns = all_keys

    # Write header
    ws.append(columns)
    _apply_header_style(ws, row=1)
    ws.freeze_panes = "A2"

    # Write data rows
    for record in records:
        row = []
        for col in columns:
            val = record.get(col)
            # Serialize complex types
            if isinstance(val, (dict, list)):
                val = json.dumps(val)[:500]
            row.append(val)
        ws.append(row)

    # Format Amount columns as currency
    amount_cols = [i + 1 for i, c in enumerate(columns) if "amount" in c.lower() or "value" in c.lower() or "cap" in c.lower()]
    for col_idx in amount_cols:
        col_letter = get_column_letter(col_idx)
        for row in ws.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx):
            for cell in row:
                if isinstance(cell.value, (int, float)):
                    cell.number_format = '$#,##0'

    # Conditional formatting: highlight large awards
    if "Award Amount" in columns:
        amt_col_idx = columns.index("Award Amount") + 1
        amt_col_letter = get_column_letter(amt_col_idx)
        high_fill = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
        for row_idx in range(2, ws.max_row + 1):
            cell = ws[f"{amt_col_letter}{row_idx}"]
            if isinstance(cell.value, (int, float)) and cell.value >= 100_000_000:
                cell.fill = high_fill

    _autofit_columns(ws)
    return ws


class ExcelExporter(BaseAgent):
    """Exports pipeline outputs to a structured Excel workbook.

    Produces outputs/report_YYYYMMDD_<run_id>.xlsx with multiple
    sheets covering all aspects of the research run.

    Args:
        output_dir: Directory to write Excel files.
    """

    def __init__(self, output_dir: str = "outputs", **kwargs: Any) -> None:
        super().__init__(name="ExcelExporter", **kwargs)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _build_summary_sheet(
        self, wb: Any, context: dict[str, Any]
    ) -> None:
        """Build the Summary sheet with key metrics."""
        ws = wb.create_sheet(title="Summary")
        summary = context.get("summary", {})
        quality = summary.get("data_quality", {})
        metrics = context.get("metrics", {})

        # Title
        ws.append(["Federal Contract Research Report"])
        ws["A1"].font = Font(bold=True, size=16, color="1F4E79")
        ws.append([f"Period: {context.get('days_back', 30)} days ending {date.today().isoformat()}"])
        ws.append([f"Run ID: {context.get('run_id', 'unknown')}"])
        ws.append([])

        # Key metrics
        ws.append(["KEY METRICS", ""])
        ws["A5"].font = Font(bold=True, size=12)
        metrics_data = [
            ("Total Awards Analyzed", quality.get("total_awards", 0)),
            ("Total Contract Value ($)", quality.get("total_value_usd", 0)),
            ("Average Award Value ($)", quality.get("avg_award_value_usd", 0)),
            ("Unique Contractors", len(context.get("entities", []))),
            ("Public Companies Resolved", sum(1 for e in context.get("entities", []) if e.get("is_public"))),
            ("Validation Errors", quality.get("errors", 0)),
            ("Anomalies Detected", quality.get("anomalies", 0)),
            ("Entity Resolution Rate", f"{quality.get('resolution_rate', 0):.1%}"),
            ("Pipeline Duration (s)", metrics.get("elapsed_seconds", 0)),
            ("LLM API Cost ($)", metrics.get("estimated_llm_cost_usd", 0)),
        ]
        for label, value in metrics_data:
            ws.append([label, value])
            if isinstance(value, float) and value > 1000:
                ws.cell(row=ws.max_row, column=2).number_format = '$#,##0'

        ws.append([])
        ws.append(["TOP 10 CONTRACTORS BY AWARD VALUE", ""])
        ws[f"A{ws.max_row}"].font = Font(bold=True, size=12)
        ws.append(["Contractor", "Ticker", "Total Value ($)", "# Awards", "Market Cap ($)"])
        _apply_header_style(ws, ws.max_row)

        for c in summary.get("top_contractors", [])[:10]:
            ws.append([
                c.get("name", ""),
                c.get("ticker", "—"),
                c.get("total_value", 0),
                c.get("award_count", 0),
                c.get("market_cap"),
            ])

        ws.freeze_panes = "A2"
        ws.column_dimensions["A"].width = 45
        ws.column_dimensions["B"].width = 10
        ws.column_dimensions["C"].width = 18
        ws.column_dimensions["D"].width = 10
        ws.column_dimensions["E"].width = 18

    def export(self, context: dict[str, Any]) -> str:
        """Generate and save the Excel workbook.

        Args:
            context: Full pipeline context.

        Returns:
            Path to the saved Excel file.
        """
        if not OPENPYXL_AVAILABLE:
            logger.error("openpyxl not available; skipping Excel export")
            return ""

        wb = openpyxl.Workbook()
        # Remove default sheet
        if "Sheet" in wb.sheetnames:
            del wb["Sheet"]

        # Summary sheet
        self._build_summary_sheet(wb, context)

        # Contracts sheet — includes resolved financial data
        awards = context.get("awards", [])
        contract_cols = [
            "Award ID", "Recipient Name", "resolved_canonical", "resolved_ticker",
            "Award Amount", "market_cap", "stock_price",
            "Awarding Agency", "Awarding Sub Agency",
            "Start Date", "End Date",
            "naics_code_resolved", "naics_description", "sector", "sector_yf",
            "PSC Code", "Description",
            "Recipient UEI", "resolution_confidence",
            "anomaly_flagged", "sanctions_flagged",
        ]
        _write_sheet_from_records(wb, "Contracts", awards, columns=contract_cols)

        # Recipients sheet — includes full financial profile
        entities = context.get("entities", [])
        entity_cols = [
            "canonical_name", "ticker", "is_public", "resolution_method", "confidence",
            "market_cap", "revenue", "net_income", "employees",
            "sector", "industry", "price", "pe_ratio",
            "aliases", "recipient_name", "sanctions_flagged",
        ]
        _write_sheet_from_records(wb, "Recipients", entities, columns=entity_cols)

        # Validation Issues sheet
        validations = [v for v in context.get("validations", []) if v.get("severity") in {"ERROR", "WARNING"}]
        val_cols = [
            "award_id", "validation_type", "severity", "status", "message", "run_id",
        ]
        _write_sheet_from_records(wb, "Validation_Issues", validations, columns=val_cols)

        # Anomalies sheet
        anomalies = context.get("anomalies", [])
        anom_cols = [
            "award_id", "validation_type", "message", "severity", "run_id",
        ]
        _write_sheet_from_records(wb, "Anomalies", anomalies, columns=anom_cols)

        # Run Metadata sheet
        metadata = [
            {"metric": k, "value": str(v)}
            for k, v in (context.get("metrics") or {}).items()
        ]
        _write_sheet_from_records(wb, "Run_Metadata", metadata, columns=["metric", "value"])

        # Save — primary name matches spec (contracts_YYYY_MM.xlsx)
        run_id = context.get("run_id", "unknown")
        month_str = date.today().strftime("%Y_%m")
        filename = f"contracts_{month_str}.xlsx"
        output_path = self.output_dir / filename
        wb.save(str(output_path))
        logger.info(f"ExcelExporter: saved workbook to {output_path}")
        return str(output_path)

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Export pipeline outputs to Excel.

        Args:
            context: Pipeline context.

        Returns:
            Context with 'excel_path' key set.
        """
        excel_path = self.export(context)
        context["excel_path"] = excel_path
        self.metrics.records_processed += len(context.get("awards", []))
        return context

    async def health_check(self) -> dict[str, Any]:
        return {
            "healthy": OPENPYXL_AVAILABLE,
            "agent": self.name,
            "openpyxl": OPENPYXL_AVAILABLE,
        }
