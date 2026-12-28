"""Public official feeds. Fail closed on ambiguous or malformed records."""
import csv, io, json, re, zipfile, urllib.request, urllib.parse, html
from datetime import datetime,date
from decimal import Decimal,InvalidOperation
from html.parser import HTMLParser
from games import GAMES,valid_current

NY={'pb':'d6yy-54nr','mm':'5xaw-6ayf'}
FDJ='https://www.fdj.fr/jeux-de-tirage/euromillions-my-million/historique'
FDJ_BASE='https://www.sto.api.fdj.fr/anonymous/service-draw-info/v3/documentations/'
FDJ_IDS=['1a2b3c4d-9876-4562-b3fc-2c963f66a'+s for s in ('fe6','fd6','fc6','fb6','fa9','fa8')]
UK='https://www.national-lottery.co.uk/results/lotto/draw-history'
UK_XML=UK+'/csv'
CA=GAMES['ca'].source
MAX_BYTES=12_000_000

def fetch(url):
    req=urllib.request.Request(url,headers={'User-Agent':'LottoBattleAI/1.0 (public results research)','Accept':'*/*'})
    with urllib.request.urlopen(req,timeout=22) as r:
        if not r.url.startswith('https://'): raise ValueError('insecure redirect')
        data=r.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES: raise ValueError('download too large')
        return data

def decode(b):
    for encoding in ('utf-8-sig','cp1252','latin1'):
        try:return b.decode(encoding)
        except UnicodeDecodeError:pass

def zip_files(b):
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        if sum(x.file_size for x in z.infolist())>30_000_000: raise ValueError('archive too large')
        return {name:decode(z.read(name)) for name in z.namelist() if name.lower().endswith(('.csv','.txt'))}

def dayparse(x):
    for fmt in ('%Y-%m-%d','%d/%m/%Y','%d/%m/%y','%Y%m%d'):
        try:return datetime.strptime(x.strip(),fmt).date().isoformat()
        except ValueError:pass
    raise ValueError('unknown date '+x)

def amount(x):
    x=html.unescape(str(x)).replace('\xa0','').replace(' ','').replace('$','').replace('€','').replace('£','').replace(',','.')
    try:
        v=Decimal(x)
        if v.is_finite() and v>=0:return str(v.quantize(Decimal('.01')))
    except (InvalidOperation,ValueError):pass
    return None

def record(key,day,main,extra,source,prizes=None):
    g=GAMES[key]
    day=dayparse(day)
    main=sorted(map(int,main));extra=sorted(map(int,extra))
    if day>=g.since and not valid_current(g,main,extra):
        raise ValueError(f'{key} {day}: invalid current balls {main} / {extra}')
    if not main or len(set(main))!=len(main) or any(x<1 or x>99 for x in main) or any(x<0 or x>99 for x in extra):raise ValueError('invalid historical draw')
    return {'game':key,'day':day,'main':main,'extra':extra,'source':source,'prizes':prizes or {}}

def ny_records(key,b):
    rows=json.loads(b); out=[]
    for r in rows:
        a=list(map(int,r['winning_numbers'].split()))
        if key=='pb':
            if len(a)!=6:raise ValueError('Powerball fields')
            nums,extra=a[:5],a[5:]
        else:
            if len(a)!=5:raise ValueError('Mega Millions fields')
            nums,extra=a,[int(r['mega_ball'])]
        out.append(record(key,r['draw_date'][:10],nums,extra,GAMES[key].source))
    return out

def german_records(key,b):
    z=zip_files(b); out=[]
    files=['eurojackpot.txt'] if key=='ej' else ['losa.txt','lotto.txt']
    for name in files:
        for line in z[name].splitlines()[1:]:
            a=line.split('\t')
            if not line.strip():continue
            d=date(int(a[2]),int(a[1]),int(a[0])).isoformat()
            if key=='ej':m=a[3:8];e=a[8:10]
            else:
                m=a[3:9]; rest=[x.strip() for x in a[9:] if x.strip()]
                # Pre-2013 archive includes supplementary ball as well; only last value when superzahl identifiable.
                e=rest[-1:] if d>=GAMES[key].since or len(rest)>=2 else []
            out.append(record(key,d,m,e,GAMES[key].source))
    return out

EM_TIERS=['5+2','5+1','5+0','4+2','4+1','3+2','4+0','2+2','3+1','3+0','1+2','2+1','2+0']
def fdj_records(b):
    out=[]
    for name,s in zip_files(b).items():
        for r in csv.DictReader(s.splitlines(),delimiter=';'):
            if not r.get('date_de_tirage'):continue
            d=dayparse(r['date_de_tirage']); prizes={}
            if d>=GAMES['em'].since:
                for i,t in enumerate(EM_TIERS,1):
                    v=amount(r.get(f'rapport_du_rang{i}_Euro_Millions',r.get(f'rapport_du_rang{i}','')))
                    # 0 may mean no winner; no confirmed payout.
                    if v and Decimal(v)>0: prizes[t]=v
            out.append(record('em',d,[r[f'boule_{i}'] for i in range(1,6)],[r[f'etoile_{i}'] for i in (1,2)],FDJ,prizes))
    return out

def uk_records(b):
    out=[]
    for m in re.finditer(r'self\.__next_f\.push\((\[1,.*?\])\)</script>',decode(b),re.S):
        try: s=json.loads(m[1])[1]
        except (ValueError,TypeError):continue
        for match in re.finditer(r'"drawResultsData"\s*:\s*\{"drawResults"\s*:\s*',s):
            rows,_=json.JSONDecoder().raw_decode(s[match.end():])
            for r in rows:
                if r.get('gameId')!=6:continue
                nums=r['drawnNumbers']['drawnNumbers']
                out.append(record('uk',r['drawDate'][:10],nums['primaryNumbers'],nums['secondaryNumbers'],UK))
    if not out:raise ValueError('UK archive structure changed')
    return out

def uk_latest_prizes(b):
    import xml.etree.ElementTree as ET
    root=ET.fromstring(b)
    g=root.find("./game[@type='lotto']")
    if g is None or g.findtext('./winners/confirmed')!='Y': raise ValueError('UK result unconfirmed')
    d=g.findtext('./draw/draw-date')
    main=[int(x.text) for x in g.findall('./balls[1]/ball')]
    extra=[int(x.text) for x in g.findall('./balls[1]/bonus-ball')]
    prizes={}
    # Main-draw tiers only. win-value is total payout for the tier, not per ticket.
    for el in g.findall('./winners/prize-tiers/prize-tier'):
        i=int(el.attrib['level'])
        if i not in (1,2,3,4,5):continue
        winners=int(el.findtext('number-of-winners'))
        total=Decimal(el.findtext('win-value'))
        if winners>0 and total>0:prizes[('6','5+1','5','4','3')[i-1]]=str((total/winners).quantize(Decimal('.01')))
    return record('uk',d,main,extra,UK,prizes)

def strip_tags(s):return html.unescape(re.sub(r'<[^>]+>','',s)).strip()
def canada_records(b):
    s=decode(b)
    d=re.search(r'id="dateAffichee">([0-9-]+)</div>',s)
    nums=re.search(r'<div class="numeros tirageClassique">(.*?)</div>',s,re.S)
    if not d or not nums:raise ValueError('Canada result structure changed')
    main=re.findall(r'<span class="num">\s*(\d+)\s*</span>',nums[1])
    extra=re.findall(r'<span class="num complementaire">\s*(\d+)\s*</span>',nums[1])
    prizes={}
    for row in re.findall(r'<tr class="lqZoneCategorieLot">(.*?)</tr>',s.split('lqZoneVentesTotales')[0],re.S):
        cat=re.search(r'<td class="description sur3col">(.*?)</td>',row,re.S)
        value=re.search(r'<td class="valeurLot sur3col">(.*?)</td>',row,re.S)
        if cat and value:
            t=strip_tags(cat[1]).replace('/6','').replace('+C','+1')
            raw=strip_tags(value[1]);v=amount(raw)
            if 'gratuite' in raw.lower():prizes[t]='FREE'
            elif v and Decimal(v)>0:prizes[t]=v
    return [record('ca',d[1],main,extra,CA,prizes)]

def italy_records(b,url):
    out=[]
    for row in re.findall(r'<tr>(.*?)</tr>',decode(b),re.S):
        d=re.search(r'<time dateTime="([0-9-]+)"',row)
        main=re.search(r'<td class="dt-nums">(.*?)</td>',row,re.S)
        extra=re.search(r'<td class="dt-bonus">(.*?)</td>',row,re.S)
        if not (d and main and extra):continue
        m=re.findall(r'\d+',strip_tags(main[1]));e=re.findall(r'\d+',strip_tags(extra[1]))
        # Jolly first, optional SuperStar second (never count the latter).
        r=record('it',d[1],m,e[:1],url);r['secondary']=True;out.append(r)
    if not out:raise ValueError('Italy archive structure changed')
    return out

PL_ARCHIVE='https://raw.githubusercontent.com/gagolews/teaching-data/master/other/lotto.csv'
def poland_history(b):
    out=[]
    rows=csv.DictReader(line for line in decode(b).splitlines() if not line.startswith('#'))
    for r in rows:
        day=date(int(r['year']),int(r['month']),int(r['day'])).isoformat()
        d=record('pl',day,[r[f'n{i}'] for i in range(1,7)],[],PL_ARCHIVE);d['secondary']=True;out.append(d)
    if not out:raise ValueError('empty Poland archive')
    # In 1965–1991 the historical file can have two distinct draws on one date.
    # This application uses one draw per date; omit both rather than silently choose.
    from collections import Counter
    counts=Counter(r['day'] for r in out)
    return [r for r in out if counts[r['day']]==1]

def poland_records(b):
    out=[]
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>',decode(b),re.S):
        m=re.findall(r'<span class="result-winnumbers">\s*(\d+)\s*</span>',row)
        if not m:continue
        d=re.search(r'(\d+)<sup>[^<]+</sup> ([A-Za-z]+) (\d{4})',row)
        if not d:raise ValueError('Poland date structure changed')
        day=datetime.strptime(' '.join(d.groups()),'%d %B %Y').date().isoformat()
        r=record('pl',day,m,[],GAMES['pl'].source);r['secondary']=True;out.append(r)
    if not out:raise ValueError('Poland archive structure changed')
    return out

def oz_records(b,url):
    s=re.sub(r'<style\b[^>]*>.*?</style>','',decode(b),flags=re.S|re.I);out=[]
    blocks=re.split(r'<h4>',s)[1:]
    for block in blocks:
        head=block.split('</h4>')[0]
        d=re.search(r'(\d{1,2} [A-Za-z]+ \d{4})',strip_tags(head))
        n=re.search(r'Draw\s+(\d+)',head)
        if not (d and n):continue
        day=datetime.strptime(d[1],'%d %B %Y').date().isoformat()
        m=re.findall(r'class="results-number-set__number--ns1[^"]*"[^>]*>\s*(\d+)\s*</div>',block)
        e=re.findall(r'class="results-number-set__number--ns2[^"]*"[^>]*>\s*(\d+)\s*</div>',block)
        if not m:continue
        prizes={}
        if day>=GAMES['oz'].since:
            tab=re.search(r'<table data-id="lotteryDrawDivisionsTable".*?</table>',block,re.S)
            if tab:
                for row in re.findall(r'<tr>(.*?)</tr>',tab[0],re.S):
                    cells=[strip_tags(x) for x in re.findall(r'<td[^>]*>(.*?)</td>',row,re.S)]
                    if len(cells)!=4 or not cells[0].isdigit():continue
                    i=int(cells[0]);v=amount(cells[2].replace(',',''))
                    if 1<=i<=7 and v and Decimal(v)>0:prizes[('7','6+1','6','5+1','5','4','3+1')[i-1]]=v
        r=record('oz',day,m,e,url,prizes);r['remote_id']=int(n[1]);out.append(r)
    if not out:raise ValueError('Oz Lotto archive structure changed')
    return out

def collect(key,full=True,earliest=None):
    if key in NY:
        base=f'https://data.ny.gov/resource/{NY[key]}.json'
        return ny_records(key,fetch(base+'?'+urllib.parse.urlencode({'$limit':5000 if full else 30,'$order':'draw_date DESC'})))
    if key in ('de','ej'):return german_records(key,fetch(GAMES[key].source))
    if key=='em':
        ids=FDJ_IDS if full else FDJ_IDS[:1]
        out=[]
        for i in ids: out.extend(fdj_records(fetch(FDJ_BASE+i)))
        return out
    if key=='uk':
        out=uk_records(fetch(UK))
        try:out.append(uk_latest_prizes(fetch(UK_XML)))
        except Exception:pass # actual numbers still valid, no estimated payout on missing data
        return out
    if key=='ca':
        page=fetch(CA);out=canada_records(page)
        # Public date selector returns a small rolling list; recover recent missed draws.
        days=re.findall(r'<div class="dateTirage">([0-9-]+)</div>',decode(page))
        for d in sorted(set(days),reverse=True)[1:4]:
            url=CA+'?'+urllib.parse.urlencode({'widget':'resultats','action':'detailles','noproduit':'212','date':d})
            try:
                rows=canada_records(fetch(url))
                if rows[0]['day']==d:out.extend(rows)
            except Exception:pass
        return out
    if key=='pl':
        out=poland_records(fetch(GAMES[key].source))
        if full:
            try:out.extend(poland_history(fetch(PL_ARCHIVE)))
            except Exception:pass
        return out
    if key=='it':
        year=datetime.now().year; url=GAMES[key].source
        out=italy_records(fetch(f'{url}/{year}'),f'{url}/{year}')
        # Gradual archive backfill, one year per hourly cycle.
        prior=int(earliest['day'][:4])-1 if earliest else year-1
        if prior>=1997:
            try:out.extend(italy_records(fetch(f'{url}/{prior}'),f'{url}/{prior}'))
            except Exception:pass
        return out
    if key=='oz':
        url=GAMES[key].source;out=oz_records(fetch(url),url)
        n=(earliest or min(out,key=lambda r:r['day'])).get('remote_id')
        if n and n>1:
            for i in range(n-1,max(0,n-3),-1):
                try:
                    link=f'{url}/draw/{i}';rows=oz_records(fetch(link),link)
                    if any(r['remote_id']==i for r in rows):out.extend(r for r in rows if r['remote_id']==i)
                except Exception:pass
        return out
    raise ValueError('manual source')

def import_csv(key,content,source):
    if not source.startswith('https://'):raise ValueError('Укажите HTTPS-ссылку на официальный результат.')
    out=[]
    for r in csv.DictReader(decode(content).splitlines()):
        prizes=json.loads(r.get('prizes') or '{}')
        if not isinstance(prizes,dict) or any(not isinstance(k,str) or not isinstance(v,str) or (v!='FREE' and amount(v) is None) for k,v in prizes.items()):raise ValueError('invalid prizes')
        d=record(key,r['date'],r['main'].split(),(r.get('extra') or '').split(),source,prizes);d['manual']=True;out.append(d)
    if not out:raise ValueError('Пустой CSV.')
    return out
