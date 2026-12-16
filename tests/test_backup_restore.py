"""Backup and restore round trip against the real database.

    manus-webdev-test run --empty-db -- python -m unittest tests.test_backup_restore -v
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

import database

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(script, *args):
    return subprocess.run([sys.executable, os.path.join(ROOT, 'scripts', script), *args],
                          capture_output=True, text=True, timeout=180, cwd=ROOT)


class BackupRestore(unittest.TestCase):
    def setUp(self):
        database.init()
        self.c = database.connect()
        self.c.autocommit(True)

    def tearDown(self):
        database.release(self.c)

    def count(self, sql, args=()):
        cur = self.c.cursor()
        cur.execute(sql, args)
        return cur.fetchone()['n']

    def test_roundtrip_and_refusal(self):
        name = 'bk' + os.urandom(4).hex()
        cur = self.c.cursor()
        cur.execute('INSERT INTO users(name,password,minutes,created) VALUES(%s,%s,%s,%s)', (name, 'x' * 20, 30, time.time()))
        uid = cur.lastrowid
        mid = self.count('SELECT MIN(id) n FROM meanings')
        cur.execute('INSERT INTO progress(user_id,meaning_id,d,s,last,due,failures) VALUES(%s,%s,5,2,1,1,1)', (uid, mid))
        cur.execute("INSERT INTO logs(user_id,meaning_id,kind,g,seconds,base_days,factor,scheduled_days,created,day,previous) "
                    "VALUES(%s,%s,'study',3,5,1,1.05,1.05,1,'2026-12-16',NULL)", (uid, mid))
        tmp = tempfile.mkdtemp()
        out = run('backup.py', tmp)
        self.assertEqual(out.returncode, 0, out.stderr)
        zips = [f for f in os.listdir(tmp) if f.endswith('.zip')]
        self.assertEqual(len(zips), 1)
        path = os.path.join(tmp, zips[0])
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            for t in ('meta', 'users', 'meanings', 'progress', 'logs', 'plans', 'tests', 'books', 'book_items', 'confusables', 'login_attempts'):
                self.assertIn(f'{t}.csv', names)
            self.assertIn('manifest.json', names)
            self.assertIn(name, z.read('users.csv').decode())
        # refuses to restore over existing data
        refused = run('restore.py', path)
        self.assertEqual(refused.returncode, 1, refused.stdout)
        # forced restore keeps every row
        before = (self.count('SELECT COUNT(*) n FROM users'), self.count('SELECT COUNT(*) n FROM logs'),
                  self.count('SELECT COUNT(*) n FROM meanings'), self.count('SELECT COUNT(*) n FROM progress'))
        forced = run('restore.py', path, '--force')
        self.assertEqual(forced.returncode, 0, forced.stderr + forced.stdout)
        after = (self.count('SELECT COUNT(*) n FROM users'), self.count('SELECT COUNT(*) n FROM logs'),
                 self.count('SELECT COUNT(*) n FROM meanings'), self.count('SELECT COUNT(*) n FROM progress'))
        self.assertEqual(before, after)
        self.assertEqual(self.count('SELECT COUNT(*) n FROM users WHERE name=%s', (name,)), 1)
        self.assertEqual(self.count('SELECT COUNT(*) n FROM logs WHERE user_id=%s', (uid,)), 1)


if __name__ == '__main__':
    unittest.main()
