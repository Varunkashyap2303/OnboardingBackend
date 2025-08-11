import os
import time
import threading
from datetime import datetime, timezone

import pandas as pd
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ---- Config ----
DB_KIND = os.getenv("DB_KIND", "postgres")  # "postgres" | "sqlserver"
TABLE_NAME = os.getenv("PARKING_TABLE", "public.current_status")  # schema.table

# Postgres
PGHOST = os.getenv("PGHOST", "melparkingpg2025.postgres.database.azure.com")
PGPORT = int(os.getenv("PGPORT", "5432"))
PGDB   = os.getenv("PGDATABASE", "postgres")
PGUSER = os.getenv("PGUSER", "parkingadmin")   # include @server on Azure
PGPASS = os.getenv("PGPASSWORD", "ParkingDB2025")
PGSSLMODE = os.getenv("PGSSLMODE", "require")

POLL_SECONDS = int(os.getenv("PARKING_POLL_SECONDS", "120"))
STALE_AFTER_SEC = int(os.getenv("PARKING_STALE_AFTER_SEC", "600"))
DEFAULT_TOP_N = 5

_latest_df = pd.DataFrame()
_last_fetch_utc = None
_lock = threading.RLock()

# ---- Helpers ----
def _haversine_m(lat1, lon1, lat2, lon2):
    from math import radians, sin, cos, asin, sqrt
    R = 6371000.0
    p1, p2 = radians(lat1), radians(lat2)
    dphi = radians(lat2 - lat1)
    dlmb = radians(lon2 - lon1)
    a = sin(dphi/2)**2 + cos(p1)*cos(p2)*sin(dlmb/2)**2
    return 2*R*asin(sqrt(a))

def _normalize_status(s: str) -> str:
    if not isinstance(s, str):
        return "UNKNOWN"
    s = s.strip().lower()
    if s == "present":
        return "OCCUPIED"
    if s == "unoccupied":
        return "UNOCCUPIED"
    return "UNKNOWN"

# ---- DB reads ----
def _postgres_read_latest() -> pd.DataFrame:
    import psycopg2
    conn = psycopg2.connect(
        host=PGHOST, port=PGPORT, dbname=PGDB, user=PGUSER, password=PGPASS, sslmode=PGSSLMODE
    )
    # Columns in public.current_status:
    # kerbside_id, zone_number, status_desc, status_norm, status_timestamp, lastupdated, latitude, longitude, updated_at
    sql = f"""
        SELECT kerbside_id, zone_number, status_desc, status_norm,
               status_timestamp, latitude, longitude
        FROM {TABLE_NAME}
    """
    df = pd.read_sql(sql, conn)
    conn.close()
    return df

def _sqlserver_read_latest() -> pd.DataFrame:
    # (Only if you flip DB_KIND=sqlserver and define MSSQL_* env vars)
    import pyodbc
    conn = pyodbc.connect(
        f"Driver={os.getenv('MSSQL_DRIVER','{{ODBC Driver 18 for SQL Server}}')};"
        f"Server=tcp:{os.getenv('MSSQL_SERVER')},1433;"
        f"Database={os.getenv('MSSQL_DATABASE')};"
        f"Uid={os.getenv('MSSQL_USER')};Pwd={os.getenv('MSSQL_PASSWORD')};"
        "Encrypt=yes;TrustServerCertificate=no;"
    )
    sql = f"""
        SELECT kerbside_id, zone_number, status_desc, status_norm,
               status_timestamp, latitude, longitude
        FROM {TABLE_NAME}
    """
    df = pd.read_sql(sql, conn)
    conn.close()
    return df

def fetch_snapshot_db() -> pd.DataFrame:
    df = _sqlserver_read_latest() if DB_KIND.lower() == "sqlserver" else _postgres_read_latest()
    df = df.dropna(subset=["latitude", "longitude"]).copy()

    # Standardize column names expected by the recommender
    df.rename(columns={
        "kerbside_id": "KerbsideID",
        "zone_number": "Zone_Number",
        "status_desc": "Status_Description",
        "status_timestamp": "Status_Timestamp",
        "latitude": "Latitude",
        "longitude": "Longitude",
    }, inplace=True)

    # Status_Norm: use provided status_norm if present, else derive from status_desc
    if "status_norm" in df.columns:
        df["Status_Norm"] = df["status_norm"].astype(str).str.strip().str.upper()
    else:
        df["Status_Norm"] = df["Status_Description"].apply(_normalize_status)

    # Timestamps & recency
    df["Status_Timestamp"] = pd.to_datetime(df["Status_Timestamp"], errors="coerce", utc=True)
    now_utc = datetime.now(timezone.utc)
    df["seconds_old"] = (now_utc - df["Status_Timestamp"]).dt.total_seconds()
    df["recency_weight"] = df["seconds_old"].apply(
        lambda s: 0.0 if pd.isna(s) else max(0.0, 1.0 - (s / STALE_AFTER_SEC))
    )
    return df

def _poller():
    global _latest_df, _last_fetch_utc
    while True:
        try:
            df = fetch_snapshot_db()
            with _lock:
                _latest_df = df
                _last_fetch_utc = datetime.now(timezone.utc)
        except Exception as e:
            print("[poller] fetch failed:", e)
        time.sleep(POLL_SECONDS)

def start_poller():
    t = threading.Thread(target=_poller, daemon=True)
    t.start()

# ---- Recommender ----
def recommend(lat: float, lon: float, top_n: int = DEFAULT_TOP_N, radius_m: int = 600,
              only_free: bool = True, prefer_recent: bool = True):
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

    dist_decay = 1.0 / (1.0 + df["distance_m"] / 100.0)
    recency = df["recency_weight"] if prefer_recent else 1.0
    df["score"] = dist_decay * recency

    cols = ["KerbsideID", "Zone_Number", "Status_Description", "Status_Norm",
            "Latitude", "Longitude", "distance_m", "seconds_old", "score"]
    return df.sort_values(["score", "recency_weight"], ascending=False)[cols].head(top_n).to_dict(orient="records")

# ---- API ----
class RecommendResponse(BaseModel):
    KerbsideID: str | None
    Zone_Number: str | None
    Status_Description: str | None
    Status_Norm: str
    Latitude: float
    Longitude: float
    distance_m: float
    seconds_old: float | None
    score: float

app = FastAPI(title="Parking Recommender API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ALLOW_ORIGINS", "*").split(","),  # set your frontend origin in prod
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

@app.on_event("startup")
def on_startup():
    try:
        df = fetch_snapshot_db()
        global _latest_df, _last_fetch_utc
        with _lock:
            _latest_df = df
            _last_fetch_utc = datetime.now(timezone.utc)
    except Exception as e:
        print("[startup] initial fetch failed:", e)
    start_poller()

@app.get("/healthz")
def healthz():
    with _lock:
        count = 0 if _latest_df is None or _latest_df.empty else len(_latest_df)
        last = _last_fetch_utc.isoformat() if _last_fetch_utc else None
    return {"ok": True, "rows_cached": count, "last_fetch_utc": last}

@app.get("/recommend", response_model=list[RecommendResponse])
def recommend_endpoint(
    lat: float = Query(..., description="User latitude"),
    lon: float = Query(..., description="User longitude"),
    top_n: int = Query(DEFAULT_TOP_N, ge=1, le=50),
    radius_m: int = Query(600, ge=50, le=5000),
    only_free: bool = Query(True),
    prefer_recent: bool = Query(True),
):
    try:
        return recommend(lat, lon, top_n=top_n, radius_m=radius_m, only_free=only_free, prefer_recent=prefer_recent)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
