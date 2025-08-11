#!/usr/bin/env python3
import os
import sys
import argparse

def parse_table(fullname: str, db_kind: str):
    if "." in fullname:
        schema, table = fullname.split(".", 1)
    else:
        schema = "dbo" if db_kind == "sqlserver" else "public"
        table = fullname
    return schema, table

def describe_postgres(schema: str, table: str):
    import psycopg2
    import psycopg2.extras as extras

    conn = psycopg2.connect(
        host=os.getenv("PGHOST"),
        port=int(os.getenv("PGPORT", "5432")),
        dbname=os.getenv("PGDATABASE"),
        user=os.getenv("PGUSER"),
        password=os.getenv("PGPASSWORD"),
        sslmode=os.getenv("PGSSLMODE", "require"),
    )
    with conn, conn.cursor(cursor_factory=extras.DictCursor) as cur:
        cur.execute("""
            SELECT column_name,
                   data_type,
                   is_nullable,
                   COALESCE(character_maximum_length::text, '') AS char_max_len,
                   COALESCE(numeric_precision::text, '')         AS num_precision,
                   COALESCE(numeric_scale::text, '')             AS num_scale,
                   ordinal_position
            FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s
            ORDER BY ordinal_position;
        """, (schema, table))
        rows = cur.fetchall()

        if not rows:
            # Suggest close matches
            cur.execute("""
                SELECT table_schema, table_name, table_type
                FROM information_schema.tables
                WHERE table_name ILIKE %s
                ORDER BY 1,2
                LIMIT 20;
            """, (f"%{table}%",))
            sugg = cur.fetchall()
            raise SystemExit(f"No columns found for {schema}.{table}. "
                             f"Suggestions: {[f'{r[0]}.{r[1]}' for r in sugg]}")

        print(f"Columns for {schema}.{table} (PostgreSQL):")
        print("-" * 80)
        print(f"{'#':>2}  {'column_name':30} {'data_type':18} {'nullable':8} {'len/prec':10} {'scale':5}")
        print("-" * 80)
        for r in rows:
            pos = r["ordinal_position"]
            name = r["column_name"]
            dtype = r["data_type"]
            nullable = r["is_nullable"]
            length_or_prec = r["char_max_len"] or r["num_precision"] or ""
            scale = r["num_scale"] or ""
            print(f"{pos:>2}  {name:30} {dtype:18} {nullable:8} {length_or_prec:10} {scale:5}")

def describe_sqlserver(schema: str, table: str):
    import pyodbc
    conn = pyodbc.connect(
        f"Driver={os.getenv('MSSQL_DRIVER','{{ODBC Driver 18 for SQL Server}}')};"
        f"Server=tcp:{os.getenv('MSSQL_SERVER')},1433;"
        f"Database={os.getenv('MSSQL_DATABASE')};"
        f"Uid={os.getenv('MSSQL_USER')};Pwd={os.getenv('MSSQL_PASSWORD')};"
        "Encrypt=yes;TrustServerCertificate=no;"
    )
    cur = conn.cursor()
    cur.execute("""
        SELECT c.ORDINAL_POSITION,
               c.COLUMN_NAME,
               c.DATA_TYPE,
               c.IS_NULLABLE,
               COALESCE(CAST(c.CHARACTER_MAXIMUM_LENGTH AS VARCHAR(10)),'') AS char_max_len,
               COALESCE(CAST(c.NUMERIC_PRECISION AS VARCHAR(10)),'')        AS num_precision,
               COALESCE(CAST(c.NUMERIC_SCALE AS VARCHAR(10)),'')            AS num_scale
        FROM INFORMATION_SCHEMA.COLUMNS c
        WHERE c.TABLE_SCHEMA = ? AND c.TABLE_NAME = ?
        ORDER BY c.ORDINAL_POSITION;
    """, (schema, table))
    rows = cur.fetchall()

    if not rows:
        cur.execute("""
            SELECT s.name, t.name
            FROM sys.tables t JOIN sys.schemas s ON s.schema_id=t.schema_id
            WHERE t.name LIKE ? ORDER BY 1,2;
        """, (f"%{table}%",))
        sugg = [f"{r[0]}.{r[1]}" for r in cur.fetchall()]
        raise SystemExit(f"No columns found for {schema}.{table}. Suggestions: {sugg}")

    print(f"Columns for {schema}.{table} (SQL Server):")
    print("-" * 80)
    print(f"{'#':>2}  {'column_name':30} {'data_type':18} {'nullable':8} {'len/prec':10} {'scale':5}")
    print("-" * 80)
    for pos, name, dtype, nullable, charlen, prec, scale in rows:
        length_or_prec = charlen or prec or ""
        scale = scale or ""
        print(f"{pos:>2}  {name:30} {dtype:18} {nullable:8} {length_or_prec:10} {scale:5}")

def main():
    parser = argparse.ArgumentParser(description="Describe columns for a table (PostgreSQL or SQL Server).")
    parser.add_argument("table", help="Table name, optionally schema.table (default schema: public for Postgres, dbo for SQL Server)")
    args = parser.parse_args()

    db_kind = os.getenv("DB_KIND", "postgres").lower()
    schema, table = parse_table(args.table, db_kind)

    if db_kind == "sqlserver":
        describe_sqlserver(schema, table)
    else:
        describe_postgres(schema, table)

if __name__ == "__main__":
    main()
