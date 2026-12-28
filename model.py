"""Experimental historical weighting; no claim of predictive advantage."""
import random,hashlib
from collections import Counter
from games import valid_current,match,validate_ticket

NAMES={'uniform':'Случайный контроль','frequency':'Частотная модель','recent':'Недавние тиражи','inverse':'Обратная частота'}
def seed(*parts):
    return int.from_bytes(hashlib.sha256('|'.join(map(str,parts)).encode()).digest()[:8],'big')
def select(g,history,kind,rng):
    def pool(lo,hi,n,rows,field):
        counts=Counter(x for row in rows for x in row[field])
        vals=list(range(lo,hi+1)); result=[]
        for _ in range(n):
            weights=[1 if kind=='uniform' else 1/(1+counts[x]) if kind=='inverse' else 1+counts[x] for x in vals]
            x=rng.choices(vals,weights=weights,k=1)[0]; vals.remove(x);result.append(x)
        return sorted(result)
    rows=history[-30:] if kind=='recent' else history[-300:]
    main=pool(1,g.maximum,g.count,rows,'main')
    extra=pool(g.extra_min,g.extra_max,g.user_extra,rows,'extra') if g.user_extra else []
    return {'main':main,'extra':extra}
def train(g,history,day):
    h=[r for r in history if g.since<=r['day']<day and valid_current(g,r['main'],r['extra'])]
    # A gap > 35 days means historical continuity is unknown.
    # Do not train as if a decade-old archive immediately precedes recent entries.
    from datetime import date
    for i in range(len(h)-1,0,-1):
        if (date.fromisoformat(h[i]['day'])-date.fromisoformat(h[i-1]['day'])).days>35:
            h=h[i:];break
    h=h[-600:]
    scores={name:0 for name in NAMES}
    count=min(160,max(0,len(h)-60))
    for i in range(len(h)-count,len(h)):
        for name in NAMES:
            t=select(g,h[:i],name,random.Random(seed(g.key,h[i]['day'],name,'test')))
            m,e=match(g,t,h[i]);scores[name]+=m+(e if g.user_extra else 0)
    # Select experimental strategy only if it beats uniform on the historical screening.
    kind=max(NAMES,key=lambda k:scores[k]) if count>=60 else 'uniform'
    ticket=select(g,h,kind,random.Random(seed(g.key,day,kind,'live-v1')))
    baseline=select(g,[], 'uniform', random.Random(seed(g.key,day,'baseline-v1')))
    return ticket,baseline,{'kind':kind,'history':len(h),'test':count,'scores':scores,'version':'v1'}
def random_ticket(g):
    return select(g,[],'uniform',random.SystemRandom())
