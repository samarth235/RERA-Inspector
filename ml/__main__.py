"""python -m ml : complaint matching -> distress model -> QPR anomalies -> rescore.

All steps run in one transaction; the health scores are recomputed at the end so the
ML evidence shows up as red flags.
"""
import json
import warnings

from ml import anomaly, evaluator, match
from ml.common import connect

warnings.filterwarnings("ignore", category=UserWarning)

if __name__ == "__main__":
    conn = connect()
    with conn:
        with conn.cursor() as cur:
            cur.execute("SET rera.auto_score = 'off'")
        for name, job in (("entity match", match.run), ("distress model", evaluator.run),
                          ("QPR anomalies", anomaly.run)):
            print(f"== {name}")
            print(json.dumps(job(conn), indent=1, default=str))
        with conn.cursor() as cur:
            cur.execute("SELECT recompute_all_scores()")
            print("== rescored", cur.fetchone()[0], "projects")
