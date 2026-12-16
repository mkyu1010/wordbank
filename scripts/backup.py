#!/usr/bin/env python3
"""Back up every WordBank table from DATABASE_URL into one zip of CSV files.

Usage:  DATABASE_URL=... python scripts/backup.py [output_dir]
Default output_dir is ./backups.  The zip contains one <table>.csv per table and
manifest.json (row counts, seed version, UTC timestamp).

The dump includes password hashes (never plaintext passwords) and the session
signing secret stored in the meta table: keep backup files private.
"""
import csv
import io
import json
import os
import sys
import time
import zipfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database  # noqa: E402

TABLES = ['meta', 'users', 'meanings', 'confusables', 'books', 'book_items',
          'progress', 'logs', 'tests', 'plans', 'login_attempts']


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else 'backups'
    os.makedirs(out_dir, exist_ok=True)
    conn = database.connect()
    try:
        cur = conn.cursor()
        name = 'wordbank-backup-' + time.strftime('%Y%m%d-%H%M%S') + '.zip'
        path = os.path.join(out_dir, name)
        counts = {}
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            for table in TABLES:
                cur.execute(f'SELECT * FROM `{table}`')
                rows = cur.fetchall()
                cols = [d[0] for d in cur.description]
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow(cols)
                for row in rows:
                    writer.writerow(['' if v is None else v for v in row.values()])
                z.writestr(f'{table}.csv', buf.getvalue())
                counts[table] = len(rows)
            cur.execute("SELECT v FROM meta WHERE k='seed_version'")
            seed = cur.fetchone()
            z.writestr('manifest.json', json.dumps({
                'app': 'WordBank', 'created_utc': datetime.now(timezone.utc).isoformat(),
                'seed_version': seed['v'] if seed else None, 'tables': counts,
            }, indent=2))
        print(path)
        for k, v in counts.items():
            print(f'  {k}: {v}')
    finally:
        database.release(conn)


if __name__ == '__main__':
    main()
