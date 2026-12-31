"""Rebuild the SQLite database from data/*.csv:  python database/seed_database.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import db

if __name__ == "__main__":
    print(f"Database seeded at {db.reset()}")
