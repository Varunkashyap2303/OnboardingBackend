import os
import time
import math
import threading
import requests
import pandas as pd
from datetime import datetime, timezone

# === Config ===
BASE_URL = os.getenv(
    "PARKING_API_URL",
    # Example you gave (OpenDataSoft-style):
    "https://data.melbourne.vic.gov.au/api/explore/v2.1/catalog/datasets/on-street-parking-bay-sensors/records"
)
POLL_SECONDS = int(os.getenv("PARKING_POLL_SECONDS", "120"))  # feed ~2 min
REQUEST_LIMIT = int(os.getenv("PARKING_REQUEST_LIMIT", "100"))  # page size
STALE_AFTER_SEC = int(os.getenv("PARKING_STALE_AFTER_SEC", "600"))  # treat >10m old as stale

# Columns expected from the dataset (case-insensitive match)
# Lastupdated, Status_Timestamp, Zone_Number, Status_Description, KerbsideID, Location
STATUS_FREE = {"UNOCCUPIED", "UNOCUPPIED", "UN-OCCUPIED", "UN OCCUPIED", "UN-OCCUPIED", "UNOCCUPIED "}
STATUS_PRESENT = {"PRESENT", "OCCUPIED"}  # your feed uses "present" = occupied

# Globals updated by poller
_latest_df = pd.DataFrame()
_last_fetch_utc = None
_lock = threading.RLock()

def _haversine_m(lat1, lon1, lat2, lon2):
    R = 6371000.0
    from math import radians, sin, cos, asin, sqrt
    p1, p2 = radians(lat1), radians(lat2)
    dphi = radians(lat2 - lat1)
    dlmb = radians(lon2 - lon1)
    a = sin(dphi/2)**2 + cos(p1)*cos(p2)*sin(dlmb/2)**2
    return 2*R*asin(sqrt(a))

def _norm_key(d, key):
    # case-insensitive dict get
    for k in d.keys():
        if k.lower() == key.lower():
            return d[k]
    return None

def _parse_location(val):
    """
    Handle either:
    - string: "-37.81, 144.96" or "POINT(144.96 -37.81)"
    - dict with lat/lon: {"lat": -37.81, "lon": 144.96} OR {"latitude": ..., "longitude": ...}
    """
    if val is None:
        return None, None
    if isinstance(val, dict):
        lat = val.get("lat") or val.get("latitude")
        lon = val.get("lon") or val.get("longitude") or val.get("lng")
        try:
            return float(lat), float(lon)
        except Exception:
            return None, None
    if isinstance(val, str):
        s = val.strip()
        try:
            if "POINT" in s.upper():
                inside = s[s.index("(")+1:s.index(")")]
                parts = inside.replace(",", " ").split()
                # POINT(lon lat)
                lon_f, lat_f = float(parts[0]), float(parts[1])
                return lat_f, lon_f
            if "," in s:
                lat_s, lon_s = s.split(",", 1)
                return float(lat_s.strip()), float(lon_s.strip())
        except Exception:
            return None, None
    return None, None

def _normalize_status(s):
    if not isinstance(s, str):
        return "UNKNOWN"
    s_clean = s.strip().lower()
    if s_clean == "present":
        return "OCCUPIED"
    elif s_clean == "unoccupied":
        return "UNOCCUPIED"
    return "UNKNOWN"

def _fetch_page(limit=1000, offset=0, extra_params=None):
    params = {"limit": limit, "offset": offset}
    if extra_params:
        params.update(extra_params)
    r = requests.get(BASE_URL, params=params, timeout=30)
    r.raise_for_status()
    j = r.json()
    # OpenDataSoft v2.1 returns {"total_count":..., "results":[...]}
    if isinstance(j, dict) and "results" in j:
        return j.get("results", []), j.get("total_count", None)
    # Some proxies may return list directly
    if isinstance(j, list):
        return j, None
    return [], None

def fetch_all_records(limit=REQUEST_LIMIT):
    """
    Pull all current sensor rows with pagination.
    """
    results = []
    offset = 0
    total = None
    while True:
        page, total_count = _fetch_page(limit=limit, offset=offset)
        if not page:
            break
        results.extend(page)
        offset += len(page)
        if total_count is not None and offset >= total_count:
            break
        if len(page) < limit:
            break
    return results

def _records_to_df(records):
    # Map fields case-insensitively
    rows = []
    now_utc = datetime.now(timezone.utc)
    for rec in records:
        # ODSoft wraps row payload under "record" sometimes; try both
        data = rec.get("record") if isinstance(rec, dict) and "record" in rec else rec

        lastupdated = _norm_key(data, "Lastupdated")
        status_ts = _norm_key(data, "Status_Timestamp")
        zone = _norm_key(data, "Zone_Number")
        status_desc = _norm_key(data, "Status_Description")
        kerb = _norm_key(data, "KerbsideID")
        loc = _norm_key(data, "Location")

        lat, lon = _parse_location(loc)
        status_norm = _normalize_status(status_desc)

        try:
            lastupdated = pd.to_datetime(lastupdated, errors="coerce", utc=True)
        except Exception:
            lastupdated = pd.NaT
        try:
            status_ts = pd.to_datetime(status_ts, errors="coerce", utc=True)
        except Exception:
            status_ts = pd.NaT

        rows.append({
            "KerbsideID": kerb,
            "Zone_Number": zone,
            "Status_Description": status_desc,
            "Status_Norm": status_norm,
            "Lastupdated": lastupdated,
            "Status_Timestamp": status_ts,
            "Latitude": lat,
            "Longitude": lon,
        })

    df = pd.DataFrame(rows)
    # Clean
    df = df.dropna(subset=["Latitude", "Longitude"]).copy()
    # Deduplicate by KerbsideID, keep latest status timestamp
    if "KerbsideID" in df.columns:
        df = df.sort_values("Status_Timestamp", ascending=False)\
               .drop_duplicates(subset=["KerbsideID"], keep="first")

    # Recency weight
    now_utc = datetime.now(timezone.utc)
    df["seconds_old"] = (now_utc - df["Status_Timestamp"]).dt.total_seconds()
    df["recency_weight"] = df["seconds_old"].apply(
        lambda s: 0.0 if pd.isna(s) else max(0.0, 1.0 - (s / STALE_AFTER_SEC))
    )
    return df

def fetch_snapshot():
    recs = fetch_all_records(limit=REQUEST_LIMIT)
    return _records_to_df(recs)

def _background_poller():
    global _latest_df, _last_fetch_utc
    while True:
        try:
            df = fetch_snapshot()
            with _lock:
                _latest_df = df
                _last_fetch_utc = datetime.now(timezone.utc)
        except Exception as e:
            print(f"[poller] fetch failed: {e}")
        time.sleep(POLL_SECONDS)

def start_poller():
    t = threading.Thread(target=_background_poller, daemon=True)
    t.start()

def recommend(lat, lon, top_n=5, radius_m=600, only_free=True, prefer_recent=True):
    """
    Return a list of nearest kerbside sensors that are currently unoccupied.
    """
    with _lock:
        df = _latest_df.copy()

    if df.empty:
        return []

    if only_free:
        df = df[df["Status_Norm"] == "UNOCCUPIED"].copy()
    if df.empty:
        return []

    df["distance_m"] = df.apply(lambda r: _haversine_m(lat, lon, r["Latitude"], r["Longitude"]), axis=1)
    df = df[df["distance_m"] <= radius_m].copy()
    if df.empty:
        return []

    # Scoring: distance + recency
    dist_decay = 1.0 / (1.0 + df["distance_m"]/100.0)  # ~100m half-life style
    recency = df["recency_weight"] if prefer_recent else 1.0
    df["score"] = dist_decay * recency

    cols = ["KerbsideID", "Zone_Number", "Status_Description", "Status_Norm",
            "Latitude", "Longitude", "distance_m", "seconds_old", "score"]
    return df.sort_values(["score", "recency_weight"], ascending=False)[cols]\
             .head(top_n).to_dict(orient="records")

if __name__ == "__main__":
    print("Fetching first snapshot...")
    df = fetch_snapshot()
    _latest_df = df  # update the global manually

    # Example: Federation Square area
    recs = recommend(lat=-37.8179, lon=144.9691, top_n=10, radius_m=1000)

    if not recs:
        print("No unoccupied bays found in the given radius.")
    else:
        for i, r in enumerate(recs, 1):
            age = "unknown" if pd.isna(r["seconds_old"]) else f'{int(r["seconds_old"])}s'
            print(f"{i}. Kerbside {r['KerbsideID']} | {r['Status_Norm']} | "
                  f"{r['distance_m']:.0f}m | age={age} | score={r['score']:.3f} "
                  f"({r['Latitude']:.6f}, {r['Longitude']:.6f})")
