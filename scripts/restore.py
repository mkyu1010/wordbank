#!/usr/bin/env python3
"""Restore a WordBank backup zip (created by scripts/backup.py) into DATABASE_URL.

Usage:  DATABASE_URL=... python scripts/restore.py backups/wordbank-backup-XXXX.zip [--force]

Without --force the script refuses to write when the users or meanings tables
already contain rows.  With --force every application table is emptied first
(THIS DESTROYS EXISTING DATA).  Tables are recreated with the current schema
before loading.
"""
import csv
import io
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database  # noqa: E402

TABLES = ['meta', 'users', 'meanings', 'confusables', 'books', 'book_items',
          'progress', 'logs', 'tests', 'plans', 'login_attempts']
NULLABLE = {'logs': {'previous'}, 'users': {'level', 'levels', 'diag'}}  # every other column is NOT NULL in the schema


def main():
    args = [a for a in sys.argv[1:] if a != '--force']
    force = '--force' in sys.argv[1:]
    if len(args) != 1:
        print(__doc__)
        sys.exit(2)
    path = args[0]
    conn = database.connect()
    try:
        cur = conn.cursor()
        for stmt in database.SCHEMA:
            cur.execute(stmt)
        conn.commit()
        cur.execute('SELECT COUNT(*) n FROM users')
        users = cur.fetchone()['n']
        cur.execute('SELECT COUNT(*) n FROM meanings WHERE owner_id<>0')
        custom = cur.fetchone()['n']
        if (users or custom) and not force:
            print('Refusing to restore: database already contains data. Re-run with --force to overwrite.')
            sys.exit(1)
        if force:
            for table in TABLES:
                cur.execute(f'DELETE FROM `{table}`')
            conn.commit()
        with zipfile.ZipFile(path) as z:
            for table in TABLES:
                name = f'{table}.csv'
                if name not in z.namelist():
                    continue
                reader = csv.reader(io.StringIO(z.read(name).decode('utf-8')))
                cols = next(reader, None)
                if not cols:
                    continue
                null_cols = NULLABLE.get(table, set())
                rows = [[None if (v == '' and c in null_cols) else v for c, v in zip(cols, row)] for row in reader]
                if not rows:
                    continue
                sql = f"INSERT INTO `{table}` (" + ','.join(f'`{c}`' for c in cols) + ') VALUES (' + ','.join(['%s'] * len(cols)) + ')'
                for i in range(0, len(rows), 200):
                    cur.executemany(sql, rows[i:i + 200])
                print(f'  restored {table}: {len(rows)} rows')
        conn.commit()
        print('Restore finished.')
    except Exception:
        conn.rollback()
        raise
    finally:
        database.release(conn)


if __name__ == '__main__':
    main()
