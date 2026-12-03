# Loyalty Member Data Pipeline (Snowflake & Python)

An end-to-end ELT data engineering pipeline built on **Snowflake** and **Python** that ingests airline loyalty member profiles (`AUS.xlsx`) and semi-structured JSON point-redemption feeds, enforces schema-on-read resilience, computes derived member metrics, routes relocated members across country target tables using a **"latest record wins"** strategy, flattens nested JSON events, and isolates corrupt records into a data quality quarantine table.

---

## 1. Architecture & End-to-End Data Flow

```text
[Local Input Files]           [Snowflake Stage]         [Raw / Landing Layer]
  AUS.xlsx ──(prepare_data.py)──► AUS.csv ──► @LOYALTY_STAGE ──► RAW_MEMBERS (All VARCHAR)
                                                                      │
                                      ┌───────────────────────────────┴───────────────────────────────┐
                                      ▼                                                               ▼
                       [Staging & Enrichment Layer]                                    [Data Quality & Audit Layer]
                        STG_MEMBERS (Typed + Derived)                                   DQ_QUARANTINE_MEMBERS
                        • AGE (Calendar-accurate)                                       • Catches NULL mandatory fields
                        • STALE_MEMBER (Flight > 90d)                                   • Catches invalid dates ('2021-13-13')
                                      │                                                 • Captures full VARIANT payload
                                      ▼
                     [Global Deduplication & Routing]
                      TMP_LATEST_MEMBERS (ROW_NUMBER)
                      • Latest record wins per UNIQUE_ID
                                      │
                 ┌────────────────────┼────────────────────┐
                 ▼                    ▼                    ▼
       TARGET_MEMBERS_AUS   TARGET_MEMBERS_USA   TARGET_MEMBERS_IND
                 │                    │                    │
                 └────────────────────┼────────────────────┘
                                      ▼
                       VW_ALL_TARGET_MEMBERS (Unified View)
                                      ▲
                                      │ LEFT JOIN ON UNIQUE_ID
                                      │
  JSON Redemption Feed ──► RAW_REDEMPTION_FEED (VARIANT) ──(LATERAL FLATTEN)──► FACT_REDEMPTIONS



  NOTE :- For Running this project refer RUNBOOK.md file specifically.