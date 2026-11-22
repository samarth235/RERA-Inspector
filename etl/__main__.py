"""python -m etl : rebuild the rera schema and load everything scraped into PostgreSQL + MongoDB."""
from etl.load import Loader

if __name__ == "__main__":   # guard: parsing runs in worker processes
    Loader().run()
