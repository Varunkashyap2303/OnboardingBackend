import os
import time
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

import psycopg2
from psycopg2 import sql
from psycopg2.extras import execute_batch
import requests
import pandas as pd

# ---------- CONFIG ----------
DB_HOST = "melparkingpg2025.postgres.database.azure.com"
DB_NAME = "parkingdb"
DB_USER = "parkingadmin"  # Update this to your working username
DB_PASS = "ParkingDB2025"
SSL_MODE = "require"

API_URL = "https://data.melbourne.vic.gov.au/api/explore/v2.1/catalog/datasets/on-street-parking-bay-sensors/records"
REQUEST_LIMIT = 100        
POLL_INTERVAL_SEC = 120    

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")

# ---------- DB HELPERS ----------
def _connect(db: str):
    return psycopg2.connect(
        host=DB_HOST,
        dbname=db,
        user=DB_USER,
        password=DB_PASS,
        sslmode=SSL_MODE
    )

def ensure_database():
    """Create parkingdb if it doesn't exist."""
    conn = _connect("postgres")
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DB_NAME,))
            exists = cur.fetchone() is not None
            if not exists:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB_NAME)))
                log.info("Created database %s", DB_NAME)
            else:
                log.info("Database %s already exists", DB_NAME)
    finally:
        conn.close()

def init_schema():
    """Create tables and indexes if not exist."""
    schema_sql = """
    CREATE TABLE IF NOT EXISTS status_history (
      kerbside_id       TEXT NOT NULL,
      zone_number       TEXT,
      status_desc       TEXT,
      status_norm       TEXT CHECK (status_norm IN ('UNOCCUPIED','OCCUPIED','UNKNOWN')),
      status_timestamp  TIMESTAMPTZ,
      lastupdated       TIMESTAMPTZ,
      latitude          DOUBLE PRECISION,
      longitude         DOUBLE PRECISION,
      inserted_at       TIMESTAMPTZ DEFAULT now(),
      PRIMARY KEY (kerbside_id, status_timestamp)
    );

    CREATE TABLE IF NOT EXISTS current_status (
      kerbside_id       TEXT PRIMARY KEY,
      zone_number       TEXT,
      status_desc       TEXT,
      status_norm       TEXT CHECK (status_norm IN ('UNOCCUPIED','OCCUPIED','UNKNOWN')),
      status_timestamp  TIMESTAMPTZ,
      lastupdated       TIMESTAMPTZ,
      latitude          DOUBLE PRECISION,
      longitude         DOUBLE PRECISION,
      updated_at        TIMESTAMPTZ DEFAULT now()
    );

    CREATE INDEX IF NOT EXISTS idx_current_status_free ON current_status (status_norm, status_timestamp DESC);
    CREATE INDEX IF NOT EXISTS idx_current_status_geo  ON current_status (latitude, longitude);
    CREATE INDEX IF NOT EXISTS idx_history_kerb_ts     ON status_history (kerbside_id, status_timestamp DESC);
    """
    conn = _connect(DB_NAME)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(schema_sql)
        log.info("Schema ready.")
    finally:
        conn.close()

# ---------- API HELPERS (Updated for Melbourne API) ----------
def _parse_melbourne_location(location_dict) -> Tuple[float | None, float | None]:
    """Parse Melbourne API location format: {'lat': -37.820, 'lon': 144.954}"""
    if not isinstance(location_dict, dict):
        return None, None
    
    try:
        lat = location_dict.get("lat")
        lon = location_dict.get("lon")
        
        if lat is not None and lon is not None:
            return float(lat), float(lon)
    except (ValueError, TypeError):
        pass
    
    return None, None

def _normalize_melbourne_status(status_desc: str) -> str:
    """Normalize Melbourne API status descriptions."""
    if not isinstance(status_desc, str):
        return "UNKNOWN"
    
    status_lower = status_desc.strip().lower()
    
    if status_lower == "present":
        return "OCCUPIED"
    elif status_lower == "unoccupied":
        return "UNOCCUPIED"
    else:
        log.warning(f"Unknown status description: '{status_desc}'")
        return "UNKNOWN"

def _fetch_page(limit: int, offset: int):
    """Fetch a page of results from Melbourne API."""
    params = {
        "limit": limit,
        "offset": offset
    }
    
    log.debug(f"Fetching: limit={limit}, offset={offset}")
    
    try:
        response = requests.get(API_URL, params=params, timeout=30)
        response.raise_for_status()
        
        data = response.json()
        
        if isinstance(data, dict):
            results = data.get("results", [])
            total_count = data.get("total_count")
            
            log.debug(f"Got {len(results)} results, total_count={total_count}")
            return results, total_count
        else:
            log.warning(f"Unexpected response format: {type(data)}")
            return [], None
            
    except requests.exceptions.RequestException as e:
        log.error(f"API request failed: {e}")
        raise
    except Exception as e:
        log.error(f"Unexpected error fetching data: {e}")
        raise

def fetch_snapshot_rows() -> List[list]:
    """Fetch all parking data and convert to database rows."""
    log.info("Fetching parking data from Melbourne API...")
    
    all_results = []
    offset = 0
    total_fetched = 0
    
    while True:
        try:
            page_results, total_count = _fetch_page(REQUEST_LIMIT, offset)
            
            if not page_results:
                log.info("No more results to fetch")
                break
            
            all_results.extend(page_results)
            offset += len(page_results)
            total_fetched += len(page_results)
            
            log.info(f"Fetched {total_fetched} records so far...")
            
            # Check if we've got everything
            if total_count is not None and total_fetched >= total_count:
                log.info(f"Fetched all {total_count} available records")
                break
            
            # Safety check to prevent infinite loops
            if len(page_results) < REQUEST_LIMIT:
                log.info("Got partial page - assuming end of data")
                break
                
        except Exception as e:
            log.error(f"Error fetching page at offset {offset}: {e}")
            # Continue with what we have rather than failing completely
            break
    
    log.info(f"Processing {len(all_results)} records into database format...")
    
    # Convert to database rows
    rows: List[list] = []
    
    for i, record in enumerate(all_results):
        try:
            # Extract fields from Melbourne API format
            # The data is directly in the record, not nested
            kerbside_id = str(record.get("kerbsideid", ""))
            zone_number = record.get("zone_number")
            status_desc = record.get("status_description", "")
            status_timestamp = record.get("status_timestamp")
            lastupdated = record.get("lastupdated")
            location = record.get("location", {})
            
            # Parse location
            lat, lon = _parse_melbourne_location(location)
            
            # Normalize status
            status_norm = _normalize_melbourne_status(status_desc)
            
            # Parse timestamps
            try:
                status_ts = pd.to_datetime(status_timestamp, errors="coerce", utc=True) if status_timestamp else None
                last_updated = pd.to_datetime(lastupdated, errors="coerce", utc=True) if lastupdated else None
            except Exception as e:
                log.warning(f"Error parsing timestamps for record {i}: {e}")
                status_ts = None
                last_updated = None
            
            # Convert zone_number to string (it can be None)
            zone_str = str(zone_number) if zone_number is not None else None
            
            # Create database row
            row = [
                kerbside_id,
                zone_str,
                status_desc,
                status_norm,
                status_ts.to_pydatetime() if pd.notna(status_ts) else None,
                last_updated.to_pydatetime() if pd.notna(last_updated) else None,
                lat,
                lon
            ]
            
            # Validate essential fields
            if kerbside_id and status_desc:
                rows.append(row)
            else:
                log.warning(f"Skipping record {i} - missing essential fields: kerbside_id='{kerbside_id}', status_desc='{status_desc}'")
                
        except Exception as e:
            log.warning(f"Error processing record {i}: {e}")
            continue
    
    log.info(f"Successfully processed {len(rows)} records out of {len(all_results)} fetched")
    
    # Log some statistics
    if rows:
        status_counts = {}
        location_count = 0
        
        for row in rows:
            status = row[3]  # status_norm
            status_counts[status] = status_counts.get(status, 0) + 1
            
            if row[6] is not None and row[7] is not None:  # lat, lon
                location_count += 1
        
        log.info(f"Status breakdown: {status_counts}")
        log.info(f"Records with location data: {location_count}")
    
    return rows

# ---------- UPSERT (unchanged) ----------
def upsert_rows(rows: List[list]):
    if not rows:
        return 0, 0
    conn = _connect(DB_NAME)
    inserted_hist = 0
    upserted_cur = 0
    try:
        with conn:
            with conn.cursor() as cur:
                # Insert history (ignore duplicates on same kerb+timestamp)
                execute_batch(cur, """
                    INSERT INTO status_history
                      (kerbside_id, zone_number, status_desc, status_norm, status_timestamp, lastupdated, latitude, longitude)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (kerbside_id, status_timestamp) DO NOTHING
                """, rows, page_size=1000)
                inserted_hist = cur.rowcount

            with conn.cursor() as cur:
                # Upsert current status
                execute_batch(cur, """
                    INSERT INTO current_status
                      (kerbside_id, zone_number, status_desc, status_norm, status_timestamp, lastupdated, latitude, longitude, updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())
                    ON CONFLICT (kerbside_id) DO UPDATE SET
                      zone_number = EXCLUDED.zone_number,
                      status_desc = EXCLUDED.status_desc,
                      status_norm = EXCLUDED.status_norm,
                      status_timestamp = EXCLUDED.status_timestamp,
                      lastupdated = EXCLUDED.lastupdated,
                      latitude = EXCLUDED.latitude,
                      longitude = EXCLUDED.longitude,
                      updated_at = now()
                """, rows, page_size=1000)
                upserted_cur = cur.rowcount
    finally:
        conn.close()
    return inserted_hist, upserted_cur

# ---------- MAIN LOOP ----------
def main_once():
    """Run one ingestion cycle."""
    log.info("=== Starting ingestion cycle ===")
    
    try:
        rows = fetch_snapshot_rows()
        log.info("Fetched %d rows from API", len(rows))
        
        if rows:
            inserted_hist, upserted_cur = upsert_rows(rows)
            log.info("History inserted=%s | Current upserted=%s", inserted_hist, upserted_cur)
            
            # Verify the data was inserted
            conn = _connect(DB_NAME)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM current_status")
                    total = cur.fetchone()[0]
                    
                    cur.execute("SELECT COUNT(*) FROM current_status WHERE status_norm = 'UNOCCUPIED'")
                    available = cur.fetchone()[0]
                    
                    log.info(f"Database now has {total} total spots, {available} available")
            finally:
                conn.close()
        else:
            log.warning("No data fetched from API")
            
    except Exception as e:
        log.exception(f"Error in ingestion cycle: {e}")
        raise

if __name__ == "__main__":
    log.info("Starting Melbourne Parking Data Ingestion")
    log.info(f"API URL: {API_URL}")
    
    # One-time setup
    try:
        ensure_database()
        init_schema()
        log.info("Database setup complete")
    except Exception as e:
        log.error(f"Database setup failed: {e}")
        exit(1)
    
    # Run one cycle first to test
    try:
        log.info("Running initial ingestion cycle...")
        main_once()
        log.info("Initial ingestion successful!")
        
        # Ask user if they want to continue with polling
        print("\n" + "="*50)
        print("Initial data ingestion completed successfully!")
        print("\nOptions:")
        print("1. Press Ctrl+C to stop here")
        print("2. Let it continue polling every 2 minutes")
        print("="*50)
        
        # Run forever with polling
        while True:
            log.info(f"Waiting {POLL_INTERVAL_SEC} seconds before next cycle...")
            time.sleep(POLL_INTERVAL_SEC)
            
            try:
                main_once()
            except Exception as e:
                log.exception("Ingestion error: %s", e)
                # Continue running even if one cycle fails
                
    except KeyboardInterrupt:
        log.info("Stopping ingestion (Ctrl+C pressed)")
    except Exception as e:
        log.error(f"Fatal error: {e}")
        exit(1)