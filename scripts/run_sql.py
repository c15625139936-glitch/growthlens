"""极简 SQL 执行器：读取 .sql 文件并按分号切分依次执行。

用 psycopg 的 execute 逐条跑，避免依赖 psql 客户端。
"""
import os
import sys
from pathlib import Path

import psycopg


def dsn() -> str:
    return os.getenv(
        "DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens"
    )


def split_statements(sql: str) -> list[str]:
    """按分号切分，忽略注释行。够用于本项目，不处理存储过程内的分号。"""
    lines = [
        line
        for line in sql.splitlines()
        if not line.strip().startswith("--")
    ]
    body = "\n".join(lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def run_file(path: str) -> None:
    statements = split_statements(Path(path).read_text(encoding="utf-8"))
    with psycopg.connect(dsn()) as conn:
        for i, stmt in enumerate(statements, 1):
            head = " ".join(stmt.split())[:80]
            print(f"[{i}/{len(statements)}] {head}")
            conn.execute(stmt)
        conn.commit()
    print(f"done: {path}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python -m scripts.run_sql <file.sql>")
    for f in sys.argv[1:]:
        run_file(f)