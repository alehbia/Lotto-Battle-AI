import sqlite3,json,os
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
from games import GAMES, valid_current, next_round, match,tier,prize,planned
from model import train
UTC=timezone.utc

def ts():return datetime.now(UTC).timestamp()
def j(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))

class Store:
    def __init__(self,path):
        self.path=str(path);Path(path).parent.mkdir(parents=True,exist_ok=True)
        with self.db() as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS draws(game TEXT,day TEXT,data TEXT NOT NULL, PRIMARY KEY(game,day));
            CREATE TABLE IF NOT EXISTS rounds(game TEXT,day TEXT,scheduled REAL,cutoff REAL,created REAL,ai TEXT,baseline TEXT,model TEXT,admin_sent INTEGER DEFAULT 0, PRIMARY KEY(game,day));
            CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,notify INTEGER DEFAULT 1);
            CREATE TABLE IF NOT EXISTS tickets(user INTEGER,game TEXT,day TEXT,created REAL,data TEXT,notified INTEGER DEFAULT 0, PRIMARY KEY(user,game,day));
            CREATE TABLE IF NOT EXISTS sources(game TEXT PRIMARY KEY,checked REAL,ok INTEGER,message TEXT);
            CREATE INDEX IF NOT EXISTS tickets_pending ON tickets(notified,game,day);
            """)
    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path,timeout=15);c.row_factory=sqlite3.Row
        try:
            with c:yield c
        finally:c.close()
    def user(self,u):
        with self.db() as c:c.execute('INSERT OR IGNORE INTO users(id) VALUES(?)',(u,))
    def notify(self,u,value):
        self.user(u)
        with self.db() as c:
            c.execute('UPDATE users SET notify=? WHERE id=?',(int(value),u))
            if not value:
                c.execute('UPDATE tickets SET notified=1 WHERE user=?',(u,))
    def opted(self,u):
        with self.db() as c:r=c.execute('SELECT notify FROM users WHERE id=?',(u,)).fetchone()
        return bool(r and r['notify'])
    def forget(self,u):
        with self.db() as c:
            c.execute('DELETE FROM tickets WHERE user=?',(u,));c.execute('DELETE FROM users WHERE id=?',(u,))
    def save_draws(self,key,rows,now=None):
        now=now or datetime.now(UTC);g=GAMES[key]; conflicts=0;added=0
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            for d in rows:
                if d['game']!=key: raise ValueError('wrong game')
                # Reject future local dates and results before the virtual lock.
                from datetime import date
                localday=now.astimezone(__import__('zoneinfo').ZoneInfo(g.zone)).date().isoformat()
                if d['day']>localday or (d['day']>=g.since and not valid_current(g,d['main'],d['extra'])):raise ValueError('future/invalid draw')
                if d['day']==localday and now<planned(g,date.fromisoformat(d['day']))[1]:raise ValueError('premature result')
                old=c.execute('SELECT data FROM draws WHERE game=? AND day=?',(key,d['day'])).fetchone()
                if old:
                    old=json.loads(old[0])
                    if old['main']!=d['main'] or old['extra']!=d['extra']:
                        conflicts+=1;continue
                    old['prizes'].update(d.get('prizes',{}))
                    if d.get('remote_id'):old['remote_id']=d['remote_id']
                    c.execute('UPDATE draws SET data=? WHERE game=? AND day=?',(j(old),key,d['day']))
                else:
                    c.execute('INSERT INTO draws VALUES(?,?,?)',(key,d['day'],j(d)));added+=1
        return added,conflicts
    def status(self,key,ok,message):
        with self.db() as c:c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?)',(key,ts(),int(ok),message[:300]))
    def source_status(self,key):
        with self.db() as c:r=c.execute('SELECT * FROM sources WHERE game=?',(key,)).fetchone()
        return dict(r) if r else None
    def summary(self,key):
        with self.db() as c:r=c.execute('SELECT COUNT(*) n,MIN(day) first,MAX(day) last FROM draws WHERE game=?',(key,)).fetchone()
        return dict(r)
    def history(self,key,day=None,limit=600):
        with self.db() as c:
            rows=c.execute('SELECT data FROM draws WHERE game=? AND day<? ORDER BY day DESC LIMIT ?',(key,day or '9999-12-31',limit)).fetchall()
        return [json.loads(r[0]) for r in reversed(rows)]
    def earliest(self,key):
        with self.db() as c:r=c.execute('SELECT data FROM draws WHERE game=? ORDER BY day LIMIT 1',(key,)).fetchone()
        return json.loads(r[0]) if r else None
    def latest(self,key,n=5):return list(reversed(self.history(key,limit=n)))
    def draw(self,key,day):
        with self.db() as c:r=c.execute('SELECT data FROM draws WHERE game=? AND day=?',(key,day)).fetchone()
        return json.loads(r[0]) if r else None
    def round(self,key,day):
        with self.db() as c:r=c.execute('SELECT * FROM rounds WHERE game=? AND day=?',(key,day)).fetchone()
        if not r:return None
        r=dict(r)
        for k in ('ai','baseline','model'):r[k]=json.loads(r[k])
        return r
    def ensure(self,key,now=None):
        injected=now is not None
        now=now or datetime.now(UTC);g=GAMES[key]
        day,when,lock=next_round(g,now)
        # Never create for a date where result already exists, including exceptional reschedules.
        from datetime import timedelta
        while self.draw(key,day):
            day,when,lock=next_round(g,lock+timedelta(seconds=1))
        old=self.round(key,day)
        if old:return old
        hist=self.history(key,day)
        ai,baseline,meta=train(g,hist,day)
        actual=now.timestamp() if injected else ts()
        # Real clock guard in normal use and compare cutoff again at insert.
        if actual>=lock.timestamp():raise ValueError('Приём закрыт')
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute('SELECT 1 FROM draws WHERE game=? AND day=?',(key,day)).fetchone():raise ValueError('Результат уже известен')
            c.execute('INSERT OR IGNORE INTO rounds(game,day,scheduled,cutoff,created,ai,baseline,model) VALUES(?,?,?,?,?,?,?,?)',
                      (key,day,when.timestamp(),lock.timestamp(),actual,j(ai),j(baseline),j(meta)))
        return self.round(key,day)
    def put(self,u,key,day,ticket,now=None):
        from games import validate_ticket
        main,extra=validate_ticket(GAMES[key],ticket['main'],ticket['extra'])
        now=now if now is not None else ts()
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            r=c.execute('SELECT * FROM rounds WHERE game=? AND day=?',(key,day)).fetchone()
            if not r or now>=r['cutoff'] or now<r['created'] or c.execute('SELECT 1 FROM draws WHERE game=? AND day=?',(key,day)).fetchone():raise ValueError('Приём закрыт. Выберите следующий тираж.')
            c.execute('INSERT OR IGNORE INTO users(id) VALUES(?)',(u,))
            return bool(c.execute('INSERT OR IGNORE INTO tickets(user,game,day,created,data) VALUES(?,?,?,?,?)',(u,key,day,now,j({'main':main,'extra':extra}))).rowcount)
    def ticket(self,u,key,day):
        with self.db() as c:r=c.execute('SELECT data FROM tickets WHERE user=? AND game=? AND day=?',(u,key,day)).fetchone()
        return json.loads(r[0]) if r else None
    def tickets(self,u,limit=15):
        with self.db() as c:rows=c.execute('SELECT * FROM tickets WHERE user=? ORDER BY day DESC,created DESC LIMIT ?',(u,limit)).fetchall()
        return [dict(r)|{'data':json.loads(r['data'])} for r in rows]
    def pending(self,limit=50):
        with self.db() as c:rows=c.execute('''SELECT t.* FROM tickets t JOIN users u ON u.id=t.user
         JOIN draws d ON d.game=t.game AND d.day=t.day WHERE t.notified=0 AND u.notify=1 ORDER BY t.day LIMIT ?''',(limit,)).fetchall()
        return [dict(r)|{'data':json.loads(r['data'])} for r in rows]
    def sent(self,u,key,day):
        with self.db() as c:c.execute('UPDATE tickets SET notified=1 WHERE user=? AND game=? AND day=?',(u,key,day))
    def admin_pending(self,limit=30):
        with self.db() as c:rows=c.execute('SELECT r.game,r.day FROM rounds r JOIN draws d USING(game,day) WHERE admin_sent=0 ORDER BY day LIMIT ?',(limit,)).fetchall()
        return [tuple(r) for r in rows]
    def admin_sent(self,key,day):
        with self.db() as c:c.execute('UPDATE rounds SET admin_sent=1 WHERE game=? AND day=?',(key,day))
    def public_history(self,key=None,offset=0,limit=5):
        """Only published bot rounds, no user data or reconstructed past picks."""
        offset=max(0,int(offset));limit=max(1,min(10,int(limit)))
        with self.db() as c:
            count=c.execute('SELECT COUNT(*) FROM rounds WHERE (? IS NULL OR game=?)',(key,key)).fetchone()[0]
            rows=c.execute("""SELECT r.*,d.data AS result FROM rounds r LEFT JOIN draws d USING(game,day)
            WHERE (? IS NULL OR r.game=?) ORDER BY r.day DESC,r.scheduled DESC,r.game LIMIT ? OFFSET ?""",(key,key,limit,offset)).fetchall()
        out=[]
        for row in rows:
            r=dict(row)
            for k in ('ai','baseline','model','result'):
                r[k]=json.loads(r[k]) if r[k] is not None else None
            # Explicitly keep a prediction visible but exclude invalid/unscorable outcomes.
            r['evaluated']=bool(r['result'] and r['created']<r['cutoff'] and valid_current(GAMES[r['game']],r['result']['main'],r['result']['extra']))
            out.append(r)
        return out,count
    def stats(self,key=None):
        with self.db() as c:
            total=c.execute('SELECT COUNT(*) FROM rounds WHERE (? IS NULL OR game=?)',(key,key)).fetchone()[0]
            rows=c.execute('SELECT r.*,d.data FROM rounds r JOIN draws d USING(game,day) WHERE (? IS NULL OR r.game=?)',(key,key)).fetchall()
        result={'total':total,'n':0,'pending':total-len(rows),'invalid':0,'ai_hits':0,'baseline_hits':0,
                'ai_prizes':0,'baseline_prizes':0,'ai_jackpots':0,'baseline_jackpots':0,
                'ai_any':0,'ai_two':0,'ai_three':0,'ai_four':0,'ai_zero':0,'ai_better':0,'baseline_better':0,'ties':0}
        for r in rows:
            g=GAMES[r['game']];d=json.loads(r['data'])
            if r['created']>=r['cutoff'] or not valid_current(g,d['main'],d['extra']):
                result['invalid']+=1;continue
            result['n']+=1
            scores={}
            for k in ('ai','baseline'):
                m,e=match(g,json.loads(r[k]),d);scores[k]=m+e
                result[k+'_hits']+=m+e
                result[k+'_prizes']+=bool(tier(g,m,e))
                result[k+'_jackpots']+=bool(m==g.count and (not g.user_extra or e==g.user_extra))
            a,b=scores['ai'],scores['baseline']
            for counter,condition in (('ai_any',a>=1),('ai_two',a>=2),('ai_three',a>=3),('ai_four',a>=4),('ai_zero',a==0),('ai_better',a>b),('baseline_better',b>a),('ties',a==b)):
                result[counter]+=bool(condition)
        return result
