"""Mutant of example/service/reserve_worker.py: dedup record written in its own transaction (dedup=separate).

The fault-injection harness must report a double effect for this worker.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "example/service"))
import reserve_worker as ref  # noqa: E402

ref.FAULT_POINTS = ("received", "after_stock_commit", "after_commit")


def handle(conn, business_id, quantity):
    ref.fault("received")
    row = conn.execute("SELECT outcome FROM reservations WHERE business_id = ?", (business_id,)).fetchone()
    if row:
        return {"outcome": row[0], "duplicate": True}
    updated = conn.execute("UPDATE inventory SET stock = stock - ? WHERE id = 1 AND stock >= ?",
                           (quantity, quantity)).rowcount
    ref.fault("after_stock_commit")
    outcome = "accepted" if updated else "rejected"
    conn.execute("INSERT INTO reservations VALUES (?, ?, ?)", (business_id, quantity, outcome))
    ref.fault("after_commit")
    return {"outcome": outcome, "duplicate": False}


ref.handle = handle

if __name__ == "__main__":
    sys.exit(ref.main())
