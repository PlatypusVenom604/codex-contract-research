"""LLM insights generation agent.

Uses Claude to generate analytical insights from summarized contract data.
Produces narrative analysis of trends, anomalies, and strategic implications.
"""
from __future__ import annotations

import json
import os
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False


INSIGHTS_PROMPT_TEMPLATE = """You are a federal procurement analyst. Based on the contract award data summary below, provide strategic insights.

## Contract Award Summary
Period: {days_back} days back from today
Total Awards: {total_awards}
Total Value: ${total_value:,.0f}

## Top Contractors (by total award value)
{top_contractors_text}

## Agency Breakdown
{agency_text}

## Sector Distribution
{sector_text}

## Data Quality
- Validation Errors: {errors}
- Warnings: {warnings}
- Anomalies Detected: {anomalies}

## Instructions
Provide 3-5 concise analytical insights about:
1. Concentration risk (is spending too concentrated in few vendors?)
2. Sector trends (which sectors are growing/shrinking?)
3. Notable patterns or anomalies
4. Strategic implications for investors or policy makers

Format as JSON with this structure:
{{
  "insights": [
    {{"title": "string", "body": "string", "category": "trend|risk|opportunity|anomaly"}}
  ],
  "market_outlook": "brief paragraph",
  "risk_factors": ["list of 3-5 risk factors"]
}}"""


class InsightsAgent(BaseAgent):
    """Generates LLM-powered insights from contract data summaries.

    Uses Claude Sonnet for complex analysis. Falls back to rule-based
    insights if the API key is not configured.

    Args:
        model: Claude model to use for insights generation.
        dry_run: If True, skip LLM calls and return canned insights.
    """

    def __init__(
        self,
        model: str = "claude-haiku-4-5-20251001",
        dry_run: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="InsightsAgent", **kwargs)
        self.model = model
        self.dry_run = dry_run

    def _build_prompt(self, summary: dict[str, Any], context: dict[str, Any]) -> str:
        """Build the insights prompt from summary data.

        Args:
            summary: Computed summary dict from SummarizerAgent.
            context: Full pipeline context.

        Returns:
            Formatted prompt string.
        """
        top_contractors = summary.get("top_contractors", [])[:10]
        agency_breakdown = summary.get("agency_breakdown", [])[:5]
        sector_breakdown = summary.get("sector_breakdown", [])[:5]
        quality = summary.get("data_quality", {})

        top_text = "\n".join(
            f"  {i+1}. {c['name']}: ${c['total_value']:,.0f} ({c['award_count']} awards)"
            for i, c in enumerate(top_contractors)
        )

        agency_text = "\n".join(
            f"  - {a['agency']}: ${a['total_value']:,.0f}"
            for a in agency_breakdown
        )

        sector_text = "\n".join(
            f"  - {s['sector']}: ${s['total_value']:,.0f}"
            for s in sector_breakdown
        )

        return INSIGHTS_PROMPT_TEMPLATE.format(
            days_back=context.get("days_back", 30),
            total_awards=quality.get("total_awards", 0),
            total_value=quality.get("total_value_usd", 0),
            top_contractors_text=top_text or "  (no data)",
            agency_text=agency_text or "  (no data)",
            sector_text=sector_text or "  (no data)",
            errors=quality.get("errors", 0),
            warnings=quality.get("warnings", 0),
            anomalies=quality.get("anomalies", 0),
        )

    def _fallback_insights(self, summary: dict[str, Any]) -> dict[str, Any]:
        """Generate rule-based fallback insights when LLM is unavailable.

        Args:
            summary: Summary data.

        Returns:
            Insights dict matching the LLM response schema.
        """
        quality = summary.get("data_quality", {})
        top = summary.get("top_contractors", [{}])
        insights = []

        if top:
            top_name = top[0].get("name", "Unknown")
            top_value = top[0].get("total_value", 0)
            insights.append({
                "title": "Top Contractor Dominance",
                "body": f"{top_name} leads with ${top_value:,.0f} in contract awards during the period.",
                "category": "trend",
            })

        total = quality.get("total_awards", 0)
        if total > 0:
            insights.append({
                "title": "Award Volume",
                "body": f"{total} contract awards totaling ${quality.get('total_value_usd', 0):,.0f} analyzed.",
                "category": "trend",
            })

        if quality.get("anomalies", 0) > 0:
            insights.append({
                "title": "Anomalies Detected",
                "body": f"{quality['anomalies']} statistical anomalies detected in award amounts. Review recommended.",
                "category": "anomaly",
            })

        return {
            "insights": insights,
            "market_outlook": "Insufficient LLM access for narrative analysis. See quantitative summary.",
            "risk_factors": ["LLM analysis unavailable — configure ANTHROPIC_API_KEY for full insights"],
        }

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Generate insights from summary data.

        Args:
            context: Pipeline context with 'summary'.

        Returns:
            Context with 'insights' key populated.
        """
        summary = context.get("summary", {})

        if self.dry_run or not ANTHROPIC_AVAILABLE:
            insights = self._fallback_insights(summary)
            context["insights"] = insights
            logger.info("InsightsAgent: using fallback insights (dry_run or no anthropic)")
            return context

        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            insights = self._fallback_insights(summary)
            context["insights"] = insights
            logger.info("InsightsAgent: no API key — using fallback insights")
            return context

        prompt = self._build_prompt(summary, context)

        try:
            client = anthropic.Anthropic(api_key=api_key)
            response = client.messages.create(
                model=self.model,
                max_tokens=1500,
                messages=[{"role": "user", "content": prompt}],
            )
            text = response.content[0].text.strip()
            self.metrics.record_llm_call(
                tokens=response.usage.input_tokens + response.usage.output_tokens,
                model=self.model,
            )

            # Extract JSON
            start = text.find("{")
            end = text.rfind("}") + 1
            if start >= 0 and end > start:
                insights = json.loads(text[start:end])
            else:
                insights = {"insights": [{"title": "Raw Analysis", "body": text, "category": "trend"}]}

            logger.info(f"InsightsAgent: generated {len(insights.get('insights', []))} insights via LLM")
            context["insights"] = insights

        except Exception as exc:
            logger.error(f"InsightsAgent LLM error: {exc}")
            context["insights"] = self._fallback_insights(summary)

        return context

    async def health_check(self) -> dict[str, Any]:
        return {
            "healthy": True,
            "agent": self.name,
            "llm_available": ANTHROPIC_AVAILABLE and bool(os.getenv("ANTHROPIC_API_KEY")),
        }
