"""End-to-end tests of every user-facing function against the real database.

Run through the platform test runner so DATABASE_URL points at an isolated copy:
    manus-webdev-test run --empty-db -- python -m unittest tests.test_app_e2e -v
"""
import csv
import hashlib
import io
import json
import os
import random
import re
import subprocess
import sys
import time
import unittest

from algorithms.review import review
from app import app
import database

app.config['TESTING'] = True
SUF = os.urandom(3).hex()
IP_KEY = hashlib.sha256(b'ip|127.0.0.1').hexdigest()[:64]


def csrf(html):
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    assert m, html[:400]
    return m.group(1)


def word_of(html):
    m = re.search(r'<h1 class="word">([^<]+)</h1>', html)
    return m.group(1).strip() if m else None


class DB:
    def __init__(self):
        self.c = database.connect()
        self.c.autocommit(True)  # read fresh rows: the app's own writes are committed per request

    def one(self, sql, args=()):
        cur = self.c.cursor()
        cur.execute(sql, args)
        return cur.fetchone()

    def all(self, sql, args=()):
        cur = self.c.cursor()
        cur.execute(sql, args)
        return cur.fetchall()

    def ex(self, sql, args=()):
        cur = self.c.cursor()
        cur.execute(sql, args)
        self.c.commit()
        return cur.rowcount

    def close(self):
        database.release(self.c)


class E2E(unittest.TestCase):
    counter = 0

    @classmethod
    def setUpClass(cls):
        cls.db = DB()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        E2E.counter += 1
        self.db.ex('DELETE FROM login_attempts WHERE k=%s', (IP_KEY,))

    # -------------------------------------------------------------- helpers
    def new_name(self):
        return f'u{SUF}{E2E.counter}{random.randint(0, 99999)}'

    def register(self, name=None, pw='password123', minutes='30', diagnose=True, domains=None):
        name = name or self.new_name()
        c = app.test_client()
        html = c.get('/auth').get_data(as_text=True)
        r = c.post('/auth', data={'csrf': csrf(html), 'mode': 'register', 'name': name,
                                  'password': pw, 'minutes': minutes})
        self.assertEqual(r.status_code, 302)
        uid = self.db.one('SELECT id FROM users WHERE name=%s', (name,))['id']
        if diagnose:
            self.diagnose(c, uid, domains)
        return c, uid, name

    def diagnose(self, c, uid, domains=None, answer=None):
        """Answer the diagnosis; returns elapsed seconds and the set of domains asked."""
        r = c.get('/diagnosis')
        self.assertEqual(r.status_code, 200)
        asked, steps, t0 = set(), 0, time.time()
        while '초기 진단 결과' not in r.get_data(as_text=True):
            steps += 1
            self.assertLess(steps, 40, 'diagnosis did not finish')
            st = self.db.one('SELECT diag FROM users WHERE id=%s', (uid,))
            html = r.get_data(as_text=True)
            mid = re.search(r'name="mid" value="(\d+)"', html).group(1)
            # answer the way the browser does: use the value the option button carries
            ui_values = re.findall(r'data-ans="(-?\d+)"', html)
            if answer is None:
                ans = random.choice(ui_values) if ui_values else '-1'
            else:
                ans = str(answer)
            r = c.post('/diagnosis', data={'csrf': csrf(html), 'mid': mid, 'ans': ans})
            self.assertEqual(r.status_code, 200)
            if st and st['diag']:
                cur = json.loads(st['diag']).get('cur')
                if cur:
                    asked.add(cur['domain'])
        self.assertLess(time.time() - t0, 300, 'diagnosis must finish within 5 minutes')
        if domains is not None:
            domains.update(asked)
        return time.time() - t0

    def study(self, c, grade=3, seconds=5.0):
        """Start/open the next plan item and rate it. Returns (mid, word, html) or None."""
        r = c.get('/learn')
        if r.status_code == 302:
            return None
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        m = re.search(r'action="/bundle/(\d+)/start"', html)
        if m:
            r = c.post(f'/bundle/{m.group(1)}/start', data={'csrf': csrf(html)})
            self.assertEqual(r.status_code, 302)
            r = c.get('/learn')
            html = r.get_data(as_text=True)
        m = re.search(r'action="/learn/(\d+)"', html)
        self.assertIsNotNone(m, html[:600])
        mid, word = int(m.group(1)), word_of(html)
        r = c.post(f'/learn/{mid}', data={'csrf': csrf(html), 'grade': str(grade), 'seconds': str(seconds)})
        self.assertEqual(r.status_code, 302)
        return mid, word

    def login(self, name, pw='password123'):
        c = app.test_client()
        html = c.get('/auth').get_data(as_text=True)
        r = c.post('/auth', data={'csrf': csrf(html), 'mode': 'login', 'name': name, 'password': pw})
        return c, r

    def tok(self, c, path):
        return csrf(c.get(path).get_data(as_text=True))

    # -------------------------------------------------------------- tests
    def test_01_diagnosis_is_mandatory_bounded_and_covers_all_domains(self):
        c, uid, _ = self.register(diagnose=False)
        for path in ('/', '/learn', '/books', '/weak', '/history', '/export/research.csv'):
            r = c.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertIn('/diagnosis', r.headers['Location'], path)
        self.assertIsNone(self.db.one('SELECT level FROM users WHERE id=%s', (uid,))['level'])
        # stale/forged question id is rejected
        html = c.get('/diagnosis').get_data(as_text=True)
        r = c.post('/diagnosis', data={'csrf': csrf(html), 'mid': '999999', 'ans': '0'})
        self.assertEqual(r.status_code, 400)
        domains = set()
        elapsed = self.diagnose(c, uid, domains)
        self.assertLess(elapsed, 300)
        self.assertEqual(domains, {'vocab', 'polysemy', 'idiom', 'context', 'spelling'})
        row = self.db.one('SELECT level, levels, diag FROM users WHERE id=%s', (uid,))
        self.assertIsNotNone(row['level'])
        self.assertEqual(sorted(json.loads(row['levels'])), sorted(['vocab', 'polysemy', 'idiom', 'context', 'spelling']))
        self.assertIsNone(row['diag'])
        self.assertEqual(c.get('/').status_code, 200)

    def test_02_diagnosis_expires_after_five_minutes(self):
        c, uid, _ = self.register(diagnose=False)
        c.get('/diagnosis')
        past = json.dumps({'start': time.time() - 301, 'domains': {k: {'level': 3, 'n': 0, 'correct': 0} for k in ('vocab', 'polysemy', 'idiom', 'context', 'spelling')},
                           'asked': [], 'counts': {k: 0 for k in ('vocab', 'polysemy', 'idiom', 'context', 'spelling')}, 'cur': None, 'qstart': 0})
        self.db.ex('UPDATE users SET diag=%s WHERE id=%s', (past, uid))
        r = c.get('/diagnosis')
        self.assertIn('초기 진단 결과', r.get_data(as_text=True))
        self.assertIsNotNone(self.db.one('SELECT level FROM users WHERE id=%s', (uid,))['level'])

    def test_03_registration_login_logout_csrf_and_rate_limit(self):
        c, uid, name = self.register()
        pw = self.db.one('SELECT password FROM users WHERE id=%s', (uid,))['password']
        self.assertNotIn('password123', pw)
        self.assertTrue(pw.startswith(('scrypt:', 'pbkdf2:')), pw[:12])
        # logout
        r = c.post('/logout', data={'csrf': self.tok(c, '/')})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c.get('/').status_code, 302)
        # login from a "new device"
        c2, r = self.login(name)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c2.get('/').status_code, 200)
        # duplicate registration is rejected
        html = c.get('/auth').get_data(as_text=True)
        r = c.post('/auth', data={'csrf': csrf(html), 'mode': 'register', 'name': name, 'password': 'password123'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM users WHERE name=%s', (name,))['n'], 1)
        # CSRF
        r = c2.post('/logout', data={})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(c2.get('/').status_code, 200)  # still logged in
        c3 = app.test_client()
        html = c3.get('/auth').get_data(as_text=True)
        r = c3.post('/auth', data={'mode': 'login', 'name': name, 'password': 'password123'})
        self.assertEqual(r.status_code, 400)
        # login rate limit (8 failures per name+IP, 15 min)
        target = self.new_name()
        for i in range(8):
            _, r = self.login(target, 'wrong-password')
            self.assertEqual(r.status_code, 302)
        _, r = self.login(target, 'wrong-password')
        self.assertEqual(r.status_code, 429)
        _, r = self.login(name)  # different name from same IP still allowed
        self.assertEqual(r.status_code, 302)

    def test_04_study_records_once_and_edit_recomputes(self):
        c, uid, _ = self.register(minutes='60')
        mid, word = self.study(c, grade=3, seconds=6.0)
        self.assertTrue(mid and word)
        logs = self.db.all('SELECT * FROM logs WHERE user_id=%s AND meaning_id=%s', (uid, mid))
        self.assertEqual(len(logs), 1)
        log = logs[0]
        self.assertEqual(log['kind'], 'study')
        nd, ns, base, k, iv = review(None, None, 0, 3, 6.0, [], True)
        p = self.db.one('SELECT * FROM progress WHERE user_id=%s AND meaning_id=%s', (uid, mid))
        self.assertAlmostEqual(p['s'], ns, places=9)
        self.assertAlmostEqual(p['d'], nd, places=9)
        self.assertGreaterEqual(k, 0.9)
        self.assertLessEqual(k, 1.1)
        # re-rating the same word (e.g. by pressing back / another tab) must not add a record
        r = c.post(f'/learn/{mid}', data={'csrf': self.tok(c, f'/learn?id={mid}'), 'grade': '4', 'seconds': '2'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM logs WHERE user_id=%s AND meaning_id=%s', (uid, mid))['n'], 1)
        p2 = self.db.one('SELECT * FROM progress WHERE user_id=%s AND meaning_id=%s', (uid, mid))
        self.assertAlmostEqual(p2['s'], p['s'], places=9)
        # viewing the previous word again works and shows the recorded state
        r = c.get(f'/learn?id={mid}')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(word_of(r.get_data(as_text=True)), word)
        # edit the rating: still one record, recomputed from the stored previous state
        lid = log['id']
        html = c.get(f'/log/{lid}/edit').get_data(as_text=True)
        self.assertIn(word, html)
        r = c.post(f'/log/{lid}/edit', data={'csrf': csrf(html), 'grade': '1'})
        self.assertEqual(r.status_code, 302)
        rows = self.db.all('SELECT * FROM logs WHERE user_id=%s AND meaning_id=%s', (uid, mid))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['g'], 1)
        self.assertEqual(rows[0]['edited'], 1)
        nd, ns, *_ = review(None, None, 0, 1, 6.0, [], True)
        p3 = self.db.one('SELECT * FROM progress WHERE user_id=%s AND meaning_id=%s', (uid, mid))
        self.assertAlmostEqual(p3['s'], ns, places=9)
        self.assertEqual(p3['failures'], 1)
        # an older rating cannot be edited once a later record exists
        self.db.ex("INSERT INTO logs(user_id,meaning_id,kind,g,seconds,base_days,factor,scheduled_days,created,day,previous) "
                   "VALUES(%s,%s,'study',3,5,1,1,1,%s,'2099-01-01',NULL)", (uid, mid, time.time()))
        r = c.get(f'/log/{lid}/edit')
        self.assertEqual(r.status_code, 302)
        self.db.ex("DELETE FROM logs WHERE user_id=%s AND day='2099-01-01'", (uid,))
        # invalid grades rejected
        self.assertEqual(c.post(f'/log/{lid}/edit', data={'csrf': self.tok(c, f'/log/{lid}/edit'), 'grade': '9'}).status_code, 400)

    def test_05_device_sync_isolation_and_persistence(self):
        a, ua, na = self.register(minutes='60')
        m1, _ = self.study(a, 3)
        m2, _ = self.study(a, 2)
        b, ub, nb = self.register(minutes='60')
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM logs WHERE user_id=%s', (ub,))['n'], 0)
        # same account, second device (PC / iPad)
        a2, r = self.login(na)
        self.assertEqual(r.status_code, 302)
        home = a2.get('/').get_data(as_text=True)
        self.assertIn('2 /', home)
        self.assertEqual(a2.get(f'/learn?id={m1}').status_code, 200)
        # already-rated on device 1: not recorded twice on device 2
        r = a2.post(f'/learn/{m1}', data={'csrf': self.tok(a2, f'/learn?id={m1}'), 'grade': '4', 'seconds': '3'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM logs WHERE user_id=%s AND meaning_id=%s', (ua, m1))['n'], 1)
        # user B cannot see or modify A's records
        lid = self.db.one('SELECT id FROM logs WHERE user_id=%s', (ua,))['id']
        self.assertEqual(b.get(f'/log/{lid}/edit').status_code, 404)
        self.assertEqual(b.get('/export/research.csv').get_data(as_text=True).count('\n'), 1)  # header only
        self.assertNotIn(self.code_of(ua), b.get('/export/research.csv').get_data(as_text=True))
        # persistence: a fresh process sees the rows (survives restarts/redeploys)
        out = subprocess.run([sys.executable, '-c',
                              'import database; c=database.connect(); cur=c.cursor(); '
                              f"cur.execute('SELECT COUNT(*) n FROM logs WHERE user_id={ua}'); print(cur.fetchone()['n'])"],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), '2', out.stderr)

    def code_of(self, uid):
        import app as appmod
        return appmod.user_code(uid)

    def test_06_books_crud_word_management_and_isolation(self):
        a, ua, na = self.register()
        b, ub, nb = self.register()
        r = a.post('/books', data={'csrf': self.tok(a, '/books'), 'name': '내 단어장'})
        self.assertEqual(r.status_code, 302)
        bid = self.db.one('SELECT id FROM books WHERE user_id=%s', (ua,))['id']
        # add
        html = a.get('/books').get_data(as_text=True)
        r = a.post(f'/books/{bid}/add', data={'csrf': csrf(html), 'word': 'Zebrafish', 'meaning': '제브라피시',
                                              'pos': 'n', 'example': 'The zebrafish is small.', 'translation': '제브라피시는 작다.',
                                              'category': '과학', 'level': '2'})
        self.assertEqual(r.status_code, 302)
        w = self.db.one('SELECT * FROM meanings WHERE owner_id=%s AND word=%s', (ua, 'zebrafish'))
        self.assertTrue(w and w['translation'])
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 1)
        # duplicate add is ignored
        a.post(f'/books/{bid}/add', data={'csrf': self.tok(a, '/books'), 'word': 'Zebrafish', 'meaning': '제브라피시'})
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM meanings WHERE owner_id=%s AND word=%s', (ua, 'zebrafish'))['n'], 1)
        # invalid pos rejected
        a.post(f'/books/{bid}/add', data={'csrf': self.tok(a, '/books'), 'word': 'Bad', 'meaning': '나쁜', 'pos': 'zz'})
        self.assertIsNone(self.db.one('SELECT id FROM meanings WHERE word=%s', ('bad',)))
        # import CSV
        buf = io.BytesIO(('word,meaning,pos,example,translation,category,level\n'
                          'Quokka,쿼카,n,The quokka smiles.,쿼카는 미소 짓는다.,일상,2\n'
                          'Umbra,암영,n,,,과학,4\n').encode())
        r = a.post(f'/books/{bid}/import', data={'csrf': self.tok(a, '/books'), 'csv': (buf, 'w.csv')},
                   content_type='multipart/form-data')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM meanings WHERE owner_id=%s', (ua,))['n'], 3)
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 3)
        # import same file again: no duplicates
        buf = io.BytesIO(('word,meaning\nQuokka,쿼카\nUmbra,암영\n').encode())
        a.post(f'/books/{bid}/import', data={'csrf': self.tok(a, '/books'), 'csv': (buf, 'w2.csv')}, content_type='multipart/form-data')
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 3)
        # built-in words can be added to a book by their word/meaning
        built = self.db.one('SELECT id,word,meaning FROM meanings WHERE owner_id=0 ORDER BY id LIMIT 1')
        a.post(f'/books/{bid}/add', data={'csrf': self.tok(a, '/books'), 'word': built['word'], 'meaning': built['meaning']})
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 4)
        a.post(f'/books/{bid}/remove/{built["id"]}', data={'csrf': self.tok(a, '/books')})
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 3)
        # rename
        a.post(f'/books/{bid}/rename', data={'csrf': self.tok(a, '/books'), 'name': '수정된 단어장'})
        self.assertEqual(self.db.one('SELECT name FROM books WHERE id=%s', (bid,))['name'], '수정된 단어장')
        # edit the custom word
        html = a.get(f'/words/{w["id"]}/edit').get_data(as_text=True)
        r = a.post(f'/words/{w["id"]}/edit', data={'csrf': csrf(html), 'word': 'Zebrafish', 'meaning': '제브라피시',
                                                   'pos': 'n', 'example': 'Zebrafish swim.', 'translation': '제브라피시가 헤엄친다.',
                                                   'category': '과학', 'level': '3'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db.one('SELECT translation FROM meanings WHERE id=%s', (w['id'],))['translation'], '제브라피시가 헤엄친다.')
        # user B cannot read, edit, delete or remove A's resources
        for req in (('get', f'/words/{w["id"]}/edit', None), ('post', f'/words/{w["id"]}/edit', {'csrf': self.tok(b, '/books'), 'word': 'x', 'meaning': 'y'}),
                    ('post', f'/words/{w["id"]}/delete', {'csrf': self.tok(b, '/books')}),
                    ('post', f'/books/{bid}/rename', {'csrf': self.tok(b, '/books'), 'name': 'hack'}),
                    ('post', f'/books/{bid}/delete', {'csrf': self.tok(b, '/books')}),
                    ('post', f'/books/{bid}/remove/{w["id"]}', {'csrf': self.tok(b, '/books')})):
            resp = getattr(b, req[0])(req[1], data=req[2]) if req[0] == 'post' else b.get(req[1])
            self.assertEqual(resp.status_code, 404, req[1])
        self.assertEqual(self.db.one('SELECT name FROM books WHERE id=%s', (bid,))['name'], '수정된 단어장')
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 3)
        # built-in words are shared and cannot be edited/deleted by users
        self.assertEqual(a.get(f'/words/{built["id"]}/edit').status_code, 404)
        self.assertEqual(a.post(f'/words/{built["id"]}/delete', data={'csrf': self.tok(a, '/books')}).status_code, 404)
        # remove one word from the book
        a.post(f'/books/{bid}/remove/{w["id"]}', data={'csrf': self.tok(a, '/books')})
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 2)
        # deleting a custom word also deletes its progress/logs
        self.db.ex('INSERT INTO progress(user_id,meaning_id,d,s,last,due,failures) VALUES(%s,%s,5,2,1,1,0)', (ua, w['id']))
        self.db.ex("INSERT INTO logs(user_id,meaning_id,kind,g,seconds,base_days,factor,scheduled_days,created,day,previous) "
                   "VALUES(%s,%s,'study',3,5,1,1,1,1,'2026-01-01',NULL)", (ua, w['id']))
        a.post(f'/words/{w["id"]}/delete', data={'csrf': self.tok(a, '/books')})
        self.assertIsNone(self.db.one('SELECT id FROM meanings WHERE id=%s', (w['id'],)))
        self.assertIsNone(self.db.one('SELECT 1 x FROM progress WHERE meaning_id=%s', (w['id'],)))
        self.assertIsNone(self.db.one('SELECT 1 x FROM logs WHERE meaning_id=%s', (w['id'],)))
        # deleting the book removes its items
        a.post(f'/books/{bid}/delete', data={'csrf': self.tok(a, '/books')})
        self.assertIsNone(self.db.one('SELECT id FROM books WHERE id=%s', (bid,)))
        self.assertEqual(self.db.one('SELECT COUNT(*) n FROM book_items WHERE book_id=%s', (bid,))['n'], 0)

    def test_07_weak_words_and_relearning(self):
        c, uid, _ = self.register(minutes='60')
        mid, _ = self.study(c, grade=1)
        self.assertEqual(self.db.one('SELECT failures FROM progress WHERE user_id=%s AND meaning_id=%s', (uid, mid))['failures'], 1)
        self.db.ex('UPDATE progress SET failures=2, due=%s WHERE user_id=%s AND meaning_id=%s', (time.time() + 999999, uid, mid))
        self.db.ex('DELETE FROM plans WHERE user_id=%s', (uid,))
        html = c.get('/weak').get_data(as_text=True)
        w = self.db.one('SELECT word FROM meanings WHERE id=%s', (mid,))
        self.assertIn(w['word'], html)
        r = c.post('/weak/start', data={'csrf': csrf(html)})
        self.assertEqual(r.status_code, 302)
        plan = json.loads(self.db.one('SELECT items FROM plans WHERE user_id=%s', (uid,))['items'])
        self.assertIn({'id': mid, 'type': '재학습'}, plan['items'])
        html = c.get(f'/learn?id={mid}').get_data(as_text=True)
        self.assertIn('재학습', html)
        c.post(f'/learn/{mid}', data={'csrf': csrf(html), 'grade': '3', 'seconds': '4'})
        log = self.db.one('SELECT kind FROM logs WHERE user_id=%s AND meaning_id=%s ORDER BY id DESC', (uid, mid))
        self.assertEqual(log['kind'], 'relearn')
        self.assertEqual(self.db.one('SELECT failures FROM progress WHERE user_id=%s AND meaning_id=%s', (uid, mid))['failures'], 0)
        self.assertNotIn(w['word'], c.get('/weak').get_data(as_text=True))

    def test_08_random_retrieval_test_does_not_touch_schedules(self):
        c, uid, _ = self.register(minutes='60')
        for _ in range(3):
            self.study(c, 3)
        before = self.db.all('SELECT meaning_id, d, s, due FROM progress WHERE user_id=%s ORDER BY meaning_id', (uid,))
        r = c.get('/test')
        self.assertEqual(r.status_code, 302)
        n, outcomes = 0, []
        r = c.get(r.headers['Location'])
        while '정답률' not in r.get_data(as_text=True):
            n += 1
            self.assertLess(n, 20)
            html = r.get_data(as_text=True)
            word = word_of(html)
            tok = re.search(r'name="tok" value="([^"]+)"', html).group(1)
            with c.session_transaction() as sess:
                mid = sess['test']['ids'][sess['test']['i']]
            correct = self.db.one('SELECT meaning FROM meanings WHERE id=%s', (mid,))['meaning']
            self.assertEqual(self.db.one('SELECT word FROM meanings WHERE id=%s', (mid,))['word'], word)
            given = correct if n % 2 == 0 else 'definitely-not-the-answer'
            r = c.post('/test/answer', data={'csrf': csrf(html), 'tok': tok, 'answer': given, 'seconds': '2'})
            self.assertEqual(r.status_code, 200)
            html2 = r.get_data(as_text=True)
            self.assertEqual('<h2>오답</h2>' in html2, n % 2 == 1, str(re.findall(r'<h2[^>]*>.*?</h2>', html2, re.S)))
            outcomes.append('<h2>정답</h2>' in html2)
            r = c.get('/test/q')
        self.assertEqual(n, 3)
        self.assertEqual(outcomes, [False, True, False])
        rows = self.db.all('SELECT correct FROM tests WHERE user_id=%s ORDER BY id', (uid,))
        self.assertEqual([r['correct'] for r in rows], [0, 1, 0])
        after = self.db.all('SELECT meaning_id, d, s, due FROM progress WHERE user_id=%s ORDER BY meaning_id', (uid,))
        self.assertEqual(before, after)
        # replaying the same token is rejected
        r = c.post('/test/answer', data={'csrf': self.tok(c, '/'), 'tok': tok, 'answer': 'x'})
        self.assertEqual(r.status_code, 400)
        # export includes the test results
        body = c.get('/export/tests.csv').get_data(as_text=True)
        self.assertEqual(len(list(csv.reader(io.StringIO(body.lstrip('\ufeff'))))), 4)

    def test_09_plan_settings_and_home(self):
        c, uid, _ = self.register(minutes='10')
        self.assertEqual(self.db.one('SELECT minutes FROM users WHERE id=%s', (uid,))['minutes'], 10)
        self.assertEqual(c.post('/settings', data={'csrf': self.tok(c, '/'), 'minutes': '5'}).status_code, 400)
        r = c.post('/settings', data={'csrf': self.tok(c, '/'), 'minutes': '60', 'adaptive': 'on'})
        self.assertEqual(r.status_code, 302)
        row = self.db.one('SELECT minutes, adaptive FROM users WHERE id=%s', (uid,))
        self.assertEqual((row['minutes'], row['adaptive']), (60, 1))
        c.post('/settings', data={'csrf': self.tok(c, '/'), 'minutes': '20'})
        self.assertEqual(self.db.one('SELECT adaptive FROM users WHERE id=%s', (uid,))['adaptive'], 0)
        home = c.get('/').get_data(as_text=True)
        self.assertIsNotNone(self.db.one('SELECT items FROM plans WHERE user_id=%s', (uid,)))
        plan = json.loads(self.db.one('SELECT items FROM plans WHERE user_id=%s', (uid,))['items'])
        self.assertGreater(len(plan['items']), 0)
        self.assertLessEqual(len([i for i in plan['items'] if i['type'] == '신규']), 25)
        ids = [i['id'] for i in plan['items']]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn('FSRS', home)
        self.assertIn('오늘의 학습', home)

    def test_10_export_and_anonymity(self):
        a, ua, na = self.register(minutes='60')
        self.study(a, 3)
        self.study(a, 1)
        body = a.get('/export/research.csv').get_data(as_text=True)
        self.assertTrue(body.startswith('\ufeff'))
        rows = list(csv.reader(io.StringIO(body.lstrip('\ufeff'))))
        self.assertEqual(rows[0][0], 'user_code')
        self.assertEqual(len(rows), 3)
        self.assertNotIn(na, body)
        self.assertEqual(rows[1][0], self.code_of(ua))
        b, ub, nb = self.register(minutes='60')
        self.assertNotIn(rows[1][0], b.get('/export/research.csv').get_data(as_text=True))
        self.assertNotEqual(self.code_of(ua), self.code_of(ub))

    def test_11_headers_cookies_and_https_configuration(self):
        c = app.test_client()
        r = c.get('/health')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers['X-Content-Type-Options'], 'nosniff')
        self.assertIn('Content-Security-Policy', r.headers)
        cookie = r.headers.get('Set-Cookie', '')
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Lax', cookie)
        c2, _, _ = self.register()
        self.assertEqual(c2.get('/').headers['Cache-Control'], 'no-store')
        env = dict(os.environ, WORDBANK_HTTPS='1')
        out = subprocess.run([sys.executable, '-c',
                              "import app; c=app.app.config; print(c['SESSION_COOKIE_SECURE'], c['SESSION_COOKIE_SAMESITE'], c['SESSION_COOKIE_HTTPONLY'])"],
                             capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(out.stdout.strip(), 'True None True', out.stderr)
        env = dict(os.environ, WORDBANK_HTTPS='1')
        out = subprocess.run([sys.executable, '-c', "import app; print(app.HTTPS)"], capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(out.stdout.strip(), 'True')

    def test_12_answer_matching_and_input_limits(self):
        from app import answer_matches
        self.assertTrue(answer_matches('견디다', '견디다'))
        self.assertTrue(answer_matches('견디다, 참다', '견디다'))
        self.assertFalse(answer_matches('', '견디다'))
        self.assertFalse(answer_matches('x', '견디다'))
        c, _, _ = self.register()
        self.assertEqual(c.post('/settings', data={'csrf': self.tok(c, '/'), 'minutes': '30'}).status_code, 302)
        r = c.post('/books', data={'csrf': self.tok(c, '/books'), 'name': 'x' * 500})
        self.assertEqual(r.status_code, 302)
        bid = self.db.one('SELECT id FROM books ORDER BY id DESC LIMIT 1')['id']
        self.assertLessEqual(len(self.db.one('SELECT name FROM books WHERE id=%s', (bid,))['name']), 80)
        # upload larger than 2MB is refused
        big = io.BytesIO(b'a' * (2 * 1024 * 1024 + 10))
        r = c.post(f'/books/{bid}/import', data={'csrf': self.tok(c, '/books'), 'csv': (big, 'big.csv')},
                   content_type='multipart/form-data')
        self.assertEqual(r.status_code, 413)


if __name__ == '__main__':
    unittest.main()
