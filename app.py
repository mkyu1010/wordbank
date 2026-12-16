import csv,io,os,secrets,time
from pathlib import Path
from flask import Flask,render_template,request,redirect,url_for,session,flash,abort,g
from werkzeug.security import generate_password_hash,check_password_hash
from database import connect,init
from algorithms.review import review
from algorithms.similarity import similarity
from algorithms.mnemonic import recommend
from algorithms.diagnosis import next_level
app=Flask(__name__); app.config.update(MAX_CONTENT_LENGTH=2*1024*1024,SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax')
key=Path(__file__).parent/'data'/'.secret'
if not key.exists(): key.write_text(secrets.token_hex(32))
app.secret_key=os.environ.get('WORDBANK_SECRET',key.read_text()); init()
@app.before_request
def guard():
    g.db=connect(); session.setdefault('csrf',secrets.token_hex(24))
    if request.method=='POST' and not secrets.compare_digest(request.form.get('csrf',''),session['csrf']): abort(400)
    if request.endpoint not in ('auth','static') and not session.get('uid'): return redirect(url_for('auth'))
@app.teardown_request
def close(e):
    if hasattr(g,'db'): g.db.close()
def uid(): return session['uid']
@app.route('/auth',methods=['GET','POST'])
def auth():
    if request.method=='POST':
        name=request.form['name'].strip(); pw=request.form['password']
        if not 1<=len(name)<=40 or not 8<=len(pw)<=128: flash('이름 1~40자, 비밀번호 8~128자'); return redirect(url_for('auth'))
        if request.form.get('mode')=='register':
            try:
                cur=g.db.execute('INSERT INTO users(name,password) VALUES(?,?)',(name,generate_password_hash(pw))); g.db.commit(); user=cur.lastrowid
            except Exception: flash('가입 실패: 이름을 확인하세요.'); return redirect(url_for('auth'))
        else:
            row=g.db.execute('SELECT * FROM users WHERE name=?',(name,)).fetchone()
            if not row or not check_password_hash(row['password'],pw): flash('로그인 정보가 올바르지 않습니다.'); return redirect(url_for('auth'))
            user=row['id']
        session.clear(); session['uid']=user; return redirect(url_for('home'))
    return render_template('auth.html')
@app.post('/logout')
def logout(): session.clear(); return redirect(url_for('auth'))
@app.get('/')
def home():
    rows=g.db.execute('SELECT m.*,p.due,p.s,p.failures FROM meanings m LEFT JOIN progress p ON m.id=p.meaning_id AND p.user_id=? WHERE m.id IN (SELECT meaning_id FROM book_items JOIN books ON books.id=book_id WHERE user_id=?) OR m.starter=1 ORDER BY m.category,m.word',(uid(),uid())).fetchall()
    logs=g.db.execute('SELECT * FROM logs WHERE user_id=? ORDER BY id DESC LIMIT 30',(uid(),)).fetchall()
    books=g.db.execute('SELECT * FROM books WHERE user_id=?',(uid(),)).fetchall(); user=g.db.execute('SELECT * FROM users WHERE id=?',(uid(),)).fetchone()
    return render_template('home.html',rows=rows,logs=logs,books=books,user=user,now=time.time())
@app.post('/settings')
def settings(): g.db.execute('UPDATE users SET adaptive=? WHERE id=?',(int('adaptive' in request.form),uid())); g.db.commit(); return redirect(url_for('home'))
@app.post('/books')
def books():
    name=request.form['name'].strip()
    if name: g.db.execute('INSERT INTO books(user_id,name) VALUES(?,?)',(uid(),name[:80])); g.db.commit()
    return redirect(url_for('home'))
@app.post('/import')
def add():
    bid=request.form.get('book',type=int); book=g.db.execute('SELECT id FROM books WHERE id=? AND user_id=?',(bid,uid())).fetchone()
    if not book: abort(403)
    try:
        f=request.files.get('csv'); rows=list(csv.DictReader(io.StringIO(f.read().decode('utf-8-sig')))) if f and f.filename else [request.form]
        if len(rows)>1000: raise ValueError()
        for row in rows:
            w=row.get('word','').strip().casefold(); m=row.get('meaning','').strip()
            if not w or not m or len(w)>150 or len(m)>500: raise ValueError()
            g.db.execute('INSERT OR IGNORE INTO meanings(word,meaning,example,category) VALUES(?,?,?,?)',(w,m,row.get('example','')[:500],row.get('category','기타')[:80]))
            mid=g.db.execute('SELECT id FROM meanings WHERE word=? AND meaning=?',(w,m)).fetchone()[0]; g.db.execute('INSERT OR IGNORE INTO book_items VALUES(?,?)',(bid,mid))
        g.db.commit(); flash('단어를 추가했습니다.')
    except (ValueError,UnicodeError,AttributeError): g.db.rollback(); flash('CSV 형식 또는 입력값을 확인하세요.')
    return redirect(url_for('home'))
def accessible(mid):
    return g.db.execute('SELECT * FROM meanings WHERE id=? AND (starter=1 OR id IN (SELECT meaning_id FROM book_items JOIN books ON books.id=book_id WHERE user_id=?))',(mid,uid())).fetchone()
@app.get('/learn')
def learn():
    now=time.time(); mid=request.args.get('id',type=int)
    if mid is None:
        row=g.db.execute('SELECT m.id FROM meanings m LEFT JOIN progress p ON p.meaning_id=m.id AND p.user_id=? WHERE (p.due<=? OR p.due IS NULL) AND (m.starter=1 OR m.id IN (SELECT meaning_id FROM book_items JOIN books ON books.id=book_id WHERE user_id=?)) ORDER BY p.due IS NULL,p.due,m.category,m.id LIMIT 1',(uid(),now,uid())).fetchone()
        if not row: flash('오늘의 복습 완료!'); return redirect(url_for('home'))
        mid=row[0]
    word=accessible(mid)
    if not word: abort(404)
    p=g.db.execute('SELECT * FROM progress WHERE user_id=? AND meaning_id=?',(uid(),mid)).fetchone()
    candidates=g.db.execute('SELECT DISTINCT word FROM meanings WHERE starter=1 OR id IN (SELECT meaning_id FROM book_items JOIN books ON books.id=book_id WHERE user_id=?)',(uid(),)).fetchall()
    similar=[x[0] for x in candidates if x[0]!=word['word'] and similarity(x[0],word['word'])>=.6][:5]
    session['card']=[mid,now]; return render_template('learn.html',word=word,similar=similar,mnemonic=bool(p and recommend(p['failures'],p['s'])))
@app.post('/learn/<int:mid>')
def rate(mid):
    if not accessible(mid) or session.get('card',[None])[0]!=mid: abort(400)
    grade=request.form.get('grade',type=int); seconds=request.form.get('seconds',type=float)
    if grade not in (1,2,3,4) or seconds is None or not 0<=seconds<=86400: abort(400)
    now=time.time(); p=g.db.execute('SELECT * FROM progress WHERE user_id=? AND meaning_id=?',(uid(),mid)).fetchone()
    hist=[r[0] for r in g.db.execute('SELECT seconds FROM logs WHERE user_id=? AND g>=3 ORDER BY id DESC LIMIT 30',(uid(),))]; adaptive=g.db.execute('SELECT adaptive FROM users WHERE id=?',(uid(),)).fetchone()[0]
    d,s,b,k,i=review(p['d'] if p else None,p['s'] if p else None,max(0,(now-p['last'])/86400) if p else 0,grade,seconds,hist,adaptive)
    g.db.execute('INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?,?)',(uid(),mid,d,s,now,now+i*86400,(p['failures'] if p else 0)+(grade==1)))
    g.db.execute('INSERT INTO logs(user_id,meaning_id,g,seconds,base,factor,interval,created) VALUES(?,?,?,?,?,?,?,?)',(uid(),mid,grade,seconds,b,k,i,now)); g.db.commit(); session.pop('card',None); return redirect(url_for('learn'))
@app.route('/diagnosis',methods=['GET','POST'])
def diagnosis():
    if request.method=='POST':
        state=session.get('diag'); mid=request.form.get('mid',type=int)
        if not state or state.get('current')!=mid: abort(400)
        row=accessible(mid)
        if not row: abort(404)
        correct=request.form.get('answer','').strip()==row['meaning']; state['level']=next_level(state['level'],correct); state['seen'].append(mid); state['correct']+=int(correct); session['diag']=state
    state=session.get('diag',{'level':3,'seen':[],'correct':0})
    pool=[r for r in g.db.execute('SELECT * FROM meanings WHERE starter=1').fetchall() if r['id'] not in state['seen']]
    if len(state['seen'])>=10 or not pool: session.pop('diag',None); return render_template('diagnosis.html',result=state)
    row=min(pool,key=lambda r:abs(r['level']-state['level'])); state['current']=row['id']; session['diag']=state
    return render_template('diagnosis.html',word=row,state=state)
if __name__=='__main__': app.run(host='127.0.0.1',port=5000,debug=False)
