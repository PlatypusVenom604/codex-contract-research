-- Initial migration: create all base tables
-- Run: duckdb db/research.duckdb < db/migrations/001_initial.sql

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
