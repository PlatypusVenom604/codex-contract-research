# Executive Brief Template

This template is used by agent_brief.py to generate the executive research brief.
The actual template string is in the agent; this file provides documentation.

## Brief Sections

1. **Executive Summary** - One paragraph with key statistics
2. **Top 10 Contractors** - Ranked table by total award value  
3. **Agency Spending** - Breakdown by awarding agency
4. **Sector Distribution** - NAICS-based sector analysis
5. **Notable Awards** - Individual awards over $100M
6. **Anomalies & Flags** - Data quality and statistical anomalies
7. **Financial Context** - Market data for public contractors
8. **Recent News** - Headlines from Google News RSS
9. **Data Quality** - Pipeline quality metrics
10. **Strategic Insights** - LLM-generated analysis

## Formatting Notes
- All dollar amounts formatted with commas and $ prefix
- Tables use Markdown pipe format
- Dates in ISO 8601 (YYYY-MM-DD)
- Section headers use ## (h2)
