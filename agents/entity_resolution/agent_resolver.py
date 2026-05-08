"""Three-tier entity resolution agent.

Resolves recipient names from federal contracts to canonical company identities
using a waterfall approach:
  1. Deterministic: normalized name lookup against known_aliases.json
  2. Fuzzy: rapidfuzz token_sort_ratio against ticker/company list
  3. LLM fallback: Claude Haiku for ambiguous cases
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent

try:
    from rapidfuzz import fuzz, process as rf_process
    RAPIDFUZZ_AVAILABLE = True
except ImportError:
    RAPIDFUZZ_AVAILABLE = False
    logger.warning("rapidfuzz not installed; fuzzy matching disabled")

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False

# Suffixes to strip when normalizing company names
_STRIP_SUFFIXES = re.compile(
    r"\b(inc|incorporated|corp|corporation|llc|ltd|limited|co|company|"
    r"group|holdings|holding|technologies|technology|systems|services|"
    r"solutions|associates|international|global|national|federal|"
    r"enterprises|ventures|partners|partnership|lp|plc|sa|ag|nv|bv)\b\.?",
    re.IGNORECASE,
)
_WHITESPACE = re.compile(r"\s+")
_NON_ALPHA = re.compile(r"[^a-z0-9\s]")

# Well-known defense/government contractor aliases
DEFAULT_ALIASES: dict[str, dict[str, Any]] = {
    "lockheed martin": {"ticker": "LMT", "canonical_name": "Lockheed Martin Corporation", "is_public": True},
    "raytheon": {"ticker": "RTX", "canonical_name": "RTX Corporation", "is_public": True},
    "raytheon technologies": {"ticker": "RTX", "canonical_name": "RTX Corporation", "is_public": True},
    "rtx": {"ticker": "RTX", "canonical_name": "RTX Corporation", "is_public": True},
    "northrop grumman": {"ticker": "NOC", "canonical_name": "Northrop Grumman Corporation", "is_public": True},
    "general dynamics": {"ticker": "GD", "canonical_name": "General Dynamics Corporation", "is_public": True},
    "l3harris": {"ticker": "LHX", "canonical_name": "L3Harris Technologies Inc", "is_public": True},
    "l3 harris": {"ticker": "LHX", "canonical_name": "L3Harris Technologies Inc", "is_public": True},
    "bae systems": {"ticker": "BAESY", "canonical_name": "BAE Systems plc", "is_public": True},
    "boeing": {"ticker": "BA", "canonical_name": "The Boeing Company", "is_public": True},
    "booz allen hamilton": {"ticker": "BAH", "canonical_name": "Booz Allen Hamilton Holding Corporation", "is_public": True},
    "leidos": {"ticker": "LDOS", "canonical_name": "Leidos Holdings Inc", "is_public": True},
    "saic": {"ticker": "SAIC", "canonical_name": "Science Applications International Corporation", "is_public": True},
    "science applications international": {"ticker": "SAIC", "canonical_name": "Science Applications International Corporation", "is_public": True},
    "caci": {"ticker": "CACI", "canonical_name": "CACI International Inc", "is_public": True},
    "mantech": {"ticker": "MANT", "canonical_name": "ManTech International Corporation", "is_public": False},
    "peraton": {"ticker": None, "canonical_name": "Peraton Inc", "is_public": False},
    "amentum": {"ticker": None, "canonical_name": "Amentum Government Services", "is_public": False},
    "vectrus": {"ticker": "VEC", "canonical_name": "Vectrus Inc", "is_public": True},
    "huntington ingalls": {"ticker": "HII", "canonical_name": "Huntington Ingalls Industries Inc", "is_public": True},
    "hii": {"ticker": "HII", "canonical_name": "Huntington Ingalls Industries Inc", "is_public": True},
    "textron": {"ticker": "TXT", "canonical_name": "Textron Inc", "is_public": True},
    "dxc technology": {"ticker": "DXC", "canonical_name": "DXC Technology Company", "is_public": True},
    "accenture": {"ticker": "ACN", "canonical_name": "Accenture plc", "is_public": True},
    "deloitte": {"ticker": None, "canonical_name": "Deloitte Consulting LLP", "is_public": False},
    "ibm": {"ticker": "IBM", "canonical_name": "International Business Machines Corporation", "is_public": True},
    "microsoft": {"ticker": "MSFT", "canonical_name": "Microsoft Corporation", "is_public": True},
    "amazon": {"ticker": "AMZN", "canonical_name": "Amazon.com Inc", "is_public": True},
    "aws": {"ticker": "AMZN", "canonical_name": "Amazon Web Services Inc", "is_public": True},
    "google": {"ticker": "GOOGL", "canonical_name": "Alphabet Inc", "is_public": True},
    "palantir": {"ticker": "PLTR", "canonical_name": "Palantir Technologies Inc", "is_public": True},
    "anduril": {"ticker": None, "canonical_name": "Anduril Industries Inc", "is_public": False},
}


def normalize_name(name: str) -> str:
    """Normalize a company name for lookup.

    Strips legal suffixes, punctuation, and extra whitespace; lowercases.

    Args:
        name: Raw company name.

    Returns:
        Normalized string suitable for dictionary lookup.
    """
    # Unicode normalization
    text = unicodedata.normalize("NFKD", name)
    text = text.lower()
    text = _NON_ALPHA.sub(" ", text)
    text = _STRIP_SUFFIXES.sub(" ", text)
    text = _WHITESPACE.sub(" ", text).strip()
    return text


class EntityResolverAgent(BaseAgent):
    """Three-tier entity resolver.

    Tier 1 — Deterministic: normalized name → known_aliases.json
    Tier 2 — Fuzzy: rapidfuzz token_sort_ratio, threshold=85
    Tier 3 — LLM: Claude Haiku prompt for unresolved entities

    Args:
        aliases_path: Path to JSON file with additional aliases.
        llm_threshold: Minimum award amount (USD) to justify LLM call.
        fuzzy_threshold: Minimum rapidfuzz score to accept match.
    """

    def __init__(
        self,
        aliases_path: str | None = None,
        llm_threshold: float = 1_000_000,
        fuzzy_threshold: float = 85.0,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="EntityResolverAgent", **kwargs)
        self.llm_threshold = llm_threshold
        self.fuzzy_threshold = fuzzy_threshold
        self._aliases = dict(DEFAULT_ALIASES)
        self._llm_cache: dict[str, dict[str, Any]] = {}

        # Load extra aliases from file
        if aliases_path and Path(aliases_path).exists():
            try:
                extra = json.loads(Path(aliases_path).read_text())
                self._aliases.update({k.lower(): v for k, v in extra.items()})
                logger.info(f"Loaded {len(extra)} extra aliases from {aliases_path}")
            except Exception as exc:
                logger.warning(f"Could not load aliases from {aliases_path}: {exc}")

        # Load bundled mappings if present
        bundled = Path(__file__).parent.parent.parent / "mappings" / "known_aliases.json"
        if bundled.exists():
            try:
                extra = json.loads(bundled.read_text())
                self._aliases.update({k.lower(): v for k, v in extra.items()})
            except Exception:
                pass

        # Build fuzzy corpus: (normalized_key, alias_data) pairs
        self._fuzzy_corpus: list[tuple[str, dict[str, Any]]] = [
            (k, v) for k, v in self._aliases.items()
        ]

    def _tier1_deterministic(self, name: str) -> dict[str, Any] | None:
        """Exact normalized-name lookup."""
        normalized = normalize_name(name)
        result = self._aliases.get(normalized)
        if result:
            logger.debug(f"Tier1 match: '{name}' → {result.get('ticker', 'N/A')}")
            return {**result, "resolution_method": "deterministic", "confidence": 1.0}

        # Try prefix match (e.g., "Lockheed Martin Advanced Technology" → "Lockheed Martin")
        for alias_key, alias_val in self._aliases.items():
            if normalized.startswith(alias_key) or alias_key.startswith(normalized[:15]):
                logger.debug(f"Tier1 prefix match: '{name}' → {alias_key}")
                return {**alias_val, "resolution_method": "deterministic_prefix", "confidence": 0.95}

        return None

    def _tier2_fuzzy(self, name: str) -> dict[str, Any] | None:
        """Fuzzy match using rapidfuzz."""
        if not RAPIDFUZZ_AVAILABLE or not self._fuzzy_corpus:
            return None

        normalized = normalize_name(name)
        keys = [k for k, _ in self._fuzzy_corpus]

        match = rf_process.extractOne(
            normalized,
            keys,
            scorer=fuzz.token_sort_ratio,
            score_cutoff=self.fuzzy_threshold,
        )
        if match:
            matched_key, score, _ = match
            alias_data = self._aliases[matched_key]
            logger.debug(f"Tier2 fuzzy match: '{name}' → '{matched_key}' (score={score:.1f})")
            return {
                **alias_data,
                "resolution_method": "fuzzy",
                "confidence": score / 100.0,
                "matched_key": matched_key,
            }
        return None

    async def _tier3_llm(self, name: str, award_amount: float = 0) -> dict[str, Any] | None:
        """LLM fallback using Claude Haiku."""
        if not ANTHROPIC_AVAILABLE:
            return None

        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            return None

        # Check cache
        cache_key = hashlib.md5(name.encode()).hexdigest()
        if cache_key in self._llm_cache:
            return self._llm_cache[cache_key]

        prompt = f"""You are a federal contract entity resolver. Given a company name from a government contract, identify the publicly-traded parent company if one exists.

Company name: "{name}"

Respond with a JSON object only (no explanation):
{{
  "canonical_name": "Official company name",
  "ticker": "STOCK_TICKER or null if private",
  "is_public": true/false,
  "reasoning": "brief explanation"
}}

If you cannot confidently identify the company, return:
{{"canonical_name": "{name}", "ticker": null, "is_public": false, "reasoning": "unknown"}}"""

        try:
            client = anthropic.Anthropic(api_key=api_key)
            response = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=200,
                messages=[{"role": "user", "content": prompt}],
            )
            text = response.content[0].text.strip()
            # Extract JSON from response
            start = text.find("{")
            end = text.rfind("}") + 1
            if start >= 0 and end > start:
                data = json.loads(text[start:end])
                self.metrics.record_llm_call(
                    tokens=response.usage.input_tokens + response.usage.output_tokens,
                    model="claude-haiku-4-5-20251001",
                )
                result = {
                    **data,
                    "resolution_method": "llm",
                    "confidence": 0.75,
                }
                self._llm_cache[cache_key] = result
                logger.info(f"Tier3 LLM resolved: '{name}' → {data.get('ticker', 'private')}")
                return result
        except Exception as exc:
            logger.error(f"LLM resolution error for '{name}': {exc}")

        return None

    async def resolve_entity(
        self, recipient_name: str, award_amount: float = 0
    ) -> dict[str, Any]:
        """Resolve a recipient name through the three-tier waterfall.

        Args:
            recipient_name: Raw contractor name from award data.
            award_amount: Contract value (used to decide if LLM is worth calling).

        Returns:
            Resolution result with canonical_name, ticker, is_public, confidence.
        """
        # Tier 1: Deterministic
        result = self._tier1_deterministic(recipient_name)
        if result:
            return result

        # Tier 2: Fuzzy
        result = self._tier2_fuzzy(recipient_name)
        if result and result.get("confidence", 0) >= 0.90:
            return result

        # Tier 3: LLM (only for significant awards)
        if award_amount >= self.llm_threshold:
            llm_result = await self._tier3_llm(recipient_name, award_amount)
            if llm_result and llm_result.get("ticker"):
                return llm_result

        # Return fuzzy match even if lower confidence, or unresolved
        if result:
            return result

        return {
            "canonical_name": recipient_name,
            "ticker": None,
            "is_public": False,
            "resolution_method": "unresolved",
            "confidence": 0.0,
        }

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Resolve all unique recipient names in the award set.

        Args:
            context: Pipeline context with 'awards'.

        Returns:
            Context with 'entities' key populated.
        """
        awards = context.get("awards", [])

        # Collect unique recipients
        seen: dict[str, float] = {}
        for award in awards:
            name = award.get("Recipient Name") or award.get("recipient_name", "")
            if not name:
                continue
            amount = float(award.get("Award Amount") or 0)
            # Track highest award amount per recipient for LLM gating
            seen[name] = max(seen.get(name, 0), amount)

        entities: list[dict[str, Any]] = []
        for name, max_amount in seen.items():
            resolution = await self.resolve_entity(name, award_amount=max_amount)
            entity = {
                "recipient_name": name,
                **resolution,
            }
            entities.append(entity)
            logger.debug(
                f"Resolved '{name}' → {resolution.get('ticker', 'private')} "
                f"via {resolution.get('resolution_method')} "
                f"(conf={resolution.get('confidence', 0):.2f})"
            )

        # Consolidate: multiple recipient names → same ticker should produce one entity,
        # tracking all raw names as aliases.
        consolidated: dict[str, dict[str, Any]] = {}
        for entity in entities:
            key = entity.get("ticker") or entity["recipient_name"]
            if key not in consolidated:
                consolidated[key] = {**entity, "aliases": [entity["recipient_name"]]}
            else:
                # Merge: keep highest-confidence resolution, accumulate aliases
                if entity.get("confidence", 0) > consolidated[key].get("confidence", 0):
                    aliases = consolidated[key]["aliases"] + [entity["recipient_name"]]
                    consolidated[key] = {**entity, "aliases": aliases}
                else:
                    consolidated[key]["aliases"].append(entity["recipient_name"])

        entities = list(consolidated.values())

        logger.info(
            f"EntityResolver: resolved {len(entities)} unique entities "
            f"({sum(1 for e in entities if e.get('is_public'))} public) "
            f"from {len(seen)} raw recipient names"
        )

        self.metrics.records_processed += len(entities)
        context["entities"] = entities

        # Also annotate awards with entity data
        entity_map = {e["recipient_name"]: e for e in entities}
        for award in awards:
            name = award.get("Recipient Name") or award.get("recipient_name", "")
            if name in entity_map:
                ent = entity_map[name]
                award["resolved_ticker"] = ent.get("ticker")
                award["resolved_canonical"] = ent.get("canonical_name")
                award["resolution_confidence"] = ent.get("confidence")

        context["awards"] = awards
        return context

    async def health_check(self) -> dict[str, Any]:
        test = self._tier1_deterministic("Lockheed Martin Corporation")
        return {
            "healthy": test is not None,
            "agent": self.name,
            "aliases_loaded": len(self._aliases),
            "test_resolution": test,
        }
