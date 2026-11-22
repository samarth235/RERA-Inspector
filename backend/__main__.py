"""python -m backend classify [--limit N]   classify unclassified complaints with Gemini, then rescore."""
import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")   # before ai reads its settings

from backend import pipeline          # noqa: E402
from backend.db import cursor         # noqa: E402

p = argparse.ArgumentParser(prog="python -m backend")
p.add_argument("cmd", choices=["classify"])
p.add_argument("--limit", type=int, help="max distinct complaint texts (for a trial run)")
a = p.parse_args()

if a.cmd == "classify":
    print(json.dumps(pipeline.classify_all(limit=a.limit), indent=1))
    with cursor() as cur:
        cur.execute("SET rera.auto_score = 'off'; SELECT recompute_all_scores() AS n")
        print("rescored", cur.fetchone()["n"], "projects")
