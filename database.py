import sqlite3
from pathlib import Path
DB=Path(__file__).parent/'data'/'wordbank.sqlite3'
def connect():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c
def init():
    with connect() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT UNIQUE,password TEXT,adaptive INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS meanings(id INTEGER PRIMARY KEY,word TEXT,meaning TEXT,example TEXT DEFAULT '',category TEXT DEFAULT '',level INTEGER DEFAULT 3,starter INTEGER DEFAULT 0,UNIQUE(word,meaning));
CREATE TABLE IF NOT EXISTS books(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),name TEXT);
CREATE TABLE IF NOT EXISTS book_items(book_id INTEGER REFERENCES books(id),meaning_id INTEGER REFERENCES meanings(id),PRIMARY KEY(book_id,meaning_id));
CREATE TABLE IF NOT EXISTS progress(user_id INTEGER REFERENCES users(id),meaning_id INTEGER REFERENCES meanings(id),d REAL,s REAL,last REAL,due REAL,failures INTEGER DEFAULT 0,PRIMARY KEY(user_id,meaning_id));
CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY,user_id INTEGER,meaning_id INTEGER,g INTEGER,seconds REAL,base REAL,factor REAL,interval REAL,created REAL);''')
        import csv
        with open(DB.parent/'starter.csv',encoding='utf-8') as f:
            c.executemany('INSERT OR IGNORE INTO meanings(word,meaning,example,category,level,starter) VALUES(?,?,?,?,?,1)',[(r['word'],r['meaning'],r['example'],r['category'],int(r['level'])) for r in csv.DictReader(f)])
