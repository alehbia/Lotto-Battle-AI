"""Current game formats; old draws are retained separately for research."""
from dataclasses import dataclass
from datetime import datetime, date, time, timedelta, timezone
from zoneinfo import ZoneInfo
from math import comb

UTC = timezone.utc

@dataclass(frozen=True)
class Game:
    key: str; name: str; count: int; maximum: int
    extra_count: int; extra_max: int; extra_kind: str
    zone: str; days: tuple; clock: str; since: str
    currency: str; cost: str | None; source: str
    automatic: bool = True
    @property
    def user_extra(self): return self.extra_count if self.extra_kind in ('pool','digit') else 0
    @property
    def extra_min(self): return 0 if self.extra_kind=='digit' else 1
    @property
    def odds(self):
        return comb(self.maximum,self.count)*(comb(self.extra_max-self.extra_min+1,self.user_extra) if self.user_extra else 1)

GAMES={g.key:g for g in [
 Game('pb','🇺🇸 Powerball',5,69,1,26,'pool','America/New_York',(0,2,5),'22:59','2015-10-07','USD','2','https://data.ny.gov/Government-Finance/Lottery-Powerball-Winning-Numbers-Beginning-2010/d6yy-54nr'),
 Game('mm','🇺🇸 Mega Millions',5,70,1,24,'pool','America/New_York',(1,4),'23:00','2025-04-08','USD','5','https://data.ny.gov/Government-Finance/Lottery-Mega-Millions-Winning-Numbers-Beginning-20/5xaw-6ayf'),
 Game('em','🇪🇺 EuroMillions',5,50,2,12,'pool','Europe/Paris',(1,4),'21:00','2016-09-27','EUR',None,'https://www.fdj.fr/jeux-de-tirage/euromillions-my-million/historique'),
 Game('ej','🇪🇺 EuroJackpot',5,50,2,12,'pool','Europe/Helsinki',(1,4),'21:00','2022-03-25','EUR',None,'https://www.lotto-bayern.de/static/gamebroker_2/de/download_files/archiv_eurojackpot.zip'),
 Game('it','🇮🇹 SuperEnalotto',6,90,1,90,'bonus','Europe/Rome',(1,3,4,5),'20:00','2009-07-14','EUR',None,'https://lottoroi.com/en/lottery/superenalotto/draws'),
 Game('de','🇩🇪 Lotto 6aus49',6,49,1,9,'digit','Europe/Berlin',(2,5),'18:25','2013-05-04','EUR',None,'https://www.lotto-bayern.de/static/gamebroker_2/de/download_files/archiv_lotto.zip'),
 Game('pl','🇵🇱 Lotto',6,49,0,0,'none','Europe/Warsaw',(1,3,5),'22:00','1957-01-27','PLN',None,'https://www.lotterypros.com/lotteries/poland-lotto/'),
 Game('uk','🇬🇧 UK Lotto (основной тираж)',6,59,1,59,'bonus','Europe/London',(2,5),'20:00','2015-10-10','GBP',None,'https://www.national-lottery.co.uk/results/lotto/draw-history'),
 Game('oz','🇦🇺 Oz Lotto',7,47,3,47,'bonus','Australia/Brisbane',(1,),'19:30','2022-05-17','AUD',None,'https://www.oz.lotterywest.com/oz-lotto/results'),
 Game('ca','🇨🇦 Lotto 6/49 (Classic)',6,49,1,49,'bonus','America/Toronto',(2,5),'22:30','2022-09-14','CAD',None,'https://loteries.lotoquebec.com/fr/loteries/lotto-6-49-resultats'),
]}

def planned(g, day):
    # Approximate regular schedule; no real-ticket deadline. Early virtual lock.
    hh,mm=map(int,('19:25' if g.key=='de' and day.weekday()==5 else g.clock).split(':'))
    when=datetime.combine(day,time(hh,mm),ZoneInfo(g.zone)).astimezone(UTC)
    # Lock at noon local for games with variable/approximate schedule, elsewhere 2 hours earlier.
    lock=datetime.combine(day,time(12),ZoneInfo(g.zone)).astimezone(UTC) if g.key in ('em','ej','oz','ca','uk','it') else when-timedelta(hours=2)
    return when,lock

def next_round(g,now):
    day=now.astimezone(ZoneInfo(g.zone)).date()
    for i in range(10):
        d=day+timedelta(days=i)
        if d.weekday() in g.days:
            when,lock=planned(g,d)
            if now<lock: return d.isoformat(),when,lock
    raise RuntimeError('No next draw')

def validate_ticket(g,main,extra):
    if len(main)!=g.count or len(set(main))!=g.count or any(type(x)!=int or not 1<=x<=g.maximum for x in main):
        raise ValueError(f'Нужно {g.count} разных чисел от 1 до {g.maximum}.')
    if len(extra)!=g.user_extra or len(set(extra))!=g.user_extra or any(type(x)!=int or not g.extra_min<=x<=g.extra_max for x in extra):
        raise ValueError(f'Дополнительных чисел: {g.user_extra}, диапазон {g.extra_min}–{g.extra_max}.')
    return sorted(main),sorted(extra)

def valid_current(g,main,extra):
    if len(main)!=g.count or len(set(main))!=g.count or any(not 1<=x<=g.maximum for x in main): return False
    if len(extra)!=g.extra_count or len(set(extra))!=g.extra_count or any(not g.extra_min<=x<=g.extra_max for x in extra): return False
    return g.extra_kind!='bonus' or not set(main)&set(extra)

def match(g,ticket,draw):
    m=len(set(ticket['main'])&set(draw['main']))
    e=len(set(ticket['main'] if g.extra_kind=='bonus' else ticket['extra'])&set(draw['extra']))
    return m,e

def tier(g,m,e):
    if g.key in ('pb','mm'):
        return f'{m}+{e}' if (e==1 or m>=3) else None
    if g.key in ('em','ej'):
        valid={(5,2),(5,1),(5,0),(4,2),(4,1),(4,0),(3,2),(3,1),(3,0),(2,2),(2,1)}
        valid|={(2,0),(1,2)} if g.key=='em' else {(1,2)}
        # EuroJackpot 12 tiers excludes 2+0, includes 1+2.
        return f'{m}+{e}' if (m,e) in valid else None
    if g.key=='de': return f'{m}+{e}' if m>=3 or (m==2 and e==1) else None
    if g.key=='pl': return str(m) if m>=3 else None
    if g.key=='it': return '5+1' if m==5 and e else str(m) if m>=2 else None
    if g.key=='uk': return '5+1' if m==5 and e else str(m) if m>=2 else None
    if g.key=='ca': return '5+1' if m==5 and e else '2+1' if m==2 and e else str(m) if m>=2 else None
    if g.key=='oz':
        return '7' if m==7 else '6+1' if m==6 and e else '6' if m==6 else '5+1' if m==5 and e else '5' if m==5 else '4' if m==4 else '3+1' if m==3 and e else None

PB={'5+0':1000000,'4+1':50000,'4+0':100,'3+1':100,'3+0':7,'2+1':7,'1+1':4,'0+1':4}
MM={'5+0':1000000,'4+1':10000,'4+0':500,'3+1':200,'3+0':10,'2+1':10,'1+1':7,'0+1':5}

def prize(g,t,draw):
    if not t:return 'Нет призовой категории', '0'
    if t in draw.get('prizes',{}):
        value=draw['prizes'][t]
        return (f'Ориентир по опубликованной таблице: {value} {g.currency}',value) if value!='FREE' else ('Приз: бесплатная игра (не деньги)',None)
    if g.key=='pb' and t in PB:return f'Стандартный приз: {PB[t]:,} USD (без Power Play, не Калифорния)',str(PB[t])
    if g.key=='mm' and t in MM:return f'Возможный приз: {MM[t]*2:,}–{MM[t]*10:,} USD (зависит от множителя билета)',None
    if g.key=='pl' and t=='3':return 'Стандартный приз: 35 PLN','35'
    if g.key in ('uk','ca') and t=='2':return 'Приз: бесплатная игра (не деньги)',None
    return 'Призовая категория есть; сумма не подтверждена.',None
