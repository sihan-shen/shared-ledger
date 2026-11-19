"""Initialize a dedicated development database selected through DATABASE_URL."""

import os

from app.storage.schema import initialize_schema

if __name__ == "__main__":
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("请先设置DATABASE_URL，指向专用PostgreSQL数据库")
    initialize_schema(dsn)
    print("PostgreSQL schema version 11 is ready.")
