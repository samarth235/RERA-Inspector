"""CLI:  python -m scraper {lists|index|details|stats} [options]

  lists                          master list + public completed/rejected/withdrawn/lok-adalat tables
  index   [--district D]         district search -> project_index (all districts by default)
  details [--district D|all] [--limit N] [--status W,R] [--ids FILE]
                                 full project pages (default Bengaluru Urban, 1000);
                                 --ids: file of portal internal ids, one per line (e.g. from Postgres)
  stats                          what is stored
Add --refresh to re-download pages already in Mongo.
"""
import argparse

from scraper import krera

p = argparse.ArgumentParser(prog="python -m scraper")
p.add_argument("cmd", choices=["lists", "index", "details", "stats"])
p.add_argument("--district")
p.add_argument("--limit", type=int, default=1000)
p.add_argument("--status", help="comma-separated status prefixes, e.g. WITHDRAWN,REVOKED")
p.add_argument("--ids", help="file with portal internal ids to fetch, one per line")
p.add_argument("--refresh", action="store_true")
a = p.parse_args()

if a.cmd == "lists":
    krera.fetch_lists(a.refresh)
elif a.cmd == "index":
    krera.index_all(a.district, a.refresh)
elif a.cmd == "details":
    ids = open(a.ids).read().split() if a.ids else None
    district = None if a.district == "all" or ids else (a.district or "Bengaluru Urban")
    krera.fetch_details(district, a.limit, a.refresh, a.status.split(",") if a.status else None, ids)
else:
    krera.stats()
