"""Create the database tables. Run from the project root:

    python -m scripts.init_db
"""
from sqlalchemy import inspect

from app.database.db import get_engine, init_db


def main() -> None:
    init_db()
    tables = sorted(inspect(get_engine()).get_table_names())
    print(f"Database ready. {len(tables)} tables:")
    for name in tables:
        print(f"  - {name}")


if __name__ == "__main__":
    main()