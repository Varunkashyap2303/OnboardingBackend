import os
import time
import logging
import json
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

# Enhanced logging
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
log = logging.getLogger("debug_ingest")

# ---------- DB HELPERS ----------
def _connect(db: str):
    return psycopg2.connect(
        host=DB_HOST,
        dbname=db,
        user=DB_USER,
        password=DB_PASS,
        sslmode=SSL_MODE
    )

def test_api_response():
    """Test the API response structure and content."""
    log.info("Testing Melbourne parking API...")
    
    try:
        # Test with minimal parameters first
        test_params = {"limit": 10, "offset": 0}
        log.info(f"Making request to: {API_URL}")
        log.info(f"Parameters: {test_params}")
        
        response = requests.get(API_URL, params=test_params, timeout=30)
        
        log.info(f"Response status: {response.status_code}")
        log.info(f"Response headers: {dict(response.headers)}")
        
        if response.status_code != 200:
            log.error(f"API returned status {response.status_code}")
            log.error(f"Response text: {response.text}")
            return None
        
        try:
            data = response.json()
            log.info(f"Response type: {type(data)}")
            
            # Save raw response for inspection
            with open("melbourne_parking_api_debug.json", "w") as f:
                json.dump(data, f, indent=2, default=str)
            log.info("Saved raw API response to melbourne_parking_api_debug.json")
            
            # Analyze structure for Melbourne API v2.1
            if isinstance(data, dict):
                log.info(f"Response keys: {list(data.keys())}")
                
                if "results" in data:
                    results = data["results"]
                    log.info(f"Results count: {len(results) if isinstance(results, list) else 'Not a list'}")
                    
                    if isinstance(results, list) and len(results) > 0:
                        log.info("First record structure:")
                        first_record = results[0]
                        log.info(f"Record type: {type(first_record)}")
                        
                        # Melbourne API v2.1 structure analysis
                        if isinstance(first_record, dict):
                            log.info(f"Top-level keys: {list(first_record.keys())}")
                            
                            # Look for the actual data - could be in different places
                            possible_data_keys = ['record', 'fields', 'data', 'properties']
                            actual_data = None
                            
                            for key in possible_data_keys:
                                if key in first_record:
                                    actual_data = first_record[key]
                                    log.info(f"Found data in '{key}' field")
                                    break
                            
                            if actual_data is None:
                                # Data might be at root level
                                actual_data = first_record
                                log.info("Data appears to be at root level of record")
                            
                            if isinstance(actual_data, dict):
                                log.info(f"Data fields: {list(actual_data.keys())}")
                                
                                # Look for parking-specific fields
                                parking_fields = []
                                for field in actual_data.keys():
                                    field_lower = field.lower()
                                    if any(keyword in field_lower for keyword in 
                                          ['kerb', 'parking', 'status', 'zone', 'location', 'sensor', 'bay']):
                                        parking_fields.append(field)
                                
                                log.info(f"Parking-related fields found: {parking_fields}")
                                
                                # Show sample values for all fields
                                log.info("All field values in first record:")
                                for key, value in actual_data.items():
                                    log.info(f"  {key}: {value} ({type(value).__name__})")
                            
                            # Also check if there are any geometry/location fields at top level
                            if 'geometry' in first_record:
                                log.info(f"Geometry field: {first_record['geometry']}")
                            if 'location' in first_record:
                                log.info(f"Location field: {first_record['location']}")
                        
                        log.info("Full first record structure:")
                        log.info(json.dumps(first_record, indent=2, default=str))
                
                # Check pagination info
                if "total_count" in data:
                    log.info(f"Total records available: {data['total_count']}")
                if "nhits" in data:
                    log.info(f"Total hits: {data['nhits']}")
                    
            return data
            
        except json.JSONDecodeError as e:
            log.error(f"Failed to parse JSON: {e}")
            log.error(f"Response text (first 1000 chars): {response.text[:1000]}")
            return None
            
    except requests.exceptions.RequestException as e:
        log.error(f"Request failed: {e}")
        return None

def debug_data_parsing(api_response):
    """Debug the data parsing process."""
    log.info("Debugging data parsing...")
    
    if not api_response:
        log.error("No API response to parse")
        return []
    
    # Extract results
    if isinstance(api_response, dict):
        results = api_response.get("results", [])
    elif isinstance(api_response, list):
        results = api_response
    else:
        log.error(f"Unexpected API response type: {type(api_response)}")
        return []
    
    log.info(f"Processing {len(results)} records...")
    
    parsed_rows = []
    parsing_errors = []
    
    for i, rec in enumerate(results[:5]):  # Debug first 5 records
        log.info(f"\n--- Processing record {i+1} ---")
        
        try:
            # Extract the actual data
            if isinstance(rec, dict) and "record" in rec:
                data = rec["record"]
            else:
                data = rec
                
            log.info(f"Data keys: {list(data.keys()) if isinstance(data, dict) else 'Not a dict'}")
            
            # Extract fields using the helper function
            lastupdated = _norm_get(data, "Lastupdated")
            status_ts   = _norm_get(data, "Status_Timestamp") 
            zone        = _norm_get(data, "Zone_Number")
            status_desc = _norm_get(data, "Status_Description")
            kerb        = _norm_get(data, "KerbsideID")
            loc         = _norm_get(data, "Location")
            
            log.info(f"Extracted fields:")
            log.info(f"  KerbsideID: {kerb} ({type(kerb).__name__})")
            log.info(f"  Zone_Number: {zone} ({type(zone).__name__})")
            log.info(f"  Status_Description: {status_desc} ({type(status_desc).__name__})")
            log.info(f"  Status_Timestamp: {status_ts} ({type(status_ts).__name__})")
            log.info(f"  Lastupdated: {lastupdated} ({type(lastupdated).__name__})")
            log.info(f"  Location: {loc} ({type(loc).__name__})")
            
            # Parse location
            lat, lon = _parse_loc(loc)
            log.info(f"  Parsed location: lat={lat}, lon={lon}")
            
            # Parse timestamps
            try:
                lastupdated_dt = pd.to_datetime(lastupdated, errors="coerce", utc=True)
                status_ts_dt = pd.to_datetime(status_ts, errors="coerce", utc=True)
                log.info(f"  Parsed timestamps: last_updated={lastupdated_dt}, status_ts={status_ts_dt}")
            except Exception as e:
                log.warning(f"  Timestamp parsing error: {e}")
                lastupdated_dt = None
                status_ts_dt = None
            
            # Normalize status
            status_norm = _normalize_status(status_desc)
            log.info(f"  Normalized status: {status_desc} -> {status_norm}")
            
            # Create row
            row = [
                kerb,
                zone,
                status_desc,
                status_norm,
                status_ts_dt.to_pydatetime() if pd.notna(status_ts_dt) else None,
                lastupdated_dt.to_pydatetime() if pd.notna(lastupdated_dt) else None,
                lat,
                lon
            ]
            
            log.info(f"  Final row: {row}")
            
            # Validate row
            if kerb and status_desc:  # Minimum required fields
                parsed_rows.append(row)
                log.info(f"Row added to parsed_rows")
            else:
                log.warning(f"Row rejected - missing required fields (kerb: {kerb}, status: {status_desc})")
                
        except Exception as e:
            error_msg = f"Error parsing record {i+1}: {e}"
            log.error(error_msg)
            parsing_errors.append(error_msg)
    
    log.info(f"\nParsing summary:")
    log.info(f"  Total records processed: {len(results)}")
    log.info(f"  Successfully parsed: {len(parsed_rows)}")
    log.info(f"  Parsing errors: {len(parsing_errors)}")
    
    if parsing_errors:
        log.warning("Parsing errors:")
        for error in parsing_errors[:5]:  # Show first 5 errors
            log.warning(f"  - {error}")
    
    return parsed_rows

def _norm_get(d: Dict[str, Any], key: str):
    """Case-insensitive key lookup with debugging."""
    if not isinstance(d, dict):
        return None
        
    # Try exact match first
    if key in d:
        return d[key]
    
    # Try case-insensitive match
    for k, v in d.items():
        if k.lower() == key.lower():
            return v
    
    return None

def _parse_loc(v) -> Tuple[float | None, float | None]:
    """Parse location with enhanced debugging."""
    log.debug(f"Parsing location: {v} ({type(v).__name__})")
    
    if v is None:
        return None, None
        
    if isinstance(v, dict):
        lat = v.get("lat") or v.get("latitude")
        lon = v.get("lon") or v.get("longitude") or v.get("lng")
        log.debug(f"Dict location - lat: {lat}, lon: {lon}")
        try:
            return float(lat), float(lon)
        except Exception as e:
            log.debug(f"Error parsing dict location: {e}")
            return None, None
            
    if isinstance(v, str):
        s = v.strip()
        log.debug(f"String location: '{s}'")
        try:
            if "POINT" in s.upper():
                inside = s[s.index("(")+1:s.index(")")]
                parts = inside.replace(",", " ").split()
                lo, la = float(parts[0]), float(parts[1])  # POINT(lon lat)
                log.debug(f"POINT format: lon={lo}, lat={la}")
                return la, lo
            if "," in s:
                la, lo = s.split(",", 1)
                lat_val, lon_val = float(la.strip()), float(lo.strip())
                log.debug(f"Comma-separated: lat={lat_val}, lon={lon_val}")
                return lat_val, lon_val
        except Exception as e:
            log.debug(f"Error parsing string location: {e}")
            return None, None
    
    log.debug(f"Unknown location format")
    return None, None

def _normalize_status(s: Any) -> str:
    """Normalize status with debugging."""
    log.debug(f"Normalizing status: '{s}' ({type(s).__name__})")
    
    if not isinstance(s, str):
        return "UNKNOWN"
    
    t = s.strip().lower()
    
    if t == "present":
        return "OCCUPIED"
    if t == "unoccupied":
        return "UNOCCUPIED"
    
    log.debug(f"Unknown status '{s}' -> UNKNOWN")
    return "UNKNOWN"

def test_database_insertion(rows):
    """Test database insertion with detailed logging."""
    log.info(f"Testing database insertion with {len(rows)} rows...")
    
    if not rows:
        log.warning("No rows to insert")
        return 0, 0
        
    # Show sample rows
    log.info("Sample rows to insert:")
    for i, row in enumerate(rows[:3]):
        log.info(f"  Row {i+1}: {row}")
    
    try:
        conn = _connect(DB_NAME)
        log.info("Database connection successful")
        
        inserted_hist = 0
        upserted_cur = 0
        
        with conn:
            # Test status_history insertion
            log.info("Inserting into status_history...")
            with conn.cursor() as cur:
                execute_batch(cur, """
                    INSERT INTO status_history
                      (kerbside_id, zone_number, status_desc, status_norm, status_timestamp, lastupdated, latitude, longitude)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (kerbside_id, status_timestamp) DO NOTHING
                """, rows, page_size=100)
                inserted_hist = cur.rowcount
                log.info(f"Inserted {inserted_hist} rows into status_history")
            
            # Test current_status insertion
            log.info("Upserting into current_status...")
            with conn.cursor() as cur:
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
                """, rows, page_size=100)
                upserted_cur = cur.rowcount
                log.info(f"Upserted {upserted_cur} rows into current_status")
        
        # Verify insertion
        log.info("Verifying data insertion...")
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM status_history")
            hist_count = cur.fetchone()[0]
            
            cur.execute("SELECT COUNT(*) FROM current_status")
            curr_count = cur.fetchone()[0]
            
            cur.execute("SELECT COUNT(*) FROM current_status WHERE status_norm = 'UNOCCUPIED'")
            available_count = cur.fetchone()[0]
            
            log.info(f"Database counts after insertion:")
            log.info(f"  status_history: {hist_count:,} rows")
            log.info(f"  current_status: {curr_count:,} rows")
            log.info(f"  available spots: {available_count:,} rows")
        
        return inserted_hist, upserted_cur
        
    except Exception as e:
        log.error(f"Database insertion failed: {e}")
        log.exception("Full error traceback:")
        raise
    finally:
        if 'conn' in locals():
            conn.close()

def debug_full_process():
    """Run the complete debug process."""
    log.info("Starting full ingestion debug process...")
    
    try:
        # Step 1: Test API
        api_response = test_api_response()
        if not api_response:
            log.error("API test failed - stopping")
            return
        
        # Step 2: Debug parsing
        parsed_rows = debug_data_parsing(api_response)
        if not parsed_rows:
            log.error("No rows parsed - stopping")
            return
        
        # Step 3: Test database insertion
        inserted_hist, upserted_cur = test_database_insertion(parsed_rows)
        
        log.info("Debug process completed successfully!")
        log.info(f"   History inserted: {inserted_hist}")
        log.info(f"   Current upserted: {upserted_cur}")
        
        return True
        
    except Exception as e:
        log.error(f"Debug process failed: {e}")
        log.exception("Full error traceback:")
        return False

if __name__ == "__main__":
    print("Parking Ingestion Debug Tool")
    print("=" * 50)
    
    # Run the debug process
    success = debug_full_process()
    
    if success:
        print("\nDebug completed successfully!")
        print("Your ingestion script should now work.")
        print("\nTo run normally: python parking_ingest.py")
    else:
        print("\nDebug found issues!")
        print("Check the logs above for details.")