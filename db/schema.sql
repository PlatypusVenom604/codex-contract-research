CREATE TABLE IF NOT EXISTS awards (
    award_id TEXT PRIMARY KEY,
    recipient_name TEXT,
    recipient_uei TEXT,
    award_amount DOUBLE,
    description TEXT,
    awarding_agency TEXT,
    awarding_sub_agency TEXT,
    start_date DATE,
    end_date DATE,
    naics_code TEXT,
    naics_description TEXT,
    psc_code TEXT,
    recipient_id TEXT,
    raw_json TEXT,
    ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_awards_recipient_uei ON awards(recipient_uei);
CREATE INDEX IF NOT EXISTS idx_awards_naics ON awards(naics_code);
CREATE INDEX IF NOT EXISTS idx_awards_amount ON awards(award_amount);

CREATE TABLE IF NOT EXISTS recipients (
    recipient_id TEXT PRIMARY KEY,
    recipient_uei TEXT UNIQUE,
    recipient_name TEXT,
    location_city TEXT,
    location_state TEXT,
    location_country TEXT,
    business_types TEXT,
    raw_json TEXT,
    ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS entities (
    entity_id TEXT PRIMARY KEY,
    canonical_name TEXT,
    ticker TEXT,
    exchange TEXT,
    is_public BOOLEAN,
    confidence DOUBLE,
    resolution_method TEXT,
    reasoning TEXT,
    uei_list TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_entities_ticker ON entities(ticker);

CREATE TABLE IF NOT EXISTS financials (
    ticker TEXT PRIMARY KEY,
    market_cap DOUBLE,
    revenue DOUBLE,
    net_income DOUBLE,
    total_assets DOUBLE,
    sector TEXT,
    industry TEXT,
    employees INTEGER,
    pe_ratio DOUBLE,
    forward_pe DOUBLE,
    price DOUBLE,
    beta DOUBLE,
    fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS validations (
    validation_id TEXT PRIMARY KEY,
    run_id TEXT,
    award_id TEXT,
    validation_type TEXT,
    status TEXT,
    message TEXT,
    severity TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id TEXT PRIMARY KEY,
    stage TEXT,
    agent_name TEXT,
    status TEXT,
    error_message TEXT,
    input_size INTEGER,
    output_size INTEGER,
    duration_ms INTEGER,
    started_at TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key TEXT PRIMARY KEY,
    prompt_hash TEXT,
    response TEXT,
    model TEXT,
    tokens_used INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_llm_cache_hash ON llm_cache(prompt_hash);

CREATE TABLE IF NOT EXISTS api_cache (
    cache_key TEXT PRIMARY KEY,
    endpoint TEXT,
    params_hash TEXT,
    response TEXT,
    status_code INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP
);
