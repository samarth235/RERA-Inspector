"""Shared helpers for the ML jobs: Postgres access, model registry, artifact store (Mongo)."""
from __future__ import annotations

import json
import os
import pickle
from datetime import date, datetime

import pandas as pd
import psycopg2
import psycopg2.extras

from scraper.krera import db as mongo

DSN = os.getenv("DATABASE_URL", "postgresql://rera:rera@localhost:5432/rera_inspector")
VERSION = date.today().strftime("%Y.%m.%d")


def connect():
    conn = psycopg2.connect(DSN, options="-c search_path=rera,public")
    return conn


def df(conn, sql: str, params=None) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])


def register_model(conn, task: str, algorithm: str, n_train: int, metrics: dict, params: dict) -> int:
    """New active model version for `task` (same-day re-runs replace that day's version)."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM ml_model WHERE task = %s AND version = %s", (task, VERSION))
        cur.execute("UPDATE ml_model SET is_active = FALSE WHERE task = %s", (task,))
        cur.execute("""INSERT INTO ml_model (task, version, algorithm, n_train, metrics, params, is_active)
                       VALUES (%s,%s,%s,%s,%s,%s,TRUE) RETURNING model_id""",
                    (task, VERSION, algorithm, n_train, json.dumps(metrics, default=str),
                     json.dumps(params, default=str)))
        return cur.fetchone()[0]


def save_artifact(task: str, model, meta: dict):
    """Pickled model + metadata in Mongo ml_artifacts (binary blobs belong in the document store)."""
    mongo()["ml_artifacts"].replace_one({"_id": f"{task}:{VERSION}"}, {
        "_id": f"{task}:{VERSION}", "task": task, "version": VERSION, "created": datetime.now(),
        "model": pickle.dumps(model), "meta": json.loads(json.dumps(meta, default=str))}, upsert=True)


def execute_values(conn, sql: str, rows, page_size=1000):
    with conn.cursor() as cur:
        psycopg2.extras.execute_values(cur, sql, rows, page_size=page_size)
