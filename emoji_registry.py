"""Private pack index. SQLite works without new services; configure a durable
EMOJI_DB_PATH on a persistent volume for restart/deploy persistence.
Telegram retains actual pack contents; the index is exportable and restorable.
"""
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


class Registry:
    def __init__(self,path=None):
        self.path=str(path or os.environ.get('EMOJI_DB_PATH',str(Path(tempfile.gettempdir())/'17-emoji-v8.sqlite3')))
        Path(self.path).parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS packs (
                uid INTEGER NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
                title TEXT NOT NULL, kind TEXT NOT NULL, adaptive INTEGER NOT NULL DEFAULT 0,
                hidden INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL,
                PRIMARY KEY(uid,name)
            );
            CREATE TABLE IF NOT EXISTS preferences (
                uid INTEGER PRIMARY KEY, active TEXT
            );
            CREATE TABLE IF NOT EXISTS deletion_undo (
                uid INTEGER PRIMARY KEY, name TEXT NOT NULL, sticker TEXT NOT NULL, position INTEGER NOT NULL
            );
            """)

    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.path,timeout=5)
        c.row_factory=sqlite3.Row
        try:
            with c:yield c
        finally:c.close()

    def remember(self,uid,name,title,kind='custom_emoji',adaptive=False,select=False):
        if kind not in ('regular','custom_emoji'): kind='custom_emoji'
        with self.connect() as c:
            c.execute("""INSERT INTO packs(uid,name,title,kind,adaptive,updated)
            VALUES(?,?,?,?,?,?) ON CONFLICT(uid,name) DO UPDATE SET title=excluded.title,
            kind=excluded.kind,adaptive=excluded.adaptive,updated=excluded.updated""",
                      (uid,name,title[:64],kind,int(adaptive),time.time()))
            if select:
                c.execute('UPDATE packs SET hidden=0 WHERE uid=? AND name=?',(uid,name))
                c.execute('INSERT INTO preferences(uid,active) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET active=excluded.active',(uid,name))
        return self.get(uid,name)

    def get(self,uid,name):
        with self.connect() as c:
            row=c.execute('SELECT name,title,kind,adaptive,hidden FROM packs WHERE uid=? AND name=?',(uid,name)).fetchone()
        return dict(row) if row else None

    def list(self,uid,hidden=False):
        with self.connect() as c:
            rows=c.execute('SELECT name,title,kind,adaptive,hidden FROM packs WHERE uid=? AND hidden=? ORDER BY updated DESC LIMIT 200',(uid,int(hidden))).fetchall()
        return [dict(r) for r in rows]

    def active(self,uid):
        with self.connect() as c:
            row=c.execute('SELECT p.name,p.title,p.kind,p.adaptive,p.hidden FROM preferences f JOIN packs p ON p.uid=f.uid AND p.name=f.active WHERE p.uid=? AND p.hidden=0',(uid,)).fetchone()
        return dict(row) if row else None

    def select(self,uid,name):
        row=self.get(uid,name)
        if not row or row['hidden']: return False
        self.remember(uid,name,row['title'],row['kind'],row['adaptive'],select=True)
        return True

    def hide(self,uid,name,hide=True):
        with self.connect() as c:
            c.execute('UPDATE packs SET hidden=? WHERE uid=? AND name=?',(int(hide),uid,name))
            if hide: c.execute('UPDATE preferences SET active=NULL WHERE uid=? AND active=?',(uid,name))

    @staticmethod
    def token(name): return hashlib.sha256(name.lower().encode()).hexdigest()[:16]

    def by_token(self,uid,token):
        return next((p for p in self.list(uid)+self.list(uid,True) if self.token(p['name'])==token),None)

    def save_undo(self,uid,name,sticker,position):
        with self.connect() as c:
            c.execute('INSERT INTO deletion_undo VALUES(?,?,?,?) ON CONFLICT(uid) DO UPDATE SET name=excluded.name,sticker=excluded.sticker,position=excluded.position',(uid,name,json.dumps(sticker),position))

    def undo(self,uid):
        with self.connect() as c:
            r=c.execute('SELECT * FROM deletion_undo WHERE uid=?',(uid,)).fetchone()
        return {'name':r['name'],'sticker':json.loads(r['sticker']),'position':r['position']} if r else None

    def clear_undo(self,uid):
        with self.connect() as c: c.execute('DELETE FROM deletion_undo WHERE uid=?',(uid,))

    def backup(self,uid):
        active=self.active(uid)
        return json.dumps({'version':8,'active':active['name'] if active else None,'packs':self.list(uid)+self.list(uid,True)},ensure_ascii=False,indent=2).encode()
