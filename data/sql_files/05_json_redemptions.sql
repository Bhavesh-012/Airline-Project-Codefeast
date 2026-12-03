USE WAREHOUSE LOYALTY_WH;
USE DATABASE LOYALTY_DB;
USE SCHEMA CORE;

-- 1. Raw JSON landing table using Snowflake VARIANT
CREATE OR REPLACE TABLE RAW_REDEMPTION_FEED (
    RAW_JSON     VARIANT,
    INGESTED_AT  TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

-- 2. Insert sample redemption events for Cristina (ID 3) and Jonnathan (ID 2)
INSERT INTO RAW_REDEMPTION_FEED (RAW_JSON)
SELECT PARSE_JSON($1)
FROM VALUES
    ('{
        "redemption_id": "RED-1001",
        "member_id": 3,
        "event_time": "2026-10-15T14:30:00",
        "channel": "MOBILE_APP",
        "items": [
            {"item_id": "ITM-01", "category": "FLIGHT_UPGRADE", "points_redeemed": 15000},
            {"item_id": "ITM-02", "category": "LOUNGE_ACCESS", "points_redeemed": 3000}
        ]
    }'),
    ('{
        "redemption_id": "RED-1002",
        "member_id": 2,
        "event_time": "2026-11-02T09:15:00",
        "channel": "WEB",
        "items": [
            {"item_id": "ITM-03", "category": "EXTRA_BAGGAGE", "points_redeemed": 5000}
        ]
    }');

-- 3. Flatten nested JSON items into a clean, queryable table
CREATE OR REPLACE TABLE FACT_REDEMPTIONS AS
SELECT
    r.RAW_JSON:redemption_id::VARCHAR                    AS REDEMPTION_ID,
    r.RAW_JSON:member_id::NUMBER(38,0)                   AS UNIQUE_ID,
    TRY_TO_TIMESTAMP_NTZ(r.RAW_JSON:event_time::VARCHAR) AS REDEMPTION_TS,
    r.RAW_JSON:channel::VARCHAR                          AS CHANNEL,
    item.value:item_id::VARCHAR                          AS ITEM_ID,
    item.value:category::VARCHAR                         AS REWARD_CATEGORY,
    item.value:points_redeemed::NUMBER(18,2)             AS POINTS_REDEEMED,
    r.INGESTED_AT
FROM RAW_REDEMPTION_FEED r,
LATERAL FLATTEN(input => r.RAW_JSON:items, outer => TRUE) item;

-- 4. Unified Member View across all country tables so redemptions join cleanly
CREATE OR REPLACE VIEW VW_ALL_TARGET_MEMBERS AS
SELECT *, 'AUS' AS COUNTRY_CODE FROM TARGET_MEMBERS_AUS
UNION ALL
SELECT *, 'USA' AS COUNTRY_CODE FROM TARGET_MEMBERS_USA
UNION ALL
SELECT *, 'IND' AS COUNTRY_CODE FROM TARGET_MEMBERS_IND;

-- 5. Join flattened redemptions back to member profiles
SELECT
    f.REDEMPTION_ID,
    f.UNIQUE_ID,
    m.MEMBER_NAME,
    m.TIER_TYPE,
    m.COUNTRY_CODE,
    m.STALE_MEMBER,
    f.REWARD_CATEGORY,
    f.POINTS_REDEEMED,
    f.REDEMPTION_TS
FROM FACT_REDEMPTIONS f
LEFT JOIN VW_ALL_TARGET_MEMBERS m
    ON f.UNIQUE_ID = m.UNIQUE_ID
ORDER BY f.REDEMPTION_ID, f.ITEM_ID;


SELECT COUNT(*) AS RAW_JSON_COUNT FROM RAW_REDEMPTION_FEED;

SELECT REDEMPTION_ID, UNIQUE_ID, CHANNEL, ITEM_ID, REWARD_CATEGORY, POINTS_REDEEMED
FROM FACT_REDEMPTIONS
ORDER BY REDEMPTION_ID, ITEM_ID;

-- Check the Unified Member View (VW_ALL_TARGET_MEMBERS
SELECT UNIQUE_ID, MEMBER_NAME, TIER_TYPE, COUNTRY_CODE
FROM VW_ALL_TARGET_MEMBERS
ORDER BY UNIQUE_ID;


-- Check the Final Member + Redemption Join
SELECT
    f.REDEMPTION_ID,
    f.UNIQUE_ID,
    m.MEMBER_NAME,
    m.TIER_TYPE,
    m.COUNTRY_CODE,
    m.STALE_MEMBER,
    f.REWARD_CATEGORY,
    f.POINTS_REDEEMED
FROM FACT_REDEMPTIONS f
LEFT JOIN VW_ALL_TARGET_MEMBERS m
    ON f.UNIQUE_ID = m.UNIQUE_ID
ORDER BY f.REDEMPTION_ID, f.ITEM_ID;