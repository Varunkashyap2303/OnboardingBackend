import psycopg2
from psycopg2.extras import RealDictCursor

# Use the same config as your API
DB_CONFIG = {
    "host": "melparkingpg2025.postgres.database.azure.com",
    "dbname": "parkingdb", 
    "user": "parkingadmin",  # Update this to match your working connection
    "password": "ParkingDB2025",
    "sslmode": "require",
    "port": 5432
}

def inspect_database():
    """Inspect the database structure and data."""
    print("Inspecting database structure...")
    
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        print("Database connection successful")
        
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Check if database exists and we're connected to the right one
            cur.execute("SELECT current_database(), current_user;")
            db_info = cur.fetchone()
            print(f"Connected to database: {db_info['current_database']}")
            print(f"Connected as user: {db_info['current_user']}")
            print()
            
            # List all tables in the database
            cur.execute("""
                SELECT table_name, table_type 
                FROM information_schema.tables 
                WHERE table_schema = 'public'
                ORDER BY table_name;
            """)
            
            tables = cur.fetchall()
            print(f"Found {len(tables)} tables in 'public' schema:")
            
            if not tables:
                print("No tables found! The database might be empty.")
                print("   You need to run your ingestion script first to create tables.")
                return False
            
            for table in tables:
                print(f"  - {table['table_name']} ({table['table_type']})")
            
            print()
            
            # Check if our required tables exist
            required_tables = ['current_status', 'status_history']
            existing_tables = [t['table_name'] for t in tables]
            
            for table_name in required_tables:
                if table_name in existing_tables:
                    print(f"Table '{table_name}' exists")
                    
                    # Get table structure
                    cur.execute("""
                        SELECT column_name, data_type, is_nullable
                        FROM information_schema.columns 
                        WHERE table_name = %s AND table_schema = 'public'
                        ORDER BY ordinal_position;
                    """, (table_name,))
                    
                    columns = cur.fetchall()
                    print(f"   Columns ({len(columns)}):")
                    for col in columns:
                        nullable = "NULL" if col['is_nullable'] == 'YES' else "NOT NULL"
                        print(f"     - {col['column_name']}: {col['data_type']} ({nullable})")
                    
                    # Get row count
                    cur.execute(f"SELECT COUNT(*) as count FROM {table_name};")
                    count = cur.fetchone()['count']
                    print(f"   Rows: {count:,}")
                    
                    # Show sample data if exists
                    if count > 0:
                        cur.execute(f"SELECT * FROM {table_name} LIMIT 3;")
                        samples = cur.fetchall()
                        print("   Sample data:")
                        for i, row in enumerate(samples, 1):
                            print(f"     Row {i}: {dict(row)}")
                    
                    print()
                    
                else:
                    print(f"Table '{table_name}' is MISSING!")
                    print(f"   The API expects this table to exist.")
            
            return True
            
    except psycopg2.Error as e:
        print(f"Database error: {e}")
        return False
    except Exception as e:
        print(f"Unexpected error: {e}")
        return False
    finally:
        if 'conn' in locals():
            conn.close()

def test_table_creation():
    """Test creating the tables manually if they don't exist."""
    print("\n Testing table creation...")
    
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
    
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        with conn:
            with conn.cursor() as cur:
                cur.execute(schema_sql)
                print("Tables and indexes created successfully!")
        
        return True
        
    except Exception as e:
        print(f"Error creating tables: {e}")
        return False
    finally:
        if 'conn' in locals():
            conn.close()

def check_data_freshness():
    """Check how fresh the data is."""
    print("\nChecking data freshness...")
    
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Check current_status table
            cur.execute("""
                SELECT 
                    MIN(updated_at) as oldest_update,
                    MAX(updated_at) as newest_update,
                    COUNT(*) as total_records,
                    COUNT(CASE WHEN status_norm = 'UNOCCUPIED' THEN 1 END) as available_spots,
                    COUNT(CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL THEN 1 END) as with_location
                FROM current_status;
            """)
            
            result = cur.fetchone()
            if result and result['total_records'] > 0:
                print(f"Current Status Summary:")
                print(f"   Total records: {result['total_records']:,}")
                print(f"   Available spots: {result['available_spots']:,}")
                print(f"   With location data: {result['with_location']:,}")
                print(f"   Oldest update: {result['oldest_update']}")
                print(f"   Newest update: {result['newest_update']}")
            else:
                print("No data in current_status table")
        
        return True
        
    except Exception as e:
        print(f"Error checking data: {e}")
        return False
    finally:
        if 'conn' in locals():
            conn.close()

if __name__ == "__main__":
    print("Database Inspector for Parking API")
    print("=" * 50)
    
    # Step 1: Inspect current state
    success = inspect_database()
    
    if not success:
        print("\nAttempting to fix database issues...")
        
        # Step 2: Try to create tables
        if test_table_creation():
            print("\nRe-inspecting after table creation...")
            success = inspect_database()
    
    if success:
        # Step 3: Check data quality
        check_data_freshness()
        
        print("\nDatabase inspection complete!")
        print("\nNext steps:")
        print("1. If tables exist but are empty, run your ingestion script")
        print("2. If tables don't exist, run the ingestion script which creates them")
        print("3. Make sure your API uses the same DB_CONFIG as this script")
        
    else:
        print("\nDatabase issues found!")
        print("\nTroubleshooting steps:")
        print("1. Verify database connection details are correct")
        print("2. Ensure the 'parkingdb' database exists")
        print("3. Run your ingestion script to create tables and populate data")
        print("4. Check Azure firewall settings")
    
    print(f"\nDatabase: {DB_CONFIG['host']}/{DB_CONFIG['dbname']}")
    print(f"User: {DB_CONFIG['user']}")