"""RULE-STOCK-001 reference consumer: dedup record and conditional decrement in one transaction, ACK after commit.

Used only by scripts/inject_faults.py. Printing the outcome is the ACK. SPECBRIDGE_FAULT=<point> exits the
process at that point without cleanup, as a crash would.
"""
import argparse
import json
import os
import sqlite3
import sys

FAULT_POINTS = ("received", "before_commit", "after_commit")


def fault(point):
    if os.environ.get("SPECBRIDGE_FAULT") == point:
        os._exit(70)


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def init(conn, stock):
    conn.executescript("""
        CREATE TABLE inventory (id INTEGER PRIMARY KEY CHECK (id = 1), stock INTEGER NOT NULL CHECK (stock >= 0));
        CREATE TABLE reservations (business_id TEXT PRIMARY KEY, quantity INTEGER NOT NULL, outcome TEXT NOT NULL);
    """)
    conn.execute("INSERT INTO inventory VALUES (1, ?)", (stock,))


def handle(conn, business_id, quantity):
    fault("received")
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute("SELECT outcome FROM reservations WHERE business_id = ?", (business_id,)).fetchone()
    if row:
        outcome, duplicate = row[0], True
    else:
        updated = conn.execute("UPDATE inventory SET stock = stock - ? WHERE id = 1 AND stock >= ?",
                               (quantity, quantity)).rowcount
        outcome, duplicate = ("accepted" if updated else "rejected"), False
        conn.execute("INSERT INTO reservations VALUES (?, ?, ?)", (business_id, quantity, outcome))
    fault("before_commit")
    conn.execute("COMMIT")
    fault("after_commit")
    return {"outcome": outcome, "duplicate": duplicate}


def state(conn):
    (stock,) = conn.execute("SELECT stock FROM inventory WHERE id = 1").fetchone()
    rows = conn.execute("SELECT business_id, outcome FROM reservations ORDER BY business_id").fetchall()
    return {"stock": stock, "reservations": dict(rows)}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db")
    parser.add_argument("command", choices=("fault-points", "init", "handle", "state"))
    parser.add_argument("args", nargs="*")
    args = parser.parse_args(argv)
    if args.command == "fault-points":
        print(json.dumps(FAULT_POINTS))
        return 0
    conn = connect(args.db)
    if args.command == "init":
        init(conn, int(args.args[0]))
        return 0
    if args.command == "handle":
        print(json.dumps(handle(conn, args.args[0], int(args.args[1]))), flush=True)
        return 0
    print(json.dumps(state(conn)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
