# Setup & Execution Runbook — Loyalty Member Pipeline

Operational guide for setting up the local environment, running automated unit tests, executing the Snowflake ELT pipeline end-to-end, and conducting a live demonstration.

---

## 1. Prerequisites

* **Snowflake Account:** Active Snowflake account (Trial or Enterprise) with `ACCOUNTADMIN` or equivalent privileges to create warehouses, databases, schemas, stages, and tables.
* **Python Environment:** Python 3.10 or higher installed locally.
* **Git & Editor:** Git CLI and VS Code (or any terminal/SQL editor).

---

## 2. Local Environment Setup & Unit Testing

### Step 2.1: Clone Repository & Install Dependencies
Open a terminal in your project root directory (`loyalty-member-pipeline/`) and install the required Python packages (`pandas`, `openpyxl`, `pytest`):

```powershell
git clone [https://github.com/](https://github.com/)<YOUR_USERNAME>/loyalty-member-pipeline.git
cd loyalty-member-pipeline
python -m pip install -r requirements.txt
```

> **Note:** Using `python -m pip` invokes `pip` directly through your active Python interpreter and avoids broken launcher paths if older Python versions were previously installed on Windows.

**Verification:** Confirm `pandas`, `openpyxl`, and `pytest` finish with `Successfully installed` or `Requirement already satisfied`.

---

### Step 2.2: Convert Raw Excel Input to CSV
Snowflake's `COPY INTO` command ingests CSV files natively rather than `.xlsx` workbooks. Run the preparation script to generate `data/raw/AUS.csv`:

```powershell
python src/prepare_data.py
```

**Verification:** Confirm `data/raw/AUS.csv` is created and contains the header row plus 3 member records (`Mike`, `Jonnathan`, `Cristina`).

---

### Step 2.3: Run Automated Unit Tests (`pytest`)
Execute the local unit test suite to verify date parsing (ISO strings, malformed `'2021-13-13'`, and Excel serial numbers), calendar-accurate `AGE` computation, the `> 90` days `STALE_MEMBER` boundary, and latest-record-wins deduplication:

```powershell
python -m pytest -v
```

**Expected Output:**
```text
tests/test_pipeline.py::test_parse_mixed_date_handles_dirty_aus_samples PASSED [ 25%]
tests/test_pipeline.py::test_compute_age_calendar_accuracy PASSED        [ 50%]
tests/test_pipeline.py::test_stale_member_boundary PASSED                [ 75%]
tests/test_pipeline.py::test_latest_record_wins_deduplication PASSED     [100%]
```

---

## 3. Snowflake Pipeline Execution (Step-by-Step)

Log into **Snowflake Snowsight** and execute each step in exact numerical order.

### Step 3.1: Provision Environment & Create Tables (`sql/01_setup_and_ddl.sql`)
1. Navigate to **Projects → Worksheets → `+` (SQL Worksheet)**.
2. Paste the contents of `sql/01_setup_and_ddl.sql` and click **Run All (`▶`)**.

**What it creates:**
* Warehouse `LOYALTY_WH` (`XSMALL`, `AUTO_SUSPEND = 60`), Database `LOYALTY_DB`, Schema `CORE`, and Internal Stage `@LOYALTY_STAGE`.
* Tables: `RAW_MEMBERS`, `STG_MEMBERS`, `DQ_QUARANTINE_MEMBERS`, `TARGET_MEMBERS_AUS`, `TARGET_MEMBERS_USA`, and `TARGET_MEMBERS_IND`.

**Verification:** Run `SHOW TABLES IN SCHEMA LOYALTY_DB.CORE;` and confirm all 6 tables appear.

---

### Step 3.2: Upload `AUS.csv` to Snowflake Stage
1. In the left sidebar, navigate to **Data → Databases → `LOYALTY_DB` → `CORE` → Stages → `LOYALTY_STAGE`**.
2. Click **`+ Files`** (top right), select `data/raw/AUS.csv`, and click **Upload**.

**Verification:** Run the commands below in a worksheet to confirm the file is staged and readable:
```sql
USE WAREHOUSE LOYALTY_WH;
USE DATABASE LOYALTY_DB;
USE SCHEMA CORE;

LIST @LOYALTY_STAGE;
```
Confirm `AUS.csv` appears in the output list.

---

### Step 3.3: Ingest Raw Data (`sql/02_ingest_raw.sql`)
1. Open a worksheet, paste `sql/02_ingest_raw.sql`, and click **Run All (`▶`)**.
2. Creates `LOYALTY_DB.CORE.CSV_FMT` and executes `COPY INTO RAW_MEMBERS`.

**Verification:**
```sql
SELECT * FROM RAW_MEMBERS ORDER BY UNIQUE_ID;
```
* **Expected Result:** **3 rows** (`1` Mike with `NULL` DOB, `2` Jonnathan with `'2021-13-13'` enrollment date, `3` Cristina) with `COUNTRY_CODE = 'AUS'`.

---

### Step 3.4: Cleanse & Enrich Staging (`sql/03_load_staging.sql`)
1. Open a worksheet, paste `sql/03_load_staging.sql`, and click **Run All (`▶`)**.
2. Parses both ISO dates and Excel serial numbers (`1899-12-30` epoch offset), safely nulls invalid dates, and computes `AGE` and `STALE_MEMBER`.

**Verification:**
```sql
SELECT UNIQUE_ID, MEMBER_NAME, DATE_OF_BIRTH, DATE_OF_ENROLLMENT, DATE_OF_FLIGHT, AGE, STALE_MEMBER
FROM STG_MEMBERS
ORDER BY UNIQUE_ID;
```
* **Expected Result:**
  * `ID 1` (Mike): `DOB = NULL`, `AGE = NULL`, `STALE_MEMBER = TRUE`
  * `ID 2` (Jonnathan): `DOB = 1997-12-13`, `ENROLLMENT = NULL`, `AGE = 28`, `STALE_MEMBER = TRUE`
  * `ID 3` (Cristina): `DOB = 1998-03-12`, `ENROLLMENT = 2022-03-12`, `FLIGHT = 2022-03-20`, `AGE = 28`, `STALE_MEMBER = TRUE`

---

### Step 3.5: Split Members by Country (`sql/04_country_split.sql`)
1. Open a worksheet, paste `sql/04_country_split.sql`, and click **Run All (`▶`)**.
2. Applies `QUALIFY ROW_NUMBER()` ("latest record wins"), upserts (`MERGE`) into country target tables, and removes relocated members from old country tables (`DELETE`).

**Verification:**
```sql
SELECT * FROM TARGET_MEMBERS_AUS ORDER BY UNIQUE_ID;
```
* **Expected Result:** **3 rows** populated in `TARGET_MEMBERS_AUS`.

---

### Step 3.6: Flatten JSON Redemptions & Join Profiles (`sql/05_json_redemptions.sql`)
1. Open a worksheet, paste `sql/05_json_redemptions.sql`, and click **Run All (`▶`)**.
2. Loads nested JSON into `RAW_REDEMPTION_FEED` (`VARIANT`), flattens `items` into `FACT_REDEMPTIONS` via `LATERAL FLATTEN`, creates `VW_ALL_TARGET_MEMBERS`, and joins redemptions to member profiles.

**Verification:**
```sql
SELECT
    f.REDEMPTION_ID, f.UNIQUE_ID, m.MEMBER_NAME, m.TIER_TYPE,
    m.COUNTRY_CODE, f.REWARD_CATEGORY, f.POINTS_REDEEMED
FROM FACT_REDEMPTIONS f
LEFT JOIN VW_ALL_TARGET_MEMBERS m ON f.UNIQUE_ID = m.UNIQUE_ID
ORDER BY f.REDEMPTION_ID, f.ITEM_ID;
```
* **Expected Result:** **3 rows**—2 rows for Cristina (`ID 3`, `SLV`, `AUS`, `15000` and `3000` points) and 1 row for Jonnathan (`ID 2`, `GLD`, `AUS`, `5000` points).

---

### Step 3.7: Run Data Quality Validations (`sql/06_data_validations.sql`)
1. Open a worksheet, paste `sql/06_data_validations.sql`, and click **Run All (`▶`)**.
2. Evaluates 12 validation checks against `RAW_MEMBERS`, routes invalid rows into `DQ_QUARANTINE_MEMBERS`, and verifies key uniqueness.

**Verification:**
```sql
-- Check quarantined records (Expected: 2 rows)
SELECT UNIQUE_ID, COUNTRY_CODE, FAILURE_REASON
FROM DQ_QUARANTINE_MEMBERS
ORDER BY UNIQUE_ID;

-- Check cross-country key uniqueness (Expected: 0 rows)
SELECT UNIQUE_ID, COUNT(*) AS CNT
FROM VW_ALL_TARGET_MEMBERS
GROUP BY UNIQUE_ID
HAVING COUNT(*) > 1;
```
* **Expected Result:** `DQ_QUARANTINE_MEMBERS` lists `ID 1` (`MISSING_DOB`) and `ID 2` (`INVALID_ENROLLMENT_DATE_FORMAT`); uniqueness query returns **0 rows**.

---

## 4. Cross-Country Move Integration Test & Live Demo Guide

### Running the Relocation Test (`tests/test_country_move.sql`)
To demonstrate "latest record wins" when a member relocates countries:
1. Run `tests/test_country_move.sql` in Snowflake to insert a newer `USA` flight record (`2026-11-15`) for Cristina (`UNIQUE_ID = 3`).
2. Re-run `sql/04_country_split.sql`.
3. Verify Cristina now appears in `TARGET_MEMBERS_USA` and has been automatically deleted from `TARGET_MEMBERS_AUS`.
4. Reset back to baseline state after testing:
   ```sql
   DELETE FROM STG_MEMBERS WHERE SOURCE_FILE_NAME = 'USA_simulated.csv';
   TRUNCATE TABLE TARGET_MEMBERS_USA;
   ```
   Then re-run `sql/04_country_split.sql`.

### 5-Minute Live Demo Flow
1. **VS Code (`1 min`):** Show repository layout and run `python -m pytest -v` to demonstrate passing unit tests.
2. **Data Quality (`1 min`):** Query `RAW_MEMBERS` vs. `DQ_QUARANTINE_MEMBERS` to show how Mike's `NULL` DOB and Jonnathan's `'2021-13-13'` were caught without breaking ingestion.
3. **Transformations & Country Split (`1.5 min`):** Query `STG_MEMBERS` (`AGE`, `STALE_MEMBER`) and run `tests/test_country_move.sql` live to show Cristina moving from `AUS` to `USA`.
4. **JSON Flattening & Analytics Join (`1.5 min`):** Query `RAW_REDEMPTION_FEED` (`VARIANT`) alongside the joined `FACT_REDEMPTIONS` + `VW_ALL_TARGET_MEMBERS` output.

---

## 5. Troubleshooting Quick Reference

| Error / Symptom | Root Cause | Fix |
| :--- | :--- | :--- |
| `Object 'LOYALTY_STAGE' does not exist` when running `SELECT * FROM LOYALTY_STAGE` | Stages are file directories, not relational tables. | Use `LIST @LOYALTY_STAGE;` or `SELECT $1..$6 FROM @LOYALTY_STAGE/AUS.csv (FILE_FORMAT => 'LOYALTY_DB.CORE.CSV_FMT');`. |
| `File format 'CSV' does not exist or not authorized` | Missing database/schema context in the active worksheet. | Run `USE DATABASE LOYALTY_DB; USE SCHEMA CORE;` and reference `LOYALTY_DB.CORE.CSV_FMT`. |
| Valid dates turn into `1970-01-01` in `STG_MEMBERS` | Excel exported numeric serial dates, which Snowflake's `TRY_TO_DATE()` treats as Unix epoch seconds. | Use `DATEADD('day', TRY_TO_NUMBER(col), '1899-12-30'::DATE)` when `TRY_TO_NUMBER(col)` is non-null (already implemented in `03_load_staging.sql`). |
| `Fatal error in launcher` when running `pip` on Windows | Standalone `pip.exe` points to an uninstalled Python path. | Run `python -m pip install -r requirements.txt` and `python -m pytest -v`. |