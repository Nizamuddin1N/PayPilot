"""Copy an offline SQLite database to empty PostgreSQL tables, verifying every row."""
import argparse
import sqlite3
import tempfile
from pathlib import Path

from sqlalchemy import create_engine, inspect, select, text

from app.database import Base, engine
from app import models  # register all mapped tables


def migrate(source, target):
    if target.dialect.name != "postgresql":
        raise ValueError("Destination must be PostgreSQL")
    with tempfile.TemporaryDirectory() as folder:
        snapshot = Path(folder) / "snapshot.db"
        src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        dest = sqlite3.connect(snapshot)
        try:
            src.backup(dest)
        finally:
            src.close()
            dest.close()
        copy = create_engine("sqlite:///" + snapshot.as_posix())
        try:
            with copy.connect() as old, target.begin() as new:
                names = set(inspect(old).get_table_names())
                if not {"products", "orders", "guardrails", "audit_log"} <= names:
                    raise ValueError("Source is not a TrustRail database")
                Base.metadata.create_all(new)
                tables = Base.metadata.sorted_tables
                for table in tables:
                    new.execute(text(f'LOCK TABLE "{table.name}" IN ACCESS EXCLUSIVE MODE'))
                    if new.execute(select(table).limit(1)).first():
                        raise ValueError("Destination already contains data. Import cancelled.")
                counts = {}
                for table in tables:
                    # Active login credentials must be renewed after cutover.
                    if table.name not in names or table.name == "logins":
                        continue
                    query = select(table).order_by(*table.primary_key.columns)
                    rows = list(old.execute(query).mappings())
                    if rows:
                        new.execute(table.insert(), [dict(row) for row in rows])
                    if list(new.execute(query).mappings()) != rows:
                        raise ValueError(f"Verification failed for {table.name}")
                    counts[table.name] = len(rows)
                for name in ("guardrails", "audit_log"):
                    new.execute(text(f"""SELECT setval(pg_get_serial_sequence('{name}', 'id'),
                        COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {name}"""))
                return counts
        finally:
            copy.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    print("Verified imported rows", migrate(args.source, engine))
