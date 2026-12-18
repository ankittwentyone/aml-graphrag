"""Connection helpers for the migrate role."""

from __future__ import annotations

import os
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DSN = "postgresql://aml_migrate:aml_migrate_dev@127.0.0.1:5432/aml"


def migrate_dsn() -> str:
    env_file = ROOT / "backend" / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())
    return os.environ.get("MIGRATE_DATABASE_URL", DEFAULT_DSN)


def connect() -> psycopg.Connection:
    return psycopg.connect(migrate_dsn())
