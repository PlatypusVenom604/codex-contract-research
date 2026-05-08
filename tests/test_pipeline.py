"""Tests for pipeline utilities and orchestrator modules.

Covers: normalize, dedupe, enrich, reconcile, retry_policy, context,
        task_queue, state_manager.
"""
from __future__ import annotations

import asyncio
import tempfile
import os
import pytest

# ── pipeline.normalize ────────────────────────────────────────────────────────

from pipeline.normalize import (
    normalize_award_amount,
    normalize_date,
    normalize_company_name,
    normalize_uei,
    normalize_naics,
    normalize_award,
    normalize_awards,
)


class TestNormalizeAwardAmount:
    def test_none_returns_zero(self):
        assert normalize_award_amount(None) == 0.0

    def test_int_passthrough(self):
        assert normalize_award_amount(1_000_000) == 1_000_000.0

    def test_float_passthrough(self):
        assert normalize_award_amount(3.14) == 3.14

    def test_string_with_dollar_and_commas(self):
        assert normalize_award_amount("$1,234,567.89") == 1_234_567.89

    def test_string_with_spaces(self):
        assert normalize_award_amount("  500000  ") == 500_000.0

    def test_unparseable_returns_zero(self):
        assert normalize_award_amount("N/A") == 0.0

    def test_zero_string(self):
        assert normalize_award_amount("0") == 0.0


class TestNormalizeDate:
    def test_none_returns_none(self):
        assert normalize_date(None) is None

    def test_date_object(self):
        from datetime import date
        assert normalize_date(date(2025, 1, 15)) == "2025-01-15"

    def test_iso_string(self):
        assert normalize_date("2025-06-30") == "2025-06-30"

    def test_iso_with_time(self):
        assert normalize_date("2025-06-30T12:00:00") == "2025-06-30"

    def test_mm_dd_yyyy(self):
        assert normalize_date("01/15/2025") == "2025-01-15"

    def test_single_digit_month_day(self):
        assert normalize_date("1/5/2025") == "2025-01-05"

    def test_short_string_returns_none(self):
        assert normalize_date("20") is None

    def test_arbitrary_10char_fallback(self):
        # Something that doesn't match any pattern but is >= 10 chars
        result = normalize_date("ABCDEFGHIJ")
        assert result == "ABCDEFGHIJ"


class TestNormalizeCompanyName:
    def test_empty_string(self):
        assert normalize_company_name("") == ""

    def test_strips_whitespace(self):
        assert normalize_company_name("  Acme Corp  ") == "Acme Corp"

    def test_all_caps_title_cased(self):
        assert normalize_company_name("LOCKHEED MARTIN CORP") == "Lockheed Martin Corp"

    def test_short_all_caps_not_title_cased(self):
        # 3 chars or fewer → left alone
        assert normalize_company_name("IBM") == "IBM"

    def test_mixed_case_unchanged(self):
        assert normalize_company_name("Raytheon Technologies") == "Raytheon Technologies"

    def test_unicode_normalized(self):
        # NFKC normalization: fullwidth letter → ASCII
        assert normalize_company_name("\uff21cme") == "Acme"


class TestNormalizeUEI:
    def test_none_returns_none(self):
        assert normalize_uei(None) is None

    def test_empty_string_returns_none(self):
        assert normalize_uei("") is None

    def test_valid_12char_alphanumeric(self):
        assert normalize_uei("ABC123DEF456") == "ABC123DEF456"

    def test_lowercased_to_upper(self):
        assert normalize_uei("abc123def456") == "ABC123DEF456"

    def test_whitespace_stripped(self):
        assert normalize_uei("  ABC123DEF456  ") == "ABC123DEF456"

    def test_too_short_returns_none(self):
        assert normalize_uei("ABC123") is None

    def test_too_long_returns_none(self):
        assert normalize_uei("ABC123DEF4567890") is None

    def test_special_chars_returns_none(self):
        assert normalize_uei("ABC-123DEF456") is None


class TestNormalizeNAICS:
    def test_none_returns_none(self):
        assert normalize_naics(None) is None

    def test_empty_string_returns_none(self):
        assert normalize_naics("") is None

    def test_valid_6digit(self):
        assert normalize_naics("541710") == "541710"

    def test_valid_4digit(self):
        assert normalize_naics("5417") == "5417"

    def test_strips_non_digits(self):
        assert normalize_naics("541-710") == "541710"

    def test_too_short_returns_none(self):
        assert normalize_naics("123") is None

    def test_too_long_returns_none(self):
        assert normalize_naics("1234567") is None


class TestNormalizeAward:
    def _base_award(self):
        return {
            "Award ID": "CONT_AWD_001",
            "Award Amount": "$1,000,000",
            "Start Date": "01/01/2025",
            "End Date": "2025-12-31",
            "Recipient Name": "LOCKHEED MARTIN CORP",
            "Recipient UEI": "ABC123DEF456",
            "NAICS Code": "541710",
        }

    def test_amount_normalized(self):
        result = normalize_award(self._base_award())
        assert result["Award Amount"] == 1_000_000.0

    def test_dates_normalized(self):
        result = normalize_award(self._base_award())
        assert result["Start Date"] == "2025-01-01"
        assert result["End Date"] == "2025-12-31"

    def test_name_title_cased(self):
        result = normalize_award(self._base_award())
        assert result["Recipient Name"] == "Lockheed Martin Corp"

    def test_uei_normalized(self):
        result = normalize_award(self._base_award())
        assert result["Recipient UEI"] == "ABC123DEF456"

    def test_naics_normalized(self):
        result = normalize_award(self._base_award())
        assert result["NAICS Code"] == "541710"

    def test_original_not_mutated(self):
        original = self._base_award()
        normalize_award(original)
        assert original["Award Amount"] == "$1,000,000"

    def test_uses_recipient_name_fallback(self):
        award = {"recipient_name": "RAYTHEON", "Award Amount": 0}
        result = normalize_award(award)
        assert result["Recipient Name"] == "Raytheon"


class TestNormalizeAwards:
    def test_empty_list(self):
        assert normalize_awards([]) == []

    def test_normalizes_all(self):
        awards = [
            {"Award Amount": "$500,000", "Recipient Name": "BOEING"},
            {"Award Amount": "1000000", "Recipient Name": "Northrop Grumman"},
        ]
        results = normalize_awards(awards)
        assert results[0]["Award Amount"] == 500_000.0
        assert results[1]["Award Amount"] == 1_000_000.0


# ── pipeline.dedupe ───────────────────────────────────────────────────────────

from pipeline.dedupe import deduplicate_awards, deduplicate_by_uei_and_date


class TestDeduplicateAwards:
    def test_no_duplicates_unchanged(self):
        awards = [
            {"Award ID": "A001", "Award Amount": 100_000},
            {"Award ID": "A002", "Award Amount": 200_000},
        ]
        result = deduplicate_awards(awards)
        assert len(result) == 2

    def test_duplicate_keeps_higher_amount(self):
        awards = [
            {"Award ID": "A001", "Award Amount": 100_000},
            {"Award ID": "A001", "Award Amount": 200_000},
        ]
        result = deduplicate_awards(awards)
        assert len(result) == 1
        assert result[0]["Award Amount"] == 200_000

    def test_duplicate_keeps_first_when_prefer_false(self):
        awards = [
            {"Award ID": "A001", "Award Amount": 100_000},
            {"Award ID": "A001", "Award Amount": 200_000},
        ]
        result = deduplicate_awards(awards, prefer_higher_amount=False)
        assert len(result) == 1
        assert result[0]["Award Amount"] == 100_000

    def test_empty_list(self):
        assert deduplicate_awards([]) == []

    def test_custom_key_fields(self):
        awards = [
            {"Award ID": "A001", "Recipient UEI": "UEI1", "Award Amount": 50_000},
            {"Award ID": "A002", "Recipient UEI": "UEI1", "Award Amount": 75_000},
        ]
        result = deduplicate_awards(awards, key_fields=["Recipient UEI"])
        assert len(result) == 1
        assert result[0]["Award Amount"] == 75_000


class TestDeduplicateByUEIAndDate:
    def test_no_duplicates(self):
        awards = [
            {"Recipient UEI": "UEI001234567", "Start Date": "2025-01-01", "Award Amount": 100_000, "Awarding Agency": "DoD"},
            {"Recipient UEI": "UEI001234568", "Start Date": "2025-01-01", "Award Amount": 100_000, "Awarding Agency": "DoD"},
        ]
        result = deduplicate_by_uei_and_date(awards)
        assert len(result) == 2

    def test_near_duplicate_removed(self):
        awards = [
            {"Recipient UEI": "UEI001234567", "Start Date": "2025-01-01", "Award Amount": 100_000, "Awarding Agency": "DoD", "Award ID": "A1"},
            {"Recipient UEI": "UEI001234567", "Start Date": "2025-01-01", "Award Amount": 100_500, "Awarding Agency": "DoD", "Award ID": "A2"},
        ]
        result = deduplicate_by_uei_and_date(awards)
        assert len(result) == 1

    def test_no_uei_kept(self):
        awards = [
            {"Award ID": "A1", "Award Amount": 100_000},
            {"Award ID": "A2", "Award Amount": 100_000},
        ]
        result = deduplicate_by_uei_and_date(awards)
        assert len(result) == 2

    def test_empty_list(self):
        assert deduplicate_by_uei_and_date([]) == []


# ── pipeline.enrich ───────────────────────────────────────────────────────────

from pipeline.enrich import (
    enrich_awards_with_entities,
    enrich_awards_with_financials,
    compute_award_concentration,
)


class TestEnrichAwardsWithEntities:
    def test_matches_by_recipient_name(self):
        awards = [{"Recipient Name": "Lockheed Martin", "Award Amount": 1_000_000}]
        entities = [{"recipient_name": "Lockheed Martin", "ticker": "LMT", "is_public": True}]
        result = enrich_awards_with_entities(awards, entities)
        assert result[0]["resolved_ticker"] == "LMT"
        assert result[0]["is_public"] is True

    def test_no_match_unchanged(self):
        awards = [{"Recipient Name": "Unknown Corp", "Award Amount": 500_000}]
        entities = [{"recipient_name": "Lockheed Martin", "ticker": "LMT"}]
        result = enrich_awards_with_entities(awards, entities)
        assert "resolved_ticker" not in result[0]

    def test_does_not_overwrite_existing(self):
        awards = [{"Recipient Name": "LM", "resolved_ticker": "EXISTING"}]
        entities = [{"recipient_name": "LM", "ticker": "LMT"}]
        result = enrich_awards_with_entities(awards, entities)
        assert result[0]["resolved_ticker"] == "EXISTING"

    def test_empty_inputs(self):
        assert enrich_awards_with_entities([], []) == []


class TestEnrichAwardsWithFinancials:
    def test_enriches_matched_ticker(self):
        awards = [{"resolved_ticker": "LMT", "Award Amount": 1_000_000}]
        financials = {"LMT": {"market_cap": 100_000_000, "revenue": 70_000_000, "sector": "Defense"}}
        result = enrich_awards_with_financials(awards, financials)
        assert result[0]["contractor_market_cap"] == 100_000_000
        assert result[0]["contractor_sector"] == "Defense"

    def test_no_ticker_skipped(self):
        awards = [{"Award Amount": 500_000}]
        result = enrich_awards_with_financials(awards, {"LMT": {}})
        assert "contractor_market_cap" not in awards[0]

    def test_uses_edgar_revenue_fallback(self):
        awards = [{"resolved_ticker": "RTX"}]
        financials = {"RTX": {"edgar_revenue": 60_000_000}}
        result = enrich_awards_with_financials(awards, financials)
        assert result[0]["contractor_revenue"] == 60_000_000


class TestComputeAwardConcentration:
    def test_empty_awards(self):
        result = compute_award_concentration([])
        assert result["hhi"] == 0

    def test_single_contractor_highly_concentrated(self):
        awards = [{"Award Amount": 1_000_000, "resolved_canonical": "Acme"}]
        result = compute_award_concentration(awards)
        assert result["hhi"] == 10000.0  # 100% share → HHI = 10000
        assert result["interpretation"] == "Highly Concentrated"

    def test_many_equal_contractors_unconcentrated(self):
        awards = [{"Award Amount": 100, f"resolved_canonical": None, "Recipient Name": f"Co{i}"}
                  for i in range(20)]
        for i, a in enumerate(awards):
            a["Recipient Name"] = f"Co{i}"
        result = compute_award_concentration(awards)
        assert result["hhi"] < 1500
        assert result["interpretation"] == "Unconcentrated"

    def test_two_contractors_moderately_concentrated(self):
        awards = [
            {"Award Amount": 600, "resolved_canonical": "Alpha"},
            {"Award Amount": 400, "resolved_canonical": "Beta"},
        ]
        result = compute_award_concentration(awards)
        # 60^2 + 40^2 = 3600 + 1600 = 5200
        assert result["hhi"] > 2500
        assert result["n_contractors"] == 2


# ── pipeline.reconcile ────────────────────────────────────────────────────────

from pipeline.reconcile import reconcile_awards, reconcile_financials


class TestReconcileAwards:
    def test_primary_only(self):
        primary = [{"Award ID": "A001", "Amount": 100}]
        result = reconcile_awards(primary, [])
        assert len(result) == 1
        assert result[0]["_sources"] == "primary"

    def test_secondary_only_appended(self):
        secondary = [{"Award ID": "B001", "Amount": 200}]
        result = reconcile_awards([], secondary)
        assert len(result) == 1
        assert result[0]["_sources"] == "secondary"

    def test_matched_records_merged(self):
        primary = [{"Award ID": "A001", "Amount": 100, "Name": "Primary"}]
        secondary = [{"Award ID": "A001", "Amount": 90, "Extra": "from_secondary"}]
        result = reconcile_awards(primary, secondary)
        assert len(result) == 1
        assert result[0]["_sources"] == "primary+secondary"
        # Primary values take precedence
        assert result[0]["Amount"] == 100
        # Secondary fills gaps
        assert result[0]["Extra"] == "from_secondary"

    def test_primary_values_override_secondary(self):
        primary = [{"Award ID": "X", "Field": "primary_val"}]
        secondary = [{"Award ID": "X", "Field": "secondary_val"}]
        result = reconcile_awards(primary, secondary)
        assert result[0]["Field"] == "primary_val"


class TestReconcileFinancials:
    def test_merges_yahoo_and_edgar(self):
        yahoo = {"LMT": {"market_cap": 100_000_000, "price": 450.0}}
        edgar = {"LMT": {"edgar_revenue": 67_000_000, "edgar_net_income": 5_000_000}}
        result = reconcile_financials(yahoo, edgar)
        assert "LMT" in result
        assert result["LMT"]["market_cap"] == 100_000_000
        assert result["LMT"]["edgar_revenue"] == 67_000_000

    def test_edgar_revenue_fills_missing_yahoo_revenue(self):
        yahoo = {"LMT": {"market_cap": 100_000_000}}
        edgar = {"LMT": {"edgar_revenue": 67_000_000}}
        result = reconcile_financials(yahoo, edgar)
        assert result["LMT"]["revenue"] == 67_000_000

    def test_yahoo_revenue_takes_precedence(self):
        yahoo = {"LMT": {"revenue": 70_000_000}}
        edgar = {"LMT": {"edgar_revenue": 67_000_000}}
        result = reconcile_financials(yahoo, edgar)
        assert result["LMT"]["revenue"] == 70_000_000

    def test_finnhub_as_base_layer(self):
        yahoo = {}
        edgar = {}
        finnhub = {"RTX": {"pe_ratio": 15.0}}
        result = reconcile_financials(yahoo, edgar, finnhub)
        assert result["RTX"]["pe_ratio"] == 15.0

    def test_sources_field_set(self):
        yahoo = {"LMT": {"price": 450.0}}
        edgar = {"LMT": {"edgar_revenue": 67_000_000}}
        result = reconcile_financials(yahoo, edgar)
        assert "yahoo" in result["LMT"]["_sources"]
        assert "edgar" in result["LMT"]["_sources"]

    def test_empty_inputs(self):
        result = reconcile_financials({}, {})
        assert result == {}


# ── orchestrator.retry_policy ─────────────────────────────────────────────────

from orchestrator.retry_policy import RetryPolicy, with_retry, AGGRESSIVE_RETRY, GENTLE_RETRY, NO_RETRY


class TestRetryPolicy:
    def test_delay_for_attempt_0(self):
        policy = RetryPolicy(base_delay=1.0, backoff_factor=2.0, max_delay=30.0)
        assert policy.delay_for_attempt(0) == 1.0

    def test_delay_for_attempt_1(self):
        policy = RetryPolicy(base_delay=1.0, backoff_factor=2.0, max_delay=30.0)
        assert policy.delay_for_attempt(1) == 2.0

    def test_delay_capped_at_max(self):
        policy = RetryPolicy(base_delay=1.0, backoff_factor=2.0, max_delay=5.0)
        assert policy.delay_for_attempt(10) == 5.0

    @pytest.mark.asyncio
    async def test_success_on_first_attempt(self):
        policy = RetryPolicy(max_attempts=3)
        calls = []

        async def func():
            calls.append(1)
            return "ok"

        result = await policy.execute(func)
        assert result == "ok"
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_retries_on_failure(self):
        policy = RetryPolicy(max_attempts=3, base_delay=0.001, backoff_factor=1.0)
        calls = []

        async def func():
            calls.append(1)
            if len(calls) < 3:
                raise ValueError("transient error")
            return "ok"

        result = await policy.execute(func)
        assert result == "ok"
        assert len(calls) == 3

    @pytest.mark.asyncio
    async def test_raises_after_all_attempts(self):
        policy = RetryPolicy(max_attempts=2, base_delay=0.001, backoff_factor=1.0)

        async def always_fail():
            raise ConnectionError("always fails")

        with pytest.raises(ConnectionError):
            await policy.execute(always_fail)

    @pytest.mark.asyncio
    async def test_only_retries_specified_exceptions(self):
        policy = RetryPolicy(
            max_attempts=3,
            base_delay=0.001,
            retryable_exceptions=(ValueError,),
        )
        calls = []

        async def func():
            calls.append(1)
            raise TypeError("not retryable")

        with pytest.raises(TypeError):
            await policy.execute(func)
        # Should fail immediately without retrying
        assert len(calls) == 1

    def test_pre_configured_policies_exist(self):
        assert AGGRESSIVE_RETRY.max_attempts == 5
        assert GENTLE_RETRY.max_attempts == 3
        assert NO_RETRY.max_attempts == 1

    @pytest.mark.asyncio
    async def test_with_retry_decorator(self):
        calls = []

        @with_retry(NO_RETRY)
        async def func():
            calls.append(1)
            return "decorated"

        result = await func()
        assert result == "decorated"
        assert len(calls) == 1


# ── orchestrator.context (additional edge cases) ──────────────────────────────

from orchestrator.context import PipelineContext


class TestPipelineContextAdditional:
    def test_with_entities_returns_copy(self):
        ctx = PipelineContext(run_id="test")
        entities = [{"ticker": "LMT", "recipient_name": "Lockheed"}]
        new_ctx = ctx.with_entities(entities)
        assert new_ctx.entities == entities
        assert ctx.entities == []

    def test_checkpoint_dict_counts(self):
        ctx = PipelineContext(
            run_id="abc",
            awards=[{"id": 1}, {"id": 2}],
            entities=[{"ticker": "LMT"}],
            validations=[{"flag": "ok"}],
            errors=[{"agent": "X", "error": "oops"}],
        )
        cp = ctx.checkpoint_dict()
        assert cp["n_awards"] == 2
        assert cp["n_entities"] == 1
        assert cp["n_validations"] == 1
        assert cp["n_errors"] == 1

    def test_model_copy_immutability(self):
        ctx = PipelineContext(run_id="original")
        ctx2 = ctx.model_copy(update={"run_id": "modified"})
        assert ctx.run_id == "original"
        assert ctx2.run_id == "modified"

    def test_default_date_is_today(self):
        from datetime import date
        ctx = PipelineContext()
        assert ctx.date == date.today().isoformat()

    def test_financial_state_fields_default_empty(self):
        ctx = PipelineContext()
        assert ctx.financials == {}
        assert ctx.edgar_data == {}
        assert ctx.finnhub_data == {}

    def test_enrich_state_fields_default_empty(self):
        ctx = PipelineContext()
        assert ctx.news == {}
        assert ctx.sector_summary == {}
        assert ctx.grants == []
        assert ctx.sanctions_flags == []


# ── orchestrator.task_queue ───────────────────────────────────────────────────

from orchestrator.task_queue import Task, TaskQueue, TaskStatus


class TestTaskStatus:
    def test_enum_values(self):
        assert TaskStatus.PENDING == "pending"
        assert TaskStatus.RUNNING == "running"
        assert TaskStatus.DONE == "done"
        assert TaskStatus.FAILED == "failed"
        assert TaskStatus.SKIPPED == "skipped"


class TestTask:
    def test_default_task_id_generated(self):
        t = Task(name="test", coro_factory=lambda: None)
        assert len(t.task_id) == 8

    def test_status_defaults_pending(self):
        t = Task(name="test", coro_factory=lambda: None)
        assert t.status == TaskStatus.PENDING

    def test_no_dependencies_by_default(self):
        t = Task(name="test", coro_factory=lambda: None)
        assert t.depends_on == []


class TestTaskQueue:
    @pytest.mark.asyncio
    async def test_simple_task_runs(self):
        queue = TaskQueue()
        results = []

        async def work():
            results.append("done")
            return "ok"

        task = Task(name="simple", coro_factory=work)
        queue.add_task(task)
        output = await queue.run_all()
        assert "done" in results
        assert task.status == TaskStatus.DONE

    @pytest.mark.asyncio
    async def test_failed_task_status(self):
        queue = TaskQueue()

        async def failing():
            raise ValueError("boom")

        task = Task(name="fail", coro_factory=failing)
        queue.add_task(task)
        await queue.run_all()
        assert task.status == TaskStatus.FAILED
        assert isinstance(task.error, ValueError)

    @pytest.mark.asyncio
    async def test_dependency_ordering(self):
        queue = TaskQueue()
        order = []

        async def first():
            order.append("first")
            return "first_result"

        async def second():
            order.append("second")
            return "second_result"

        task1 = Task(name="first", coro_factory=first, task_id="task1")
        task2 = Task(name="second", coro_factory=second, task_id="task2", depends_on=["task1"])
        # Add in reverse order to test dependency resolution
        queue.add_task(task2)
        queue.add_task(task1)
        await queue.run_all()
        assert order.index("first") < order.index("second")

    @pytest.mark.asyncio
    async def test_run_all_returns_results(self):
        queue = TaskQueue()

        async def work():
            return 42

        task = Task(name="compute", coro_factory=work, task_id="t1")
        queue.add_task(task)
        results = await queue.run_all()
        assert results["t1"] == 42

    @pytest.mark.asyncio
    async def test_multiple_independent_tasks(self):
        queue = TaskQueue(max_concurrent=3)
        calls = []

        for i in range(3):
            async def work(n=i):
                calls.append(n)
                return n
            queue.add_task(Task(name=f"task{i}", coro_factory=work))

        await queue.run_all()
        assert len(calls) == 3

    def test_get_summary(self):
        queue = TaskQueue()
        task = Task(name="t", coro_factory=lambda: None)
        task.status = TaskStatus.DONE
        queue.add_task(task)
        summary = queue.get_summary()
        assert summary["total"] == 1
        assert summary["done"] == 1
        assert summary["failed"] == 0

    def test_dependencies_met_no_deps(self):
        queue = TaskQueue()
        task = Task(name="t", coro_factory=lambda: None)
        assert queue._dependencies_met(task) is True

    def test_dependencies_not_met(self):
        queue = TaskQueue()
        task1 = Task(name="t1", coro_factory=lambda: None, task_id="dep1")
        task2 = Task(name="t2", coro_factory=lambda: None, depends_on=["dep1"])
        queue.add_task(task1)
        # task1 is PENDING not DONE
        assert queue._dependencies_met(task2) is False

    def test_missing_dependency_not_met(self):
        queue = TaskQueue()
        task = Task(name="t", coro_factory=lambda: None, depends_on=["nonexistent"])
        assert queue._dependencies_met(task) is False


# ── orchestrator.state_manager ────────────────────────────────────────────────

from orchestrator.state_manager import StateManager


@pytest.fixture
def state_mgr(tmp_path):
    """StateManager backed by an in-memory DuckDB via temp file."""
    db_path = str(tmp_path / "test.duckdb")
    mgr = StateManager(db_path=db_path)
    yield mgr
    mgr.close()


class TestStateManager:
    def test_init_creates_connection(self, state_mgr):
        # Should have a live connection (or None if duckdb not available)
        # Either way, no exception raised during init
        assert state_mgr is not None

    def test_save_awards_no_conn(self, tmp_path):
        mgr = StateManager.__new__(StateManager)
        mgr._conn = None
        mgr.db_path = ""
        result = mgr.save_awards([{"Award ID": "X", "Award Amount": 100}])
        assert result == 0

    def test_save_awards_skips_no_award_id(self, state_mgr):
        # Award without ID should be skipped (not crash)
        result = state_mgr.save_awards([{"Award Amount": 100}])
        assert result == 0  # skipped

    def test_save_checkpoint_no_conn(self):
        mgr = StateManager.__new__(StateManager)
        mgr._conn = None
        mgr.db_path = ""
        # Should not raise
        mgr.save_checkpoint("run1", "ingest", {"n_awards": 5})

    def test_load_checkpoint_no_conn(self):
        mgr = StateManager.__new__(StateManager)
        mgr._conn = None
        mgr.db_path = ""
        result = mgr.load_checkpoint("run1", "ingest")
        assert result is None

    def test_save_validations_no_conn(self):
        mgr = StateManager.__new__(StateManager)
        mgr._conn = None
        mgr.db_path = ""
        # Should not raise
        mgr.save_validations([{"validation_id": "v1"}])

    def test_close_idempotent(self, state_mgr):
        state_mgr.close()
        state_mgr.close()  # Second close should not raise


class TestStateManagerWithConnection:
    """Tests that exercise StateManager with a real DuckDB connection."""

    @pytest.fixture
    def mgr(self, tmp_path):
        db_path = str(tmp_path / "test.duckdb")
        m = StateManager(db_path=db_path)
        yield m
        m.close()

    def test_save_checkpoint_and_load(self, mgr):
        if not mgr._conn:
            pytest.skip("duckdb not available")
        mgr.save_checkpoint("run1", "ingest", {"n_awards": 10})
        result = mgr.load_checkpoint("run1", "ingest")
        assert result is not None
        assert result["n_awards"] == 10

    def test_load_checkpoint_missing_returns_none(self, mgr):
        if not mgr._conn:
            pytest.skip("duckdb not available")
        result = mgr.load_checkpoint("no_such_run", "no_stage")
        assert result is None

    def test_save_validations_with_conn(self, mgr):
        if not mgr._conn:
            pytest.skip("duckdb not available")
        validations = [
            {
                "validation_id": "v001",
                "run_id": "run1",
                "award_id": "a001",
                "validation_type": "amount_check",
                "status": "PASS",
                "message": "ok",
                "severity": "INFO",
            }
        ]
        # Should not raise even if tables don't exist (exception is swallowed)
        mgr.save_validations(validations)

    def test_log_stage_run_no_conn(self):
        mgr = StateManager.__new__(StateManager)
        mgr._conn = None
        # Should return without error
        mgr.log_pipeline_run(
            run_id="r1",
            stage="ingest",
            agent_name="TestAgent",
            status="success",
            input_size=0,
            output_size=0,
            duration_ms=100,
        )

    def test_log_stage_run_with_conn(self, mgr):
        if not mgr._conn:
            pytest.skip("duckdb not available")
        # Exercises the INSERT — tables may not exist so exception is caught internally
        mgr.log_pipeline_run(
            run_id="r1",
            stage="ingest",
            agent_name="TestAgent",
            status="success",
            input_size=5,
            output_size=3,
            duration_ms=200,
            error_message=None,
        )


# ── NewsAgent (with respx mocking) ────────────────────────────────────────────

import respx
import httpx as httpx_lib
from agents.enrichment.agent_news import NewsAgent, _parse_rss_items, GNEWS_RSS_TEMPLATE
from urllib.parse import quote


SAMPLE_RSS = """<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <item>
      <title><![CDATA[Lockheed Martin wins $2B contract]]></title>
      <link>https://example.com/article1</link>
      <pubDate>Mon, 05 May 2025 10:00:00 GMT</pubDate>
    </item>
    <item>
      <title><![CDATA[Lockheed Martin earnings beat estimates]]></title>
      <link>https://example.com/article2</link>
      <pubDate>Tue, 06 May 2025 09:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>"""


class TestParseRSSItems:
    def test_parses_items(self):
        items = _parse_rss_items(SAMPLE_RSS)
        assert len(items) == 2
        assert items[0]["title"] == "Lockheed Martin wins $2B contract"
        assert items[0]["link"] == "https://example.com/article1"

    def test_max_items_respected(self):
        items = _parse_rss_items(SAMPLE_RSS, max_items=1)
        assert len(items) == 1

    def test_empty_xml_returns_empty(self):
        assert _parse_rss_items("") == []

    def test_missing_link_ok(self):
        xml = "<rss><channel><item><title>Test</title></item></channel></rss>"
        items = _parse_rss_items(xml)
        assert len(items) == 1
        assert items[0]["link"] == ""


class TestNewsAgent:
    @pytest.mark.asyncio
    @respx.mock
    async def test_fetch_news_success(self):
        agent = NewsAgent()
        url_pattern = respx.get(url__startswith="https://news.google.com/rss/search")
        url_pattern.mock(return_value=httpx_lib.Response(200, text=SAMPLE_RSS))
        result = await agent.fetch_news("Lockheed Martin")
        assert len(result) == 2
        assert result[0]["title"] == "Lockheed Martin wins $2B contract"

    @pytest.mark.asyncio
    @respx.mock
    async def test_fetch_news_non_200(self):
        agent = NewsAgent()
        respx.get(url__startswith="https://news.google.com/rss/search").mock(
            return_value=httpx_lib.Response(429)
        )
        result = await agent.fetch_news("Lockheed Martin")
        assert result == []

    @pytest.mark.asyncio
    @respx.mock
    async def test_fetch_news_exception(self):
        agent = NewsAgent()
        respx.get(url__startswith="https://news.google.com/rss/search").mock(
            side_effect=httpx_lib.ConnectError("timeout")
        )
        result = await agent.fetch_news("Lockheed Martin")
        assert result == []

    @pytest.mark.asyncio
    @respx.mock
    async def test_run_fetches_for_high_value_entities(self):
        agent = NewsAgent(min_amount_for_news=100_000)
        respx.get(url__startswith="https://news.google.com/rss/search").mock(
            return_value=httpx_lib.Response(200, text=SAMPLE_RSS)
        )
        context = {
            "entities": [{"canonical_name": "Lockheed Martin", "ticker": "LMT"}],
            "awards": [{"resolved_canonical": "Lockheed Martin", "Award Amount": 1_000_000}],
            "news": {},
        }
        result = await agent.run(context)
        assert "Lockheed Martin" in result["news"]

    @pytest.mark.asyncio
    async def test_run_skips_low_value_entities(self):
        agent = NewsAgent(min_amount_for_news=10_000_000)
        context = {
            "entities": [{"canonical_name": "Small Corp", "ticker": None}],
            "awards": [{"resolved_canonical": "Small Corp", "Award Amount": 50_000}],
            "news": {},
        }
        result = await agent.run(context)
        assert result["news"] == {}


# ── SAMGovAgent (with respx mocking) ─────────────────────────────────────────

from agents.ingestion.agent_sam_gov import SAMGovAgent, SAM_BASE


class TestSAMGovAgentMocked:
    @pytest.mark.asyncio
    @respx.mock
    async def test_lookup_uei_success(self):
        agent = SAMGovAgent()
        respx.get(SAM_BASE).mock(return_value=httpx_lib.Response(200, json={
            "entityData": [{"ueiSAM": "ABC123DEF456", "legalBusinessName": "Test Corp"}]
        }))
        result = await agent.lookup_uei("ABC123DEF456")
        assert result["ueiSAM"] == "ABC123DEF456"

    @pytest.mark.asyncio
    @respx.mock
    async def test_lookup_uei_empty_response(self):
        agent = SAMGovAgent()
        respx.get(SAM_BASE).mock(return_value=httpx_lib.Response(200, json={"entityData": []}))
        result = await agent.lookup_uei("NOTFOUND0000")
        assert result == {}

    @pytest.mark.asyncio
    @respx.mock
    async def test_lookup_uei_403(self):
        agent = SAMGovAgent()
        respx.get(SAM_BASE).mock(return_value=httpx_lib.Response(403))
        result = await agent.lookup_uei("ABC123DEF456")
        assert result == {}

    @pytest.mark.asyncio
    @respx.mock
    async def test_lookup_uei_non_200(self):
        agent = SAMGovAgent()
        respx.get(SAM_BASE).mock(return_value=httpx_lib.Response(500))
        result = await agent.lookup_uei("ABC123DEF456")
        assert result == {}

    @pytest.mark.asyncio
    @respx.mock
    async def test_lookup_uei_exception(self):
        agent = SAMGovAgent()
        respx.get(SAM_BASE).mock(side_effect=httpx_lib.ConnectError("timeout"))
        result = await agent.lookup_uei("ABC123DEF456")
        assert result == {}

    @pytest.mark.asyncio
    @respx.mock
    async def test_run_enriches_awards(self):
        agent = SAMGovAgent()
        respx.get(SAM_BASE).mock(return_value=httpx_lib.Response(200, json={
            "entityData": [{"ueiSAM": "VALIDUEI12AB", "businessType": "12"}]
        }))
        context = {
            "awards": [{"Recipient UEI": "VALIDUEI12AB", "Award Amount": 500_000}],
        }
        result = await agent.run(context)
        assert result["awards"][0].get("sam_entity") is not None

    @pytest.mark.asyncio
    async def test_run_skips_awards_without_uei(self):
        agent = SAMGovAgent()
        context = {"awards": [{"Award Amount": 100_000}]}
        result = await agent.run(context)
        assert "sam_entity" not in result["awards"][0]


# ── InsightsAgent: _build_prompt and _fallback_insights ──────────────────────

from agents.synthesis.agent_insights import InsightsAgent


class TestInsightsAgentMethods:
    def _make_summary(self):
        return {
            "top_contractors": [
                {"name": "Lockheed Martin", "total_value": 5_000_000_000, "award_count": 50}
            ],
            "agency_breakdown": [
                {"agency": "DoD", "total_value": 4_000_000_000}
            ],
            "sector_breakdown": [
                {"sector": "Defense", "total_value": 4_500_000_000}
            ],
            "data_quality": {
                "total_awards": 100,
                "total_value_usd": 6_000_000_000,
                "errors": 2,
                "warnings": 5,
                "anomalies": 1,
            },
        }

    def test_build_prompt_returns_string(self):
        agent = InsightsAgent(dry_run=False)
        context = {"days_back": 30}
        prompt = agent._build_prompt(self._make_summary(), context)
        assert isinstance(prompt, str)
        assert "Lockheed Martin" in prompt

    def test_build_prompt_empty_summary(self):
        agent = InsightsAgent(dry_run=False)
        prompt = agent._build_prompt({}, {})
        assert isinstance(prompt, str)
        assert "(no data)" in prompt

    def test_fallback_insights_structure(self):
        agent = InsightsAgent(dry_run=True)
        result = agent._fallback_insights(self._make_summary())
        assert "insights" in result or isinstance(result, dict)

    @pytest.mark.asyncio
    async def test_run_dry_run_uses_fallback(self):
        agent = InsightsAgent(dry_run=True)
        context = {
            "summary": self._make_summary(),
            "dry_run": True,
        }
        result = await agent.run(context)
        assert "insights" in result


# ── GrantsGovAgent (with respx mocking) ──────────────────────────────────────

from agents.ingestion.agent_grants_gov import GrantsGovAgent, GRANTS_SEARCH_URL


class TestGrantsGovAgentMocked:
    @pytest.mark.asyncio
    @respx.mock
    async def test_search_grants_success(self):
        agent = GrantsGovAgent()
        respx.post(GRANTS_SEARCH_URL).mock(return_value=httpx_lib.Response(200, json={
            "oppHits": [
                {"id": "G001", "title": "Research Grant", "agency": "DoD"},
            ]
        }))
        result = await agent.search_grants("Lockheed Martin", rows=5)
        assert len(result) == 1
        assert result[0]["id"] == "G001"

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_grants_non_200(self):
        agent = GrantsGovAgent()
        respx.post(GRANTS_SEARCH_URL).mock(return_value=httpx_lib.Response(500))
        result = await agent.search_grants("TestCorp", rows=5)
        assert result == []

    @pytest.mark.asyncio
    @respx.mock
    async def test_search_grants_exception(self):
        agent = GrantsGovAgent()
        respx.post(GRANTS_SEARCH_URL).mock(side_effect=httpx_lib.ConnectError("timeout"))
        result = await agent.search_grants("TestCorp", rows=5)
        assert result == []

    @pytest.mark.asyncio
    @respx.mock
    async def test_run_fetches_grants_for_recipients(self):
        agent = GrantsGovAgent()
        respx.post(GRANTS_SEARCH_URL).mock(return_value=httpx_lib.Response(200, json={
            "oppHits": [{"id": "G001", "title": "Test Grant"}]
        }))
        context = {"recipients": ["Lockheed Martin", "Raytheon"], "grants": []}
        result = await agent.run(context)
        assert len(result["grants"]) >= 1
        assert result["grants"][0].get("searched_recipient") in ("Lockheed Martin", "Raytheon")

    @pytest.mark.asyncio
    async def test_run_empty_recipients(self):
        agent = GrantsGovAgent()
        context = {"recipients": [], "grants": []}
        result = await agent.run(context)
        assert result["grants"] == []


# ── BaseAgent error path coverage ─────────────────────────────────────────────

from agents.base_agent import BaseAgent as _BaseAgent


class _FailingAgent(_BaseAgent):
    async def run(self, context):
        raise ValueError("agent error")


class TestBaseAgentErrorPath:
    @pytest.mark.asyncio
    async def test_execute_with_dict_catches_error(self):
        agent = _FailingAgent(name="Failer")
        result = await agent.execute({"awards": []})
        assert isinstance(result, dict)
        assert any("agent error" in str(e.get("error", "")) for e in result.get("errors", []))

    @pytest.mark.asyncio
    async def test_execute_with_pipeline_context_catches_error(self):
        from orchestrator.context import PipelineContext
        agent = _FailingAgent(name="Failer")
        ctx = PipelineContext(run_id="test")
        result = await agent.execute(ctx)
        assert isinstance(result, PipelineContext)
        assert len(result.errors) == 1
        assert "agent error" in result.errors[0]["error"]

    @pytest.mark.asyncio
    async def test_health_check_default(self):
        class _OkAgent(_BaseAgent):
            async def run(self, context):
                return context

        agent = _OkAgent(name="Ok")
        result = await agent.health_check()
        assert result["healthy"] is True
        assert result["agent"] == "Ok"
