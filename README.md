# codex-contract-research

[![CI](https://github.com/PlatypusVenom604/codex-contract-research/actions/workflows/ci.yml/badge.svg)](https://github.com/PlatypusVenom604/codex-contract-research/actions/workflows/ci.yml)

Agentic federal contract research pipeline for USASpending.gov data. Pulls contract awards, resolves entities to public tickers, fetches financial data, validates across sources, and outputs an Excel workbook + executive brief.

Built for federal contracting research and analysis.

---

## Quickstart

```bash
# Recommended (uv — reproducible, locked installs)
uv sync
cp config/secrets.env.example config/secrets.env   # add keys for LLM + EDGAR
uv run python scripts/run_monthly.py --dry-run --recipients "Lockheed Martin"
uv run python scripts/run_monthly.py --recipients "Lockheed Martin,Raytheon,Northrop Grumman"
uv run pytest tests/ -v

# Legacy (pip)
python3 -m pip install -e .
python scripts/run_monthly.py --dry-run --recipients "Lockheed Martin"
python scripts/run_monthly.py --recipients "Lockheed Martin,Raytheon,Northrop Grumman"
pytest tests/ -v
```

Outputs land in `outputs/`:
- `outputs/report_<date>_<run_id>.xlsx` — multi-sheet Excel workbook
- `outputs/briefs/brief_<run_id>_<date>.md` — executive markdown brief
- `outputs/audit/run_<run_id>.jsonl` — structured JSON audit log

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                     run_monthly.py (CLI)                        │
└───────────────────────────┬─────────────────────────────────────┘
                            │
                ┌───────────▼────────────┐
                │  PipelineCoordinator   │  ← DAG runner, checkpoints
                │  (orchestrator/)       │    to DuckDB after each stage
                └───────────┬────────────┘
                            │
         ┌──────────────────▼──────────────────────────┐
         │                DAG STAGES                   │
         │                                             │
         │  1. INGEST (sequential)                     │
         │     USASpendingAgent  → live API, paginated │
         │     FPDSAgent         → supplementary       │
         │                                             │
         │  2. RESOLVE (sequential)                    │
         │     EntityResolverAgent → 3-tier resolution │
         │       tier1: known_aliases.json lookup      │
         │       tier2: rapidfuzz fuzzy match (≥90)    │
         │       tier3: Claude LLM fallback (cached)   │
         │     SubsidiaryAgent   → parent mapping      │
         │     CAGELookupAgent   → CAGE code lookup    │
         │                                             │
         │  3. FINANCIAL + ENRICH (parallel)           │
         │     YahooFinanceAgent → market data         │
         │     EDGARAgent        → SEC filings         │
         │     PrivateCoAgent    → private co data     │
         │     NAICSSICAgent     → sector/industry     │
         │     NewsAgent         → recent headlines    │
         │     SanctionsAgent    → OFAC screening      │
         │                                             │
         │  4. VALIDATE (sequential)                   │
         │     ValidatorAgent    → field validation    │
         │     ReconcilerAgent   → cross-source check  │
         │     AnomalyAgent      → statistical flags   │
         │                                             │
         │  5. SYNTHESIZE (sequential)                 │
         │     SummarizerAgent   → top contractors     │
         │     InsightsAgent     → LLM narrative       │
         │     BriefAgent        → Markdown brief      │
         │                                             │
         │  6. EXPORT                                  │
         │     ExcelExporter     → .xlsx workbook      │
         └─────────────────────────────────────────────┘
                            │
         ┌──────────────────▼──────────────────────────┐
         │              PERSISTENCE                    │
         │  DuckDB (db/research.duckdb)                │
         │    awards, recipients, entities,            │
         │    financials, validations, pipeline_runs,  │
         │    llm_cache, api_cache                     │
         └─────────────────────────────────────────────┘
```

---

## Data Sources

| Source | Auth | Notes |
|---|---|---|
| USASpending.gov | None | Primary contract data — `POST /search/spending_by_award/` |
| Yahoo Finance | None | Market cap, revenue, sector via yfinance |
| SEC EDGAR | None | Public company filings |
| news (RSS) | None | Recent headlines via public RSS feeds |
| OFAC SDN | None | Sanctions screening via public list |

---

## Configuration

**config/config.yaml** — runtime settings (days_back, min_amount, agencies, LLM models)

**config/secrets.env** — API keys (copy from `secrets.env.example`):
```
ANTHROPIC_API_KEY=sk-ant-...   # for LLM insights; optional
FINNHUB_API_KEY=...            # for Finnhub financial data; optional
```

---

## Output: Excel Workbook

| Sheet | Contents |
|---|---|
| Summary | Top 10 contractors by value, agency breakdown, run metadata |
| Contracts | All award records with resolved tickers and NAICS descriptions |
| Recipients | Unique entities with financial data |
| Validation_Issues | Data quality flags |
| Anomalies | Statistical anomalies (amount outliers, sector mismatches) |
| Run_Metadata | Pipeline metrics, timing, API call counts |

---

## Output: Executive Brief

Markdown file at `outputs/briefs/brief_<run_id>_<date>.md` with sections:
- Top 10 Contractors by Value
- Notable New Awards
- Sector Trends
- Anomalies Flagged
- Data Quality Notes

---

## CLI Reference

```
python scripts/run_monthly.py [options]

Options:
  --dry-run             Skip LLM calls, use minimal data (fast)
  --recipients STR      Comma-separated contractor names
  --days-back INT       Days of history (default: 30)
  --min-amount FLOAT    Min award amount USD (default: 100000)
  --resume RUN_ID       Resume a failed run from last checkpoint
  --output-dir DIR      Output directory (default: outputs)
  --db-path PATH        DuckDB path (default: db/research.duckdb)
```

Other scripts:
```bash
python scripts/backfill.py --start-date 2025-01-01 --end-date 2025-12-31
python scripts/validate_run.py --run-id <run_id>
```

---

## Common Issues

**`ModuleNotFoundError: No module named 'agents'`**
Run from the project root: `cd codex-contract-research && python scripts/run_monthly.py`

**`No awards found`**
USASpending.gov may have a delay for recent awards. Try `--days-back 90` or check the API at https://api.usaspending.gov/api/v2/

**`InsightsAgent: no API key — using fallback insights`**
Set `ANTHROPIC_API_KEY` in `config/secrets.env` for LLM-powered narrative insights. The pipeline runs fully without it.

**`EDGARAgent: no CIK found for <ticker>`**
The EDGAR CIK mapping is built from a static file. Add entries to `mappings/known_aliases.json` or the CIK lookup in `agents/financial/agent_edgar.py`.

**`duckdb.duckdb.IOException: database is locked`**
Another process is holding the database. Kill it or use a different `--db-path`.

**Rate limits (HTTP 429)**
The USASpending agent has exponential backoff (1→16s, 5 retries). Reduce `--recipients` count or increase `delay_ms` in `config/config.yaml`.

---

## Project Structure

```
codex-contract-research/
├── orchestrator/          DAG coordinator, state manager, task queue
├── agents/
│   ├── ingestion/         USASpending, FPDS, SAM.gov, Grants.gov
│   ├── financial/         Yahoo Finance, EDGAR, Finnhub, private co
│   ├── entity_resolution/ resolver (3-tier), subsidiary, CAGE
│   ├── enrichment/        news, NAICS/SIC, sanctions
│   ├── validation/        validator, reconciler, anomaly detector
│   └── synthesis/         summarizer, insights (LLM), brief writer
├── pipeline/              normalize, dedupe, reconcile, enrich, export
├── db/                    schema.sql, migrations, DuckDB at runtime
├── mappings/              company_lookup.csv, known_aliases.json, NAICS taxonomy
├── prompts/               LLM system prompts (entity_resolution, synthesis, validation)
├── outputs/               generated at runtime (gitignored)
├── observability/         logger, metrics, tracing
├── tests/                 18 tests (unit + integration + e2e)
├── scripts/               run_monthly.py, backfill.py, validate_run.py
└── config/                config.yaml, agents.yaml, secrets.env.example
```

---

## Docker

```bash
# Build
docker build -t codex-contract-research .

# Run (mount db/ and outputs/ so data persists across container runs)
docker run --rm \
  -v "$(pwd)/db:/app/db" \
  -v "$(pwd)/outputs:/app/outputs" \
  -e ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" \
  -e SEC_USER_AGENT="$SEC_USER_AGENT" \
  codex-contract-research \
  python scripts/run_monthly.py --recipients "Lockheed Martin,Raytheon" --days-back 30
```

---

## Development Setup

```bash
uv sync                          # installs all deps including dev extras
uv run pre-commit install        # installs git hooks (ruff + secret detection)
uv run pre-commit run --all-files  # lint entire repo once
```

---

## Adding a New Agent

1. Create `agents/<stage>/agent_myagent.py` extending `BaseAgent`
2. Implement `async def run(self, context: dict) -> dict`
3. Register in `orchestrator/coordinator.py` in the appropriate stage
4. Add entry in `config/agents.yaml`
5. Write tests in `tests/test_e2e.py`

---

## License

MIT — see [LICENSE](LICENSE). Open-source federal contract intelligence tool.
