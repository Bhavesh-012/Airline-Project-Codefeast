---

### File 2: `sql/00_pipeline_guide.sql` (Save in `sql/` folder)

```sql
/* ============================================================================
   LOYALTY MEMBER PIPELINE — COMPLETE SQL SCRIPT GUIDE & AUDIT WALKTHROUGH
   ============================================================================
   Purpose:
     Comprehensive reference documenting what each SQL script in `sql/` and
     `tests/` does, why each design decision was made, how sample records from
     `AUS.xlsx` (Mike, Jonnathan, Cristina) transform at every layer, and
     runnable audit queries to inspect the entire pipeline end-to-end.
   ============================================================================ */

USE WAREHOUSE LOYALTY_WH;
USE DATABASE LOYALTY_DB;
USE SCHEMA CORE;


/* ============================================================================
   SCRIPT 1: sql/01_setup_and_ddl.sql
   ----------------------------------------------------------------------------
   WHAT IT DOES:
     1. Provisions compute and storage:
        - `LOYALTY_WH` (XSMALL warehouse, 60-second AUTO_SUSPEND to minimize credit
          consumption, AUTO_RESUME enabled).
        - `LOYALTY_DB` database, `CORE` schema, and `@LOYALTY_STAGE` internal stage
          for staging flat files prior to ingestion.
     2. Creates the 3-layer table architecture plus an audit table:
        - `RAW_MEMBERS` (Landing Layer): Stores all business fields as `VARCHAR`
          alongside lineage metadata (`COUNTRY_CODE`, `SOURCE_FILE_NAME`,
          `INGESTED_AT`). Using `VARCHAR` prevents batch load failures when
          source files contain null or malformed dates.
        - `STG_MEMBERS` (Staging Layer): Enforces strict data types (`NUMBER`,
          `DATE`, `BOOLEAN`, `TIMESTAMP_NTZ`) and adds derived analytical columns
          (`AGE` and `STALE_MEMBER`).
        - `DQ_QUARANTINE_MEMBERS` (Audit/Rejects Table): Captures rows failing
          data quality rules, storing the full original record as a JSON
          `VARIANT` (`RAW_PAYLOAD`) and a concatenated `FAILURE_REASON`.
        - `TARGET_MEMBERS_AUS`, `TARGET_MEMBERS_USA`, `TARGET_MEMBERS_IND`
          (Target Layer): Isolated per-country destination tables with
          `UNIQUE_ID` enforced as `PRIMARY KEY`.
   ============================================================================ */


/* ============================================================================
   SCRIPT 2: sql/02_ingest_raw.sql
   ----------------------------------------------------------------------------
   WHAT IT DOES:
     1. Defines `CSV_FMT` file format:
        - `SKIP_HEADER = 1` skips the CSV column header row.
        - `FIELD_OPTIONALLY_ENCLOSED_BY = '"'` handles quoted strings safely.
        - `NULL_IF = ('', 'NULL', 'NaT')` normalizes missing values exported
          from Excel/Pandas into true SQL `NULL`s.
     2. Executes `COPY INTO RAW_MEMBERS` from `@LOYALTY_STAGE/AUS.csv`:
        - Maps positional columns `$1`..`$6` directly into `RAW_MEMBERS`.
        - Injects `'AUS'` into `COUNTRY_CODE` and `METADATA$FILENAME` into
          `SOURCE_FILE_NAME` for end-to-end data lineage.
   SAMPLE TRACE (`AUS.xlsx` -> `RAW_MEMBERS`):
     - ID 1 (Mike): Loaded with `DATE_OF_BIRTH = NULL`.
     - ID 2 (Jonnathan): Loaded with `DATE_OF_ENROLLMENT = '2021-13-13'` without
       crashing ingestion.
     - ID 3 (Cristina): Loaded cleanly with all 6 fields populated.
   ============================================================================ */


/* ============================================================================
   SCRIPT 3: sql/03_load_staging.sql
   ----------------------------------------------------------------------------
   WHAT IT DOES:
     1. Clears `STG_MEMBERS` (`TRUNCATE TABLE`) so the load is idempotent and
        safe to re-run without creating duplicate staging records.
     2. Safely parses mixed date formats:
        - Detects numeric Excel serial dates via `TRY_TO_NUMBER()` and converts
          them using `DATEADD('day', serial, '1899-12-30'::DATE)` (preventing
          Snowflake from interpreting serial numbers as Unix epoch seconds).
        - Falls back to `TRY_TO_DATE(..., 'YYYY-MM-DD')` and
          `TRY_TO_TIMESTAMP_NTZ(...)::DATE`, safely turning unparseable strings
          like `'2021-13-13'` into `NULL`.
     3. Computes derived columns:
        - `AGE`: Calendar-accurate age calculated via `DATEDIFF('year', ...)`
          minus `1` if the member's birthday has not yet occurred in the current
          calendar year.
        - `STALE_MEMBER`: Boolean flag set to `TRUE` when
          `DATEDIFF('day', DATE_OF_FLIGHT, CURRENT_DATE()) > 90`, `FALSE` when
          `<= 90`, and `NULL` when `DATE_OF_FLIGHT` is missing.
   SAMPLE TRACE (`RAW_MEMBERS` -> `STG_MEMBERS`):
     - ID 1 (Mike): `DOB = NULL`, `AGE = NULL`, `STALE_MEMBER = TRUE`.
     - ID 2 (Jonnathan): `DOB = 1997-12-13`, `ENROLLMENT = NULL` ('2021-13-13'
       nulled), `AGE = 28`, `STALE_MEMBER = TRUE`.
     - ID 3 (Cristina): `DOB = 1998-03-12`, `ENROLLMENT = 2022-03-12`,
       `FLIGHT = 2022-03-20`, `AGE = 28`, `STALE_MEMBER = TRUE`.
   ============================================================================ */


/* ============================================================================
   SCRIPT 4: sql/04_country_split.sql
   ----------------------------------------------------------------------------
   WHAT IT DOES:
     1. Resolves global deduplication ("Latest Record Wins") into a session
        temporary table (`TMP_LATEST_MEMBERS`):
        - Uses `QUALIFY ROW_NUMBER() OVER (PARTITION BY UNIQUE_ID ORDER BY
          COALESCE(DATE_OF_FLIGHT, '1900-01-01'::DATE) DESC,
          COALESCE(DATE_OF_ENROLLMENT, '1900-01-01'::DATE) DESC,
          RECORD_UPDATED_AT DESC) = 1` so only the newest record per member
          survives across all countries.
     2. Upserts winning records into each country target table (`MERGE INTO`):
        - Updates existing members (`WHEN MATCHED`) if their tier, dates, age,
          or stale status changed; inserts new members (`WHEN NOT MATCHED`).
     3. Cleans up relocated members (`DELETE`):
        - Deletes any `UNIQUE_ID` from `TARGET_MEMBERS_AUS` (and `_USA`, `_IND`)
          if `TMP_LATEST_MEMBERS` indicates the member's latest record now
          belongs to a different `COUNTRY_CODE`. This guarantees a moved member
          is never double-counted across countries.
   ============================================================================ */


/* ============================================================================
   SCRIPT 5: sql/05_json_redemptions.sql
   ----------------------------------------------------------------------------
   WHAT IT DOES:
     1. Ingests semi-structured point-redemption events into `RAW_REDEMPTION_FEED`
        using Snowflake's native `VARIANT` data type (`PARSE_JSON()`).
     2. Flattens nested reward arrays into `FACT_REDEMPTIONS`:
        - Uses `LATERAL FLATTEN(input => r.RAW_JSON:items, outer => TRUE)` to
          unnest each element of the `items` array into its own relational row
          with typed columns (`REDEMPTION_ID`, `UNIQUE_ID`, `REDEMPTION_TS`,
          `CHANNEL`, `ITEM_ID`, `REWARD_CATEGORY`, `POINTS_REDEEMED`).
        - Sample event `RED-1001` (Cristina, `member_id = 3`) expands from 1
          JSON payload into 2 rows (`FLIGHT_UPGRADE` + `LOUNGE_ACCESS`);
          `RED-1002` (Jonnathan, `member_id = 2`) produces 1 row (`EXTRA_BAGGAGE`).
     3. Creates `VW_ALL_TARGET_MEMBERS`:
        - Combines `TARGET_MEMBERS_AUS`, `TARGET_MEMBERS_USA`, and
          `TARGET_MEMBERS_IND` via `UNION ALL` while injecting `COUNTRY_CODE`.
        - Enables downstream queries to `LEFT JOIN FACT_REDEMPTIONS` back to
          member profiles across all countries in a single query.
   ============================================================================ */


/* ============================================================================
   SCRIPT 6: sql/06_data_validations.sql
   ----------------------------------------------------------------------------
   WHAT IT DOES:
     1. Evaluates 12 data quality checks against `RAW_MEMBERS` and writes
        failing rows into `DQ_QUARANTINE_MEMBERS`:
        - Mandatory field checks: missing `UNIQUE_ID`, `MEMBER_NAME`,
          `TIER_TYPE`, `DATE_OF_BIRTH`, or `DATE_OF_ENROLLMENT`.
        - Date format checks: non-null raw string where date parsing returned
          `NULL` (catches `'2021-13-13'`).
        - Domain check: `TIER_TYPE` outside `('PLT', 'GLD', 'SLV', 'BRZ')`.
        - Chronological checks: future DOB, enrollment before DOB, or flight
          before enrollment.
        - Bundles all failed rules per row into a single semicolon-delimited
          `FAILURE_REASON` via `ARRAY_TO_STRING(ARRAY_COMPACT(...), '; ')`.
     2. Audits key uniqueness across `VW_ALL_TARGET_MEMBERS` and `STG_MEMBERS`
        (`HAVING COUNT(*) > 1`), verifying 0 duplicate active members exist.
   SAMPLE TRACE (`RAW_MEMBERS` -> `DQ_QUARANTINE_MEMBERS`):
     - ID 1 (Mike): Quarantined -> `MISSING_DOB`
     - ID 2 (Jonnathan): Quarantined -> `INVALID_ENROLLMENT_DATE_FORMAT`
     - ID 3 (Cristina): Passes all checks (not quarantined).
   ============================================================================ */


/* ============================================================================
   INTEGRATION TEST: tests/test_country_move.sql
   ----------------------------------------------------------------------------
   WHAT IT DOES:
     Simulates Cristina (`UNIQUE_ID = 3`) flying in the USA (`COUNTRY_CODE = 'USA'`,
     `DATE_OF_FLIGHT = '2026-11-15'`), re-runs `04_country_split.sql`, and
     queries both `TARGET_MEMBERS_AUS` and `TARGET_MEMBERS_USA` to prove she is
     inserted into `USA` and deleted from `AUS`.
   ============================================================================ */


/* ============================================================================
   END-TO-END PIPELINE AUDIT QUERIES (Run to verify all layers in one view)
   ============================================================================ */

-- 1. Row count reconciliation across every pipeline layer
SELECT '01_RAW_MEMBERS'            AS LAYER, COUNT(*) AS ROW_COUNT FROM RAW_MEMBERS
UNION ALL
SELECT '02_STG_MEMBERS'            AS LAYER, COUNT(*) AS ROW_COUNT FROM STG_MEMBERS
UNION ALL
SELECT '03_TARGET_MEMBERS_AUS'     AS LAYER, COUNT(*) AS ROW_COUNT FROM TARGET_MEMBERS_AUS
UNION ALL
SELECT '04_TARGET_MEMBERS_USA'     AS LAYER, COUNT(*) AS ROW_COUNT FROM TARGET_MEMBERS_USA
UNION ALL
SELECT '05_TARGET_MEMBERS_IND'     AS LAYER, COUNT(*) AS ROW_COUNT FROM TARGET_MEMBERS_IND
UNION ALL
SELECT '06_DQ_QUARANTINE_MEMBERS'  AS LAYER, COUNT(*) AS ROW_COUNT FROM DQ_QUARANTINE_MEMBERS
UNION ALL
SELECT '07_RAW_REDEMPTION_FEED'    AS LAYER, COUNT(*) AS ROW_COUNT FROM RAW_REDEMPTION_FEED
UNION ALL
SELECT '08_FACT_REDEMPTIONS'       AS LAYER, COUNT(*) AS ROW_COUNT FROM FACT_REDEMPTIONS
ORDER BY LAYER;

-- 2. Final unified member + redemption analytics view
SELECT
    f.REDEMPTION_ID,
    f.UNIQUE_ID,
    m.MEMBER_NAME,
    m.TIER_TYPE,
    m.COUNTRY_CODE,
    m.AGE,
    m.STALE_MEMBER,
    f.CHANNEL,
    f.ITEM_ID,
    f.REWARD_CATEGORY,
    f.POINTS_REDEEMED,
    f.REDEMPTION_TS
FROM FACT_REDEMPTIONS f
LEFT JOIN VW_ALL_TARGET_MEMBERS m
    ON f.UNIQUE_ID = m.UNIQUE_ID
ORDER BY f.REDEMPTION_ID, f.ITEM_ID;