"""단어은행 | WordBank — server-based English vocabulary learning app.

Python 3.11+, Flask, MySQL-compatible database (DATABASE_URL).
All user data lives in the server database; nothing is kept in process memory
or in the container filesystem.
"""
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import secrets
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

import pymysql
from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import database
from algorithms.diagnosis import next_level
from algorithms.plan import build_plan
from algorithms.review import review
from algorithms.similarity import similarity
from database import LOST_CONNECTION, connect, init

HTTPS = os.getenv('WORDBANK_HTTPS') == '1'
KST = timezone(timedelta(hours=9))

app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='None' if HTTPS else 'Lax',
    SESSION_COOKIE_SECURE=HTTPS,
    SESSION_COOKIE_NAME='wordbank_session',
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    TEMPLATES_AUTO_RELOAD=False,
)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

init()
app.secret_key = os.getenv('WORDBANK_SECRET') or database.get_or_create_secret()
DUMMY_HASH = generate_password_hash('wordbank-dummy-password')

DOMAINS = [('vocab', '어휘'), ('polysemy', '다의어'), ('idiom', '숙어'),
           ('context', '문맥 추론'), ('spelling', '철자 구분')]
DOMAIN_KEYS = [d for d, _ in DOMAINS]
DOMAIN_LABEL = dict(DOMAINS)
QUESTION_SECONDS = 15
TOTAL_SECONDS = 300
QUESTIONS_PER_DOMAIN = 3
GRADE_LABEL = {1: '다시', 2: '어려움', 3: '보통', 4: '쉬움'}
POS_LABEL = {'n': '명사', 'v': '동사', 'adj': '형용사', 'adv': '부사'}
POS_LIST = ['n', 'v', 'adj', 'adv']
CATEGORIES = ['행동', '상태', '사고', '변화', '영향', '사회', '경제', '과학', '감정',
              '성격', '시간', '신체', '학문', '일상', '논리', '환경', '숙어', '기타']
ROUTE_MANIFEST = {'routes': [
    {'path': '/auth', 'title': '로그인 / 회원가입'},
    {'path': '/', 'title': '오늘의 학습'},
    {'path': '/diagnosis', 'title': '초기 진단'},
    {'path': '/learn', 'title': '학습'},
    {'path': '/books', 'title': '단어장'},
    {'path': '/history', 'title': '학습 기록'},
    {'path': '/test', 'title': '무작위 인출 테스트'},
    {'path': '/weak', 'title': '취약 단어'},
    {'path': '/export/research.csv', 'title': '연구용 데이터 내보내기'},
]}
NAME_RE = re.compile(r'[\w가-힣][\w가-힣 ._-]{0,39}')


# ------------------------------------------------------------------ helpers
def today():
    return datetime.now(KST).date().isoformat()


def uid():
    return g.user['id']


def q(sql, args=()) -> Any:
    for attempt in (0, 1):
        try:
            cur = g.db.cursor()
            cur.execute(sql, args)
            return cur
        except (pymysql.err.OperationalError, pymysql.err.InterfaceError) as e:
            code = e.args[0] if e.args else None
            if attempt == 0 and code in LOST_CONNECTION:
                try:
                    g.db.close()
                except Exception:
                    pass
                g.db = connect()
                continue
            raise


def one(sql, args=()) -> Any:
    return q(sql, args).fetchone()


def many(sql, args=()) -> Any:
    return q(sql, args).fetchall()


def ex(sql, args=()) -> Any:
    cur = q(sql, args)
    return cur.rowcount, cur.lastrowid


def commit():
    g.db.commit()


def rollback():
    try:
        g.db.rollback()
    except Exception:
        pass


def reload_user():
    g.user = one('SELECT * FROM users WHERE id=%s', (uid(),))


def user_code(user_id):
    return hashlib.sha256(f'{app.secret_key}|{user_id}'.encode()).hexdigest()[:10]


def level_of(value, default=3):
    try:
        return max(1, min(5, int(value)))
    except (TypeError, ValueError):
        return default


def minutes_of(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 10 <= n <= 60 else None


def _clip(value, n):
    return (value or '').strip()[:n]


def can_access(mid):
    row = one('SELECT * FROM meanings WHERE id=%s', (mid,))
    if not row:
        return None
    if row['owner_id'] == 0 or row['owner_id'] == uid():
        return row
    if one('SELECT 1 ok FROM book_items bi JOIN books b ON b.id=bi.book_id WHERE bi.meaning_id=%s AND b.user_id=%s', (mid, uid())):
        return row
    return None


def library_rows():
    return many('''SELECT m.*, p.due, p.s, p.last, p.failures FROM meanings m
        LEFT JOIN progress p ON p.meaning_id=m.id AND p.user_id=%s
        WHERE m.owner_id=0 OR m.owner_id=%s
        OR m.id IN (SELECT bi.meaning_id FROM book_items bi JOIN books b ON b.id=bi.book_id WHERE b.user_id=%s)
        ORDER BY m.category, m.word''', (uid(), uid(), uid()))


def recent_history(limit=40):
    return many("SELECT g, seconds FROM logs WHERE user_id=%s AND kind IN ('study','relearn') ORDER BY id DESC LIMIT %s", (uid(), limit))


def get_plan():
    d = today()
    row = one('SELECT items FROM plans WHERE user_id=%s AND day=%s', (uid(), d))
    if row:
        try:
            plan = json.loads(row['items'])
            if isinstance(plan, dict) and isinstance(plan.get('items'), list):
                plan.setdefault('previewed', [])
                return plan
        except ValueError:
            pass
    plan = build_plan(library_rows(), g.user['minutes'], g.user['level'] or 3, recent_history(), time.time())
    save_plan(plan)
    return plan


def save_plan(plan):
    q('INSERT INTO plans(user_id,day,items) VALUES(%s,%s,%s) ON DUPLICATE KEY UPDATE items=VALUES(items)',
      (uid(), today(), json.dumps(plan, ensure_ascii=False)))
    commit()


def reset_plan():
    ex('DELETE FROM plans WHERE user_id=%s AND day=%s', (uid(), today()))
    commit()


def done_today():
    rows = many("SELECT DISTINCT meaning_id FROM logs WHERE user_id=%s AND day=%s AND kind IN ('study','relearn')", (uid(), today()))
    return {r['meaning_id'] for r in rows}


def log_history_for(mid):
    return [r['seconds'] for r in many(
        '''SELECT l.seconds FROM logs l JOIN meanings m ON m.id=l.meaning_id
           WHERE l.user_id=%s AND l.g>=3 AND m.level=(SELECT level FROM meanings WHERE id=%s)
           ORDER BY l.id DESC LIMIT 30''', (uid(), mid))]


def rate_study(mid, kind, grade, seconds, now=None):
    """Record one study/relearn rating atomically. Returns False if already rated."""
    now = time.time() if now is None else now
    day = today()
    p = one('SELECT * FROM progress WHERE user_id=%s AND meaning_id=%s FOR UPDATE', (uid(), mid))
    if one('SELECT id FROM logs WHERE user_id=%s AND meaning_id=%s AND kind=%s AND day=%s', (uid(), mid, kind, day)):
        rollback()
        return False
    hist = log_history_for(mid)
    nd, ns, base, k, iv = review(p['d'] if p else None, p['s'] if p else None,
                                 max(0, (now - p['last']) / 86400) if p else 0,
                                 grade, seconds, hist, bool(g.user['adaptive']))
    prev = {key: p[key] for key in ('d', 's', 'last', 'due', 'failures')} if p else None
    # A successful relearning session clears the weak-word counter; a lapse adds one.
    failures = 0 if (kind == 'relearn' and grade >= 3) else (p['failures'] if p else 0) + int(grade == 1)
    q('''INSERT INTO progress(user_id,meaning_id,d,s,last,due,failures) VALUES(%s,%s,%s,%s,%s,%s,%s)
         ON DUPLICATE KEY UPDATE d=VALUES(d), s=VALUES(s), last=VALUES(last), due=VALUES(due), failures=VALUES(failures)''',
      (uid(), mid, nd, ns, now, now + iv * 86400, failures))
    q('''INSERT INTO logs(user_id,meaning_id,kind,g,seconds,base_days,factor,scheduled_days,created,day,previous)
         VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
      (uid(), mid, kind, grade, seconds, base, k, iv, now, day, json.dumps(prev) if prev else None))
    commit()
    return True


# ------------------------------------------------------------------ guard
@app.before_request
def guard():
    g.db = connect()
    session.permanent = True
    session.setdefault('csrf', secrets.token_hex(24))
    if request.method == 'POST':
        tok = request.form.get('csrf', '') or request.headers.get('X-CSRF-Token', '')
        if not secrets.compare_digest(tok, session['csrf']):
            abort(400)
    g.user = None
    if session.get('uid'):
        g.user = one('SELECT * FROM users WHERE id=%s', (session['uid'],))
        if not g.user:
            session.clear()
            session['csrf'] = secrets.token_hex(24)
    ep = request.endpoint
    if ep in ('auth', 'static', 'health', 'route_manifest'):
        return
    if not g.user:
        return redirect(url_for('auth'))
    if g.user['level'] is None and ep not in ('logout', 'diagnosis'):
        return redirect(url_for('diagnosis'))


@app.teardown_request
def teardown(_exc):
    db = g.pop('db', None)
    if db is not None:
        database.release(db)


@app.after_request
def security_headers(resp):
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Referrer-Policy'] = 'same-origin'
    resp.headers['Content-Security-Policy'] = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                               "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                               "object-src 'none'; base-uri 'self'; form-action 'self'")
    if g.get('user') is not None:
        resp.headers['Cache-Control'] = 'no-store'
    if HTTPS:
        resp.headers['Strict-Transport-Security'] = 'max-age=15552000'
    return resp


def _error(code, message):
    return render_template('error.html', code=code, message=message), code


@app.errorhandler(400)
def e400(_e):
    return _error(400, '요청 형식이 올바르지 않습니다.')


@app.errorhandler(403)
def e403(_e):
    return _error(403, '접근 권한이 없습니다.')


@app.errorhandler(404)
def e404(_e):
    return _error(404, '페이지 또는 항목을 찾을 수 없습니다.')


@app.errorhandler(409)
def e409(_e):
    return _error(409, '다른 기기에서 먼저 변경되었습니다. 새로고침 후 다시 시도하세요.')


@app.errorhandler(413)
def e413(_e):
    return _error(413, '업로드 파일이 너무 큽니다(최대 2MB).')


@app.errorhandler(429)
def e429(_e):
    return _error(429, '요청이 너무 많습니다. 잠시 후 다시 시도하세요.')


@app.errorhandler(500)
def e500(_e):
    rollback()
    return _error(500, '서버에서 오류가 발생했습니다.')


@app.get('/health')
def health():
    return {'ok': True}


@app.get('/manus-routes.json')
def route_manifest():
    return ROUTE_MANIFEST


# ------------------------------------------------------------------ auth
def attempt_keys(name):
    ip = request.remote_addr or '?'
    name_key = hashlib.sha256(f'{name.casefold()}|{ip}'.encode()).hexdigest()[:64]
    ip_key = hashlib.sha256(f'ip|{ip}'.encode()).hexdigest()[:64]
    return name_key, ip_key


def failures_recent(key, window=900):
    row = one('SELECT COUNT(*) n FROM login_attempts WHERE k=%s AND at>%s', (key, time.time() - window))
    return row['n']


def record_failure(keys):
    now = time.time()
    for k in keys:
        q('INSERT INTO login_attempts(k,at) VALUES(%s,%s)', (k, now))
    commit()


def clear_failures(keys):
    for k in keys:
        q('DELETE FROM login_attempts WHERE k=%s', (k,))
    commit()


@app.route('/auth', methods=['GET', 'POST'])
def auth():
    if g.user:
        return redirect(url_for('home'))
    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()
        pw = request.form.get('password') or ''
        mode = request.form.get('mode')
        if not NAME_RE.fullmatch(name) or not 8 <= len(pw) <= 128:
            flash('사용자 이름은 1~40자(한글, 영문, 숫자, . _ - 공백)이고 비밀번호는 8~128자입니다.')
            return redirect(url_for('auth'))
        keys = attempt_keys(name)
        if failures_recent(keys[0]) >= 8 or failures_recent(keys[1]) >= 20:
            abort(429)
        if mode == 'register':
            minutes = minutes_of(request.form.get('minutes')) or 30
            try:
                cur = ex('INSERT INTO users(name,password,minutes,created) VALUES(%s,%s,%s,%s)',
                         (name, generate_password_hash(pw), minutes, time.time()))
                commit()
                ident = cur[1]
            except pymysql.err.IntegrityError:
                rollback()
                flash('사용자 이름을 확인하세요.')
                return redirect(url_for('auth'))
        else:
            row = one('SELECT * FROM users WHERE name=%s', (name,))
            if row is None:
                check_password_hash(DUMMY_HASH, pw)
                valid = False
            else:
                valid = check_password_hash(row['password'], pw)
            if not valid:
                record_failure(keys)
                flash('로그인 정보가 올바르지 않습니다.')
                return redirect(url_for('auth'))
            ident = row['id']
        clear_failures(keys)
        session.clear()
        session['uid'] = ident
        session['csrf'] = secrets.token_hex(24)
        return redirect(url_for('home'))
    if random.random() < .2:  # occasional cleanup of old attempts
        ex('DELETE FROM login_attempts WHERE at<%s', (time.time() - 86400,))
        commit()
    return render_template('auth.html')


@app.post('/logout')
def logout():
    session.clear()
    return redirect(url_for('auth'))


# ------------------------------------------------------------------ diagnosis
def diag_state():
    st = None
    if g.user['diag']:
        try:
            st = json.loads(g.user['diag'])
        except ValueError:
            st = None
    if not st:
        st = {'start': time.time(), 'domains': {k: {'level': 3, 'n': 0, 'correct': 0} for k in DOMAIN_KEYS},
              'asked': [], 'counts': {k: 0 for k in DOMAIN_KEYS}, 'cur': None, 'qstart': 0}
    st.setdefault('counts', {k: 0 for k in DOMAIN_KEYS})
    return st


def save_diag(st):
    q('UPDATE users SET diag=%s WHERE id=%s', (json.dumps(st, ensure_ascii=False), uid()))
    commit()
    reload_user()


def _pick(sql, args, asked):
    rows = many(sql, args)
    random.shuffle(rows)
    for r in rows:
        if r['id'] not in asked:
            return r
    return None


def _word_question(kind, level, asked):
    lo, hi = max(1, level - 1), min(5, level + 1)
    row = _pick('SELECT * FROM meanings WHERE owner_id=0 AND kind=%s AND level BETWEEN %s AND %s ORDER BY RAND() LIMIT 80', (kind, lo, hi), asked)
    if row is None:
        return None
    distract = many('SELECT * FROM meanings WHERE owner_id=0 AND kind=%s AND id<>%s AND pos=%s AND meaning<>%s ORDER BY RAND() LIMIT 40', (kind, row['id'], row['pos'], row['meaning']))
    if len(distract) < 3:
        distract = many('SELECT * FROM meanings WHERE owner_id=0 AND kind=%s AND id<>%s AND meaning<>%s ORDER BY RAND() LIMIT 40', (kind, row['id'], row['meaning']))
    texts, opts = {row['meaning']}, [row]
    for d in distract:
        if len(opts) >= 4:
            break
        if d['meaning'] in texts:
            continue
        texts.add(d['meaning'])
        opts.append(d)
    if len(opts) < 4:
        return None
    random.shuffle(opts)
    ids = [o['id'] for o in opts]
    return {'domain': 'vocab' if kind == 'word' else 'idiom', 'type': 'meaning', 'mid': row['id'],
            'opts': ids, 'answer': ids.index(row['id'])}


def _polysemy_question(level, asked):
    words = many('SELECT word FROM meanings WHERE owner_id=0 AND kind=%s GROUP BY word HAVING COUNT(*)>=2 LIMIT 250', ('word',))
    random.shuffle(words)
    for c in words:
        senses = many('SELECT * FROM meanings WHERE owner_id=0 AND kind=%s AND word=%s ORDER BY id', ('word', c['word']))
        target = next((s for s in senses if s['id'] not in asked and abs(s['level'] - level) <= 2), None)
        if target is None:
            continue
        opts, texts = list(senses), {s['meaning'] for s in senses}
        if len(opts) < 4:
            extra = many('SELECT * FROM meanings WHERE owner_id=0 AND kind=%s AND word<>%s AND pos=%s AND meaning NOT IN (SELECT meaning FROM meanings WHERE word=%s AND owner_id=0) ORDER BY RAND() LIMIT 12',
                         ('word', c['word'], target['pos'], c['word']))
            for e in extra:
                if len(opts) >= 4:
                    break
                if e['meaning'] in texts:
                    continue
                texts.add(e['meaning'])
                opts.append(e)
        if len(opts) < 3:
            continue
        random.shuffle(opts)
        ids = [o['id'] for o in opts]
        return {'domain': 'polysemy', 'type': 'sense', 'mid': target['id'], 'opts': ids, 'answer': ids.index(target['id'])}
    return None


def _context_question(level, asked):
    lo, hi = max(1, level - 1), min(5, level + 1)
    row = _pick('SELECT * FROM meanings WHERE owner_id=0 AND kind=%s AND example<>"" AND level BETWEEN %s AND %s ORDER BY RAND() LIMIT 80', ('word', lo, hi), asked)
    if row is None:
        return None
    words = [row['word']]
    for sql, args in (('SELECT DISTINCT word FROM meanings WHERE owner_id=0 AND kind=%s AND word<>%s AND pos=%s AND category=%s ORDER BY RAND() LIMIT 20',
                       ('word', row['word'], row['pos'], row['category'])),
                      ('SELECT DISTINCT word FROM meanings WHERE owner_id=0 AND kind=%s AND word<>%s AND pos=%s ORDER BY RAND() LIMIT 20',
                       ('word', row['word'], row['pos']))):
        if len(words) >= 4:
            break
        for c in many(sql, args):
            if len(words) >= 4:
                break
            if c['word'] not in words:
                words.append(c['word'])
    if len(words) < 4:
        return None
    random.shuffle(words)
    return {'domain': 'context', 'type': 'word', 'mid': row['id'], 'opts': words, 'answer': words.index(row['word'])}


def _mutations(word):
    out = []
    n = len(word)
    for i in range(1, n - 1):
        v = list(word)
        v[i], v[i + 1] = v[i + 1], v[i]
        out.append(''.join(v))
    for i in range(1, n):
        out.append(word[:i] + word[i + 1:])
        if n >= 4:
            out.append(word[:i] + word[i] + word[i:])
    seen, res = {word}, []
    for v in out:
        if v not in seen and v.isalpha() and len(v) >= 3:
            seen.add(v)
            res.append(v)
    return res


def _spelling_question(level, asked):
    lo, hi = max(1, level - 1), min(5, level + 1)
    rows = many("SELECT * FROM meanings WHERE owner_id=0 AND kind='word' AND confusable_group<>'' AND level BETWEEN %s AND %s ORDER BY RAND() LIMIT 150", (lo, hi))
    random.shuffle(rows)
    for row in rows:
        if row['id'] in asked:
            continue
        muts = [m for m in _mutations(row['word'])
                if not one('SELECT 1 ok FROM meanings WHERE owner_id=0 AND word=%s', (m,))]
        if not muts:
            continue
        opts = [row['word']]
        group = many("SELECT word, meaning FROM meanings WHERE owner_id=0 AND kind='word' AND confusable_group=%s AND word<>%s", (row['confusable_group'], row['word']))
        random.shuffle(group)
        for g_ in group:
            if len(opts) < 2 and g_['word'] not in opts:
                opts.append(g_['word'])
        for m in muts:
            if len(opts) >= 4:
                break
            if m not in opts:
                opts.append(m)
        if len(opts) < 4:
            continue
        random.shuffle(opts)
        return {'domain': 'spelling', 'type': 'spelling', 'mid': row['id'], 'opts': opts, 'answer': opts.index(row['word'])}
    return None


def _next_question(st):
    builders = {'vocab': lambda L: _word_question('word', L, st['asked']),
                'idiom': lambda L: _word_question('idiom', L, st['asked']),
                'polysemy': lambda L: _polysemy_question(L, st['asked']),
                'context': lambda L: _context_question(L, st['asked']),
                'spelling': lambda L: _spelling_question(L, st['asked'])}
    for _ in range(2 * len(DOMAIN_KEYS)):
        open_ = [k for k in DOMAIN_KEYS if st['counts'].get(k, 0) < QUESTIONS_PER_DOMAIN]
        if not open_:
            return None
        k = open_[len(st['asked']) % len(open_)]
        try:
            qq = builders[k](st['domains'][k]['level'])
        except Exception:
            qq = None
        if qq:
            st['cur'] = qq
            st['qstart'] = time.time()
            return qq
        st['counts'][k] = QUESTIONS_PER_DOMAIN  # domain pool exhausted: skip it
    return None


def _apply_answer(st, ans):
    cur = st['cur']
    correct = ans == cur['answer']
    dom = st['domains'][cur['domain']]
    dom['n'] += 1
    dom['correct'] += int(correct)
    dom['level'] = next_level(dom['level'], correct)
    st['asked'].append(cur['mid'])
    st['counts'][cur['domain']] = st['counts'].get(cur['domain'], 0) + 1
    st['cur'] = None


def _finish_diag(st):
    levels = {k: level_of(st['domains'][k]['level']) for k in DOMAIN_KEYS}
    overall = level_of(round(sum(levels.values()) / len(DOMAINS)))
    q('UPDATE users SET level=%s, levels=%s, diag=NULL WHERE id=%s', (overall, json.dumps(levels), uid()))
    commit()
    reload_user()
    return render_template('diagnosis_result.html', levels=levels, overall=overall, labels=DOMAIN_LABEL)


def _diag_page():
    st = diag_state()
    now = time.time()
    if now - st['start'] >= TOTAL_SECONDS:
        return _finish_diag(st)
    while True:
        if sum(st['counts'].values()) >= QUESTIONS_PER_DOMAIN * len(DOMAINS):
            save_diag(st)
            return _finish_diag(st)
        if st['cur'] is None:
            if not _next_question(st):
                save_diag(st)
                return _finish_diag(st)
        elif now > st['qstart'] + QUESTION_SECONDS:
            _apply_answer(st, -1)
            continue
        break
    save_diag(st)
    cur = st['cur']
    if cur['type'] in ('meaning', 'sense'):
        rows = {r['id']: r for r in many('SELECT id,meaning FROM meanings WHERE id IN (' + ','.join(['%s'] * len(cur['opts'])) + ')', tuple(cur['opts']))}
        # value is the option position (the answer is compared by position)
        opts = [{'value': idx, 'label': rows[i]['meaning'] if i in rows else ''} for idx, i in enumerate(cur['opts'])]
    else:
        opts = [{'value': i, 'label': t} for i, t in enumerate(cur['opts'])]
    word = one('SELECT * FROM meanings WHERE id=%s', (cur['mid'],))
    prompt = dict(word)
    if cur['type'] == 'sense':
        prompt['sentence'] = highlight_sentence(word['example'], word['word'])
    elif cur['type'] in ('word', 'spelling'):
        prompt['sentence'] = blank_sentence(word['example'], word['word'])
    return render_template('diagnosis.html', cur=cur, word=word, prompt=prompt, opts=opts,
                           labels=DOMAIN_LABEL, done_count=sum(st['counts'].values()),
                           total_q=QUESTIONS_PER_DOMAIN * len(DOMAINS),
                           remaining_q=max(0, QUESTION_SECONDS - (now - st['qstart'])),
                           remaining_total=max(0, TOTAL_SECONDS - (now - st['start'])),
                           limit=QUESTION_SECONDS)


def highlight_sentence(sentence, word):
    if not sentence:
        return sentence
    stem = re.escape(word[:max(3, len(word) - 2)])
    m = re.search(r'\b' + stem + r'\w*', sentence, re.I)
    if not m:
        return sentence
    return f"{sentence[:m.start()]}<mark>{sentence[m.start():m.end()]}</mark>{sentence[m.end():]}"


def blank_sentence(sentence, word):
    if not sentence:
        return sentence
    stem = re.escape(word[:max(3, len(word) - 2)])
    m = re.search(r'\b' + stem + r'\w*', sentence, re.I)
    if not m:
        return sentence + ' ____'
    return f"{sentence[:m.start()]}<b>____</b>{sentence[m.end():]}"


@app.route('/diagnosis', methods=['GET', 'POST'])
def diagnosis():
    if g.user['level'] is not None:
        return redirect(url_for('home'))
    st = diag_state()
    if request.method == 'POST':
        cur = st.get('cur')
        mid = request.form.get('mid', type=int)
        ans = request.form.get('ans', type=int)
        if not cur or cur.get('mid') != mid or ans is None:
            abort(400)
        if ans not in (-1, 0, 1, 2, 3) and ans != cur['answer']:
            abort(400)
        if time.time() > st['qstart'] + QUESTION_SECONDS:
            ans = -1
        _apply_answer(st, ans)
        save_diag(st)
    return _diag_page()


# ------------------------------------------------------------------ home
@app.get('/')
def home():
    plan = get_plan()
    done = done_today()
    counts = {t: sum(1 for i in plan['items'] if i['type'] == t) for t in ('복습', '재학습', '신규')}
    history = many("SELECT day, count(*) n, avg(CASE WHEN g>=3 THEN 1.0 ELSE 0 END) accuracy FROM logs WHERE user_id=%s AND kind IN ('study','relearn') GROUP BY day ORDER BY day DESC LIMIT 14", (uid(),))
    stats = one('SELECT (SELECT COUNT(*) FROM progress WHERE user_id=%s) learned, (SELECT COUNT(*) FROM progress WHERE user_id=%s AND failures>=2) weak', (uid(), uid()))
    nxt = one('SELECT MIN(due) d FROM progress WHERE user_id=%s', (uid(),))['d']
    levels = json.loads(g.user['levels']) if g.user['levels'] else {}
    return render_template('home.html', plan=plan, counts=counts, done=len(done), total=len(plan['items']),
                           history=history, stats=stats, nxt=nxt, now=time.time(), labels=DOMAIN_LABEL,
                           domain_keys=DOMAIN_KEYS, levels=levels)


@app.post('/settings')
def settings():
    minutes = minutes_of(request.form.get('minutes'))
    if minutes is None:
        abort(400)
    adaptive = 1 if 'adaptive' in request.form else 0
    q('UPDATE users SET minutes=%s, adaptive=%s WHERE id=%s', (minutes, adaptive, uid()))
    commit()
    reset_plan()
    reload_user()
    flash('설정을 저장했습니다.')
    return redirect(url_for('home'))


# ------------------------------------------------------------------ learn
@app.get('/learn')
def learn():
    plan = get_plan()
    done = done_today()
    mid = request.args.get('id', type=int)
    pending = [i for i in plan['items'] if i['id'] not in done]
    if mid is None:
        if not pending:
            flash('오늘의 학습을 마쳤습니다.')
            return redirect(url_for('home'))
        mid = pending[0]['id']
    item = next((i for i in plan['items'] if i['id'] == mid), None)
    if item is None:
        abort(404)
    word = can_access(mid)
    if not word:
        abort(404)
    if item['type'] == '신규' and item.get('bundle') not in plan['previewed']:
        bundle = [i for i in plan['items'] if i.get('bundle') == item['bundle']]
        words = [can_access(i['id']) for i in bundle]
        words = [w for w in words if w]
        return render_template('bundle.html', words=words, bundle=item['bundle'],
                               done_count=len(done), total=len(plan['items']))
    related = many('SELECT * FROM meanings WHERE owner_id=0 AND id<>%s AND (word=%s OR (synonym_group<>"" AND synonym_group=%s)) ORDER BY id LIMIT 5',
                   (mid, word['word'], word['synonym_group'] or '~'))
    conf = many('SELECT * FROM confusables WHERE grp=%s', (word['confusable_group'],)) if word['confusable_group'] else []
    similar = []
    if word['kind'] == 'word':
        cands = many("SELECT DISTINCT word FROM meanings WHERE owner_id=0 AND kind='word'")
        similar = sorted({c['word'] for c in cands if c['word'] != word['word'] and similarity(c['word'], word['word']) >= .6})[:5]
    prog = one('SELECT * FROM progress WHERE user_id=%s AND meaning_id=%s', (uid(), mid))
    ids = [i['id'] for i in plan['items']]
    idx = ids.index(mid)
    prev_id = ids[idx - 1] if idx > 0 else None
    return render_template('learn.html', word=word, item=item, prog=prog, similar=similar, related=related,
                           conf=conf, prev_id=prev_id, done_count=len(done), total=len(plan['items']),
                           pos_label=POS_LABEL)


@app.post('/bundle/<int:no>/start')
def bundle_start(no):
    plan = get_plan()
    if not any(i.get('bundle') == no for i in plan['items']):
        abort(404)
    if no not in plan['previewed']:
        plan['previewed'].append(no)
        save_plan(plan)
    return redirect(url_for('learn'))


@app.post('/learn/<int:mid>')
def rate(mid):
    plan = get_plan()
    item = next((i for i in plan['items'] if i['id'] == mid), None)
    if item is None or not can_access(mid):
        abort(404)
    grade = request.form.get('grade', type=int)
    seconds = request.form.get('seconds', type=float)
    if grade not in (1, 2, 3, 4) or seconds is None or not math.isfinite(seconds) or not 0 <= seconds <= 86400:
        abort(400)
    kind = 'relearn' if item['type'] == '재학습' else 'study'
    try:
        ok = rate_study(mid, kind, grade, seconds)
    except pymysql.err.IntegrityError:
        rollback()
        ok = False
    if not ok:
        flash('이미 평가된 단어입니다. 기록 화면에서 평가를 수정할 수 있습니다.')
    return redirect(url_for('learn'))


@app.route('/log/<int:lid>/edit', methods=['GET', 'POST'])
def edit_log(lid):
    log = one('SELECT * FROM logs WHERE id=%s AND user_id=%s', (lid, uid()))
    if not log or log['kind'] not in ('study', 'relearn'):
        abort(404)
    word = can_access(log['meaning_id'])
    if not word:
        abort(404)
    if one('SELECT id FROM logs WHERE user_id=%s AND meaning_id=%s AND id>%s LIMIT 1', (uid(), log['meaning_id'], log['id'])):
        flash('이후 평가 기록이 있어 수정할 수 없습니다.')
        return redirect(url_for('word', mid=log['meaning_id']))
    if request.method == 'GET':
        return render_template('edit_log.html', log=log, word=word)
    grade = request.form.get('grade', type=int)
    if grade not in (1, 2, 3, 4):
        abort(400)
    prev = json.loads(log['previous']) if log['previous'] else None
    t = max(0, (log['created'] - prev['last']) / 86400) if prev else 0
    hist = log_history_for(log['meaning_id'])
    nd, ns, base, k, iv = review(prev['d'] if prev else None, prev['s'] if prev else None, t, grade,
                                 log['seconds'], hist, bool(g.user['adaptive']))
    failures = (prev['failures'] if prev else 0) + int(grade == 1)
    q('UPDATE logs SET g=%s, base_days=%s, factor=%s, scheduled_days=%s, edited=1 WHERE id=%s', (grade, base, k, iv, lid))
    q('''INSERT INTO progress(user_id,meaning_id,d,s,last,due,failures) VALUES(%s,%s,%s,%s,%s,%s,%s)
         ON DUPLICATE KEY UPDATE d=VALUES(d), s=VALUES(s), last=VALUES(last), due=VALUES(due), failures=VALUES(failures)''',
      (uid(), log['meaning_id'], nd, ns, log['created'], log['created'] + iv * 86400, failures))
    commit()
    flash('평가를 수정했습니다.')
    return redirect(url_for('history', day=log['day']))


# ------------------------------------------------------------------ history / word
@app.get('/history')
def history():
    days = many("SELECT day, count(*) n, sum(g>=3) ok, sum(edited) ed FROM logs WHERE user_id=%s AND kind IN ('study','relearn') GROUP BY day ORDER BY day DESC LIMIT 30", (uid(),))
    tests = many('SELECT day, count(*) n, sum(correct) ok FROM tests WHERE user_id=%s GROUP BY day ORDER BY day DESC LIMIT 30', (uid(),))
    day = request.args.get('day')
    if day and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        abort(400)
    logs = []
    if day:
        logs = many('SELECT l.*, m.word, m.meaning FROM logs l JOIN meanings m ON m.id=l.meaning_id WHERE l.user_id=%s AND l.day=%s ORDER BY l.id', (uid(), day))
        last = {r['meaning_id']: r['id'] for r in many('SELECT meaning_id, MAX(id) id FROM logs WHERE user_id=%s GROUP BY meaning_id', (uid(),))}
        for r in logs:
            r['editable'] = last.get(r['meaning_id']) == r['id']
            r['grade_label'] = GRADE_LABEL[r['g']]
    return render_template('history.html', days=days, tests=tests, day=day, logs=logs, labels=GRADE_LABEL)


@app.get('/word/<int:mid>')
def word(mid):
    w = can_access(mid)
    if not w:
        abort(404)
    logs = many('SELECT * FROM logs WHERE user_id=%s AND meaning_id=%s ORDER BY id DESC', (uid(), mid))
    prog = one('SELECT * FROM progress WHERE user_id=%s AND meaning_id=%s', (uid(), mid))
    conf = many('SELECT * FROM confusables WHERE grp=%s', (w['confusable_group'],)) if w['confusable_group'] else []
    syn = many('SELECT * FROM meanings WHERE owner_id=0 AND synonym_group=%s AND id<>%s', (w['synonym_group'], mid)) if w['synonym_group'] else []
    senses = many('SELECT * FROM meanings WHERE owner_id=0 AND word=%s AND id<>%s', (w['word'], mid)) if w['kind'] == 'word' else []
    last = {r['meaning_id']: r['id'] for r in many('SELECT meaning_id, MAX(id) id FROM logs WHERE user_id=%s GROUP BY meaning_id', (uid(),))}
    for r in logs:
        r['editable'] = last.get(r['meaning_id']) == r['id']
    return render_template('word.html', w=w, logs=logs, prog=prog, conf=conf, syn=syn, senses=senses,
                           labels=GRADE_LABEL, pos=POS_LABEL.get(w['pos'], w['pos']), now=time.time())


# ------------------------------------------------------------------ books
def own_book(bid):
    row = one('SELECT * FROM books WHERE id=%s AND user_id=%s', (bid, uid()))
    if not row:
        abort(404)
    return row


def _row_values(r):
    w = (r.get('word') or '').strip().casefold()
    m = (r.get('meaning') or '').strip()
    if not w or not m or len(w) > 150 or len(m) > 500:
        raise ValueError('word/meaning')
    pos = (r.get('pos') or '').strip()[:8]
    if pos and pos not in POS_LIST:
        raise ValueError('pos')
    example = (r.get('example') or '').strip()[:500]
    translation = (r.get('translation') or '').strip()[:500]
    category = (r.get('category') or '').strip()[:80] or '기타'
    lvl = level_of(r.get('level'))
    return w, m, pos, example, translation, category, lvl


def _store_rows(rows):
    for w, m, pos, example, translation, category, lvl in rows:
        if one('SELECT id FROM meanings WHERE owner_id=0 AND word=%s AND meaning=%s', (w, m)):
            continue
        if one('SELECT id FROM meanings WHERE owner_id=%s AND word=%s AND meaning=%s', (uid(), w, m)):
            continue
        q('INSERT INTO meanings(owner_id,word,meaning,pos,example,translation,category,level,kind) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
          (uid(), w, m, pos, example, translation, category, lvl, 'word'))


def _link_to_book(bid, rows):
    for w, m, *_ in rows:
        row = one('SELECT id FROM meanings WHERE owner_id=0 AND word=%s AND meaning=%s', (w, m)) or \
            one('SELECT id FROM meanings WHERE owner_id=%s AND word=%s AND meaning=%s', (uid(), w, m))
        if row:
            q('INSERT IGNORE INTO book_items(book_id,meaning_id) VALUES(%s,%s)', (bid, row['id']))


@app.route('/books', methods=['GET', 'POST'])
def books():
    if request.method == 'POST':
        name = _clip(request.form.get('name'), 80)
        if name:
            ex('INSERT INTO books(user_id,name,created) VALUES(%s,%s,%s)', (uid(), name, time.time()))
            commit()
            flash('단어장을 만들었습니다.')
        return redirect(url_for('books'))
    bl = many('SELECT * FROM books WHERE user_id=%s ORDER BY id', (uid(),))
    items = {}
    if bl:
        rows = many('SELECT bi.book_id, m.* FROM book_items bi JOIN books b ON b.id=bi.book_id JOIN meanings m ON m.id=bi.meaning_id WHERE b.user_id=%s ORDER BY m.word, m.meaning', (uid(),))
        for r in rows:
            items.setdefault(r['book_id'], []).append(r)
    own = many('SELECT * FROM meanings WHERE owner_id=%s ORDER BY id DESC', (uid(),))
    return render_template('books.html', books=bl, items=items, own=own, categories=CATEGORIES,
                           pos_list=POS_LIST, pos_label=POS_LABEL)


@app.post('/books/<int:bid>/rename')
def book_rename(bid):
    own_book(bid)
    name = _clip(request.form.get('name'), 80)
    if not name:
        abort(400)
    q('UPDATE books SET name=%s WHERE id=%s', (name, bid))
    commit()
    flash('단어장 이름을 바꿨습니다.')
    return redirect(url_for('books'))


@app.post('/books/<int:bid>/delete')
def book_delete(bid):
    own_book(bid)
    q('DELETE FROM books WHERE id=%s', (bid,))
    commit()
    reset_plan()
    flash('단어장을 삭제했습니다.')
    return redirect(url_for('books'))


@app.post('/books/<int:bid>/remove/<int:mid>')
def book_remove(bid, mid):
    own_book(bid)
    ex('DELETE FROM book_items WHERE book_id=%s AND meaning_id=%s', (bid, mid))
    commit()
    reset_plan()
    flash('단어를 단어장에서 제거했습니다.')
    return redirect(url_for('books'))


@app.post('/books/<int:bid>/add')
def book_add(bid):
    own_book(bid)
    try:
        values = _row_values(request.form)
    except ValueError:
        flash('단어와 뜻을 확인하세요.')
        return redirect(url_for('books'))
    _store_rows([values])
    _link_to_book(bid, [values])
    commit()
    reset_plan()
    flash('단어를 추가했습니다.')
    return redirect(url_for('books'))


@app.post('/books/<int:bid>/import')
def book_import(bid):
    own_book(bid)
    f = request.files.get('csv')
    try:
        if f is None or not f.filename:
            raise ValueError('file')
        raw = f.read()
        if len(raw) > 1024 * 1024:
            raise ValueError('size')
        text = raw.decode('utf-8-sig')
        rows = list(csv.DictReader(io.StringIO(text)))
        if len(rows) > 1000:
            raise ValueError('count')
        values = [_row_values(r) for r in rows]
    except (ValueError, UnicodeError, csv.Error):
        flash('CSV 형식 또는 입력값을 확인하세요.')
        return redirect(url_for('books'))
    if not values:
        flash('CSV 파일이 비어 있습니다.')
        return redirect(url_for('books'))
    _store_rows(values)
    _link_to_book(bid, values)
    commit()
    reset_plan()
    flash(f'{len(values)}개 항목을 추가했습니다.')
    return redirect(url_for('books'))


def own_word(mid):
    row = one('SELECT * FROM meanings WHERE id=%s AND owner_id=%s', (mid, uid()))
    if not row:
        abort(404)
    return row


@app.route('/words/<int:mid>/edit', methods=['GET', 'POST'])
def word_edit(mid):
    w = own_word(mid)
    if request.method == 'GET':
        return render_template('word_edit.html', w=w, categories=CATEGORIES, pos_list=POS_LIST, pos_label=POS_LABEL)
    try:
        values = _row_values(request.form)
    except ValueError:
        flash('입력값을 확인하세요.')
        return redirect(url_for('word_edit', mid=mid))
    try:
        q('UPDATE meanings SET word=%s, meaning=%s, pos=%s, example=%s, translation=%s, category=%s, level=%s WHERE id=%s', (*values, mid))
        commit()
    except pymysql.err.IntegrityError:
        rollback()
        flash('같은 단어와 뜻이 이미 있습니다.')
        return redirect(url_for('word_edit', mid=mid))
    reset_plan()
    flash('단어를 수정했습니다.')
    return redirect(url_for('books'))


@app.post('/words/<int:mid>/delete')
def word_delete(mid):
    own_word(mid)
    ex('DELETE FROM book_items WHERE meaning_id=%s', (mid,))
    ex('DELETE FROM progress WHERE meaning_id=%s', (mid,))
    ex('DELETE FROM logs WHERE meaning_id=%s', (mid,))
    ex('DELETE FROM tests WHERE meaning_id=%s', (mid,))
    ex('DELETE FROM meanings WHERE id=%s', (mid,))
    commit()
    reset_plan()
    flash('단어를 삭제했습니다.')
    return redirect(url_for('books'))


# ------------------------------------------------------------------ weak words
@app.get('/weak')
def weak():
    rows = many('SELECT m.*, p.failures, p.due FROM meanings m JOIN progress p ON p.meaning_id=m.id AND p.user_id=%s WHERE p.failures>=2 ORDER BY p.failures DESC, m.word LIMIT 100', (uid(),))
    plan = get_plan()
    in_plan = {i['id'] for i in plan['items']}
    return render_template('weak.html', rows=rows, in_plan=in_plan)


@app.post('/weak/start')
def weak_start():
    plan = get_plan()
    have = {i['id'] for i in plan['items']}
    ids = [r['meaning_id'] for r in many('SELECT meaning_id FROM progress WHERE user_id=%s AND failures>=2', (uid(),)) if r['meaning_id'] not in have][:10]
    for mid in ids:
        plan['items'].append({'id': mid, 'type': '재학습'})
    if ids:
        save_plan(plan)
        flash('재학습 항목을 오늘 계획에 추가했습니다.')
        return redirect(url_for('learn'))
    flash('추가할 취약 단어가 없습니다.')
    return redirect(url_for('weak'))


# ------------------------------------------------------------------ random retrieval test
def _norm(s):
    s = unicodedata.normalize('NFKC', s or '').lower()
    s = re.sub(r'[\(\[][^\)\]]*[\)\]]', '', s)
    return re.sub(r'[^0-9a-z가-힣]', '', s)


def answer_matches(given, meaning):
    given_parts = {_norm(p) for p in re.split(r'[,/·;]', given or '')}
    given_parts.discard('')
    if not given_parts:
        return False
    parts = {_norm(meaning)}
    parts.update(_norm(p) for p in re.split(r'[,/·;]', meaning or ''))
    parts.discard('')
    return bool(given_parts & parts)


@app.get('/test')
def test_start():
    rows = many('SELECT p.meaning_id id FROM progress p JOIN meanings m ON m.id=p.meaning_id WHERE p.user_id=%s AND (m.owner_id=0 OR m.owner_id=%s) ORDER BY RAND() LIMIT 12', (uid(), uid()))
    ids = [r['id'] for r in rows]
    if not ids:
        flash('인출 테스트에 사용할 학습 기록이 없습니다.')
        return redirect(url_for('home'))
    random.shuffle(ids)
    session['test'] = {'ids': ids, 'i': 0, 'ok': 0, 'start': time.time(), 'tok': secrets.token_hex(8)}
    return redirect(url_for('test_q'))


@app.get('/test/q')
def test_q():
    st = session.get('test')
    if not st:
        return redirect(url_for('test_start'))
    if st['i'] >= len(st['ids']):
        ok = st['ok']
        total = len(st['ids'])
        session.pop('test', None)
        return render_template('test_result.html', ok=ok, total=total)
    w = can_access(st['ids'][st['i']])
    if not w:
        abort(404)
    return render_template('test.html', w=w, n=st['i'] + 1, total=len(st['ids']), tok=st['tok'])


@app.post('/test/answer')
def test_answer():
    st = session.get('test')
    tok = request.form.get('tok', '')
    if not st or not secrets.compare_digest(tok, st['tok']) or st['i'] >= len(st['ids']):
        abort(400)
    given = (request.form.get('answer') or '').strip()
    if len(given) > 200:
        abort(400)
    secs = request.form.get('seconds', type=float)
    if secs is None or not math.isfinite(secs) or secs < 0:
        secs = 0
    secs = min(secs, 86400)
    w = can_access(st['ids'][st['i']])
    if not w:
        abort(404)
    ok = answer_matches(given, w['meaning'])
    q('INSERT INTO tests(user_id,meaning_id,correct,seconds,created,day) VALUES(%s,%s,%s,%s,%s,%s)',
      (uid(), w['id'], int(ok), secs, time.time(), today()))
    commit()
    st['ok'] += int(ok)
    st['i'] += 1
    st['tok'] = secrets.token_hex(8)
    session['test'] = st
    return render_template('test_feedback.html', w=w, ok=ok, given=given, n=st['i'], total=len(st['ids']))


# ------------------------------------------------------------------ export
def _csv_response(header, rows, filename):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(header)
    w.writerows(rows)
    return Response('\ufeff' + out.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"', 'Cache-Control': 'no-store'})


@app.get('/export/research.csv')
def export_research():
    rows = many('''SELECT l.*, m.word, m.meaning, m.pos, m.category, m.level FROM logs l JOIN meanings m ON m.id=l.meaning_id
        WHERE l.user_id=%s ORDER BY l.id''', (uid(),))
    code = user_code(uid())
    data = [[code, r['meaning_id'], r['word'], r['meaning'], r['pos'], r['category'], r['level'], r['kind'], r['g'],
             f"{r['seconds']:.3f}", f"{r['base_days']:.4f}", f"{r['factor']:.4f}", f"{r['scheduled_days']:.6f}",
             r['day'], datetime.fromtimestamp(r['created'], timezone.utc).isoformat(), r['edited']] for r in rows]
    return _csv_response(['user_code', 'meaning_id', 'word', 'meaning', 'pos', 'category', 'level', 'kind', 'grade',
                          'seconds', 'base_days', 'factor', 'scheduled_days', 'day', 'created_utc', 'edited'],
                         data, 'wordbank-research.csv')


@app.get('/export/tests.csv')
def export_tests():
    rows = many('SELECT t.*, m.word, m.meaning FROM tests t JOIN meanings m ON m.id=t.meaning_id WHERE t.user_id=%s ORDER BY t.id', (uid(),))
    code = user_code(uid())
    data = [[code, r['meaning_id'], r['word'], r['meaning'], r['correct'], f"{r['seconds']:.3f}", r['day'],
             datetime.fromtimestamp(r['created'], timezone.utc).isoformat()] for r in rows]
    return _csv_response(['user_code', 'meaning_id', 'word', 'meaning', 'correct', 'seconds', 'day', 'created_utc'],
                         data, 'wordbank-tests.csv')


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=int(os.getenv('PORT', '5000')))
