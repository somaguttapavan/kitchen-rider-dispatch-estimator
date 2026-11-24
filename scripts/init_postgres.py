"""Create a PostgreSQL database, initialize the project schema, and load data."""
from __future__ import annotations

import getpass
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    try:
        from sqlalchemy import URL, create_engine, text
    except ImportError as exc:
        raise SystemExit("Install dependencies first: python -m pip install -r requirements.txt") from exc

    host = input("PostgreSQL server host (not username) [127.0.0.1]: ").strip() or "127.0.0.1"
    port = int(input("PostgreSQL port [5432]: ").strip() or "5432")
    username = input("PostgreSQL username [postgres]: ").strip() or "postgres"
    password = getpass.getpass("PostgreSQL password: ")
    database_name = input("New database name [kitchen_dispatch]: ").strip() or "kitchen_dispatch"
    if not re.fullmatch(r"[A-Za-z0-9_]+", database_name):
        raise SystemExit("Use only letters, numbers, and underscores in the database name.")

    admin_url = URL.create(
        "postgresql+psycopg", username=username, password=password,
        host=host, port=port, database="postgres",
    )
    admin = create_engine(admin_url, pool_pre_ping=True)
    try:
        with admin.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": database_name},
            ).first() is not None
            if exists:
                answer = input(f"Database '{database_name}' already exists. Rebuild its project tables? [y/N]: ").strip().lower()
                if answer != "y":
                    raise SystemExit("No changes made. Choose a different database name or confirm the rebuild.")
            else:
                connection.execution_options(isolation_level="AUTOCOMMIT").exec_driver_sql(
                    f'CREATE DATABASE "{database_name}"'
                )
    except SystemExit:
        raise
    except Exception as exc:
        raise SystemExit(
            f"Could not connect to PostgreSQL at {host}:{port}, or create the database. "
            "Check the host, port, username, password, and CREATEDB permission in pgAdmin. "
            f"Details: {exc}"
        ) from exc
    finally:
        admin.dispose()

    database_url = URL.create(
        "postgresql+psycopg", username=username, password=password,
        host=host, port=port, database=database_name,
    )
    url_text = database_url.render_as_string(hide_password=False)
    (ROOT / ".env").write_text(
        "# Local PostgreSQL settings; this file is gitignored.\n"
        f'POSTGRES_URL="{url_text}"\n',
        encoding="utf-8",
    )
    os.environ["POSTGRES_URL"] = url_text

    import pandas as pd
    from src import database
    from src.config import DB_PATH, ORDERS_CSV, PREDICTIONS_CSV

    pos_events = pos_orders = pd.DataFrame()
    if DB_PATH.exists():
        import sqlite3
        try:
            with sqlite3.connect(DB_PATH) as old_database:
                pos_events = pd.read_sql_query("SELECT * FROM pos_events", old_database)
                pos_orders = pd.read_sql_query("SELECT * FROM pos_orders", old_database)
        except Exception:
            pos_events = pos_orders = pd.DataFrame()

    if ORDERS_CSV.exists() and PREDICTIONS_CSV.exists():
        count = database.build_database(pd.read_csv(ORDERS_CSV), pd.read_csv(PREDICTIONS_CSV))
        print(f"Created '{database_name}' and loaded {count:,} project orders.")
    else:
        database.initialize_postgres()
        print(f"Created '{database_name}' with the project schema.")
        print("Run python scripts/build_all.py to generate and load the dataset.")
    if not pos_events.empty or not pos_orders.empty:
        database.restore_pos_tables(pos_events, pos_orders)
        print(f"Copied {len(pos_events):,} POS events and {len(pos_orders):,} POS orders from SQLite.")
    print("Connection saved to the local, gitignored .env file.")


if __name__ == "__main__":
    main()
