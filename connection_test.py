
import psycopg2

# Test different username formats
test_configs = [
    {
        "host": "melparkingpg2025.postgres.database.azure.com",
        "user": "parkingadmin",  # Just username
        "password": "ParkingDB2025",
        "sslmode": "require"
    },
    {
        "host": "melparkingpg2025.postgres.database.azure.com", 
        "user": "parkingadmin@melparkingpg2025",  # Original format
        "password": "ParkingDB2025",
        "sslmode": "require"
    },
    {
        "host": "melparkingpg2025.postgres.database.azure.com",
        "user": "parkingadmin@melparkingpg2025.postgres.database.azure.com",  # Full format
        "password": "ParkingDB2025", 
        "sslmode": "require"
    }
]

for i, config in enumerate(test_configs, 1):
    print(f"\nTesting configuration {i}: user='{config['user']}'")
    try:
        conn = psycopg2.connect(
            host=config["host"],
            dbname="postgres",  # Default database
            user=config["user"],
            password=config["password"],
            sslmode=config["sslmode"],
            port=5432,
            connect_timeout=10
        )
        print("Connection successful!")
        
        # Test a simple query
        with conn.cursor() as cur:
            cur.execute("SELECT version();")
            version = cur.fetchone()
            print(f"PostgreSQL version: {version[0]}")
        
        conn.close()
        print("This configuration works - update your script to use this username format.")
        break
        
    except psycopg2.OperationalError as e:
        print(f"Connection failed: {e}")
    except Exception as e:
        print(f"Unexpected error: {e}")
else:
    print("\nAll configurations failed. Check:")
    print("1. Server name is correct")
    print("2. Username and password are correct") 
    print("3. Your IP is whitelisted in Azure firewall")
    print("4. PostgreSQL server is running")