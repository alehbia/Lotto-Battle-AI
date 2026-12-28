"""Read-only live feed smoke test, uses a disposable database (no Telegram token)."""
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from sources import collect
from games import GAMES
from storage import Store

def main():
    with TemporaryDirectory() as tmp:
        store=Store(tmp+'/test.sqlite3')
        def check(key):
            try:
                rows=collect(key);added,conflicts=store.save_draws(key,rows)
                s=store.summary(key)
                r=store.ensure(key)
                print(f'{key}: {s["n"]} dates; {s["first"]} — {s["last"]}; conflicts={conflicts}; next {r["day"]}; model={r["model"]["kind"]}',flush=True)
                return True
            except Exception as e:
                print(f'{key}: ERROR {type(e).__name__}: {e}',flush=True);return False
        with ThreadPoolExecutor(max_workers=4) as p:results=list(p.map(check,GAMES))
        print(f'Live sources: {sum(results)}/{len(results)}; stored dates: {sum(store.summary(k)["n"] for k in GAMES)}')
        if not all(results):raise SystemExit(1)
if __name__=='__main__':main()
