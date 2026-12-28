import os,tempfile,unittest
from datetime import datetime,timezone,timedelta
from games import *
from storage import Store
from model import train,random_ticket,select
from sources import ny_records,german_records,fdj_records,record,import_csv,uk_records,canada_records
from bot import result_message
UTC=timezone.utc

class Test(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.s=Store(self.temp.name+'/test.db')
        self.now=datetime(2026,12,28,8,tzinfo=UTC)
    def tearDown(self):self.temp.cleanup()
    def test_all_games(self):
        for g in GAMES.values():
            with self.subTest(g=g.key):
                t=random_ticket(g);validate_ticket(g,t['main'],t['extra'])
                r=self.s.ensure(g.key,self.now);self.assertLess(r['created'],r['cutoff'])
                self.assertEqual(self.s.ensure(g.key,self.now)['ai'],r['ai'])
    def test_reject_duplicate_and_range(self):
        g=GAMES['ej']
        for m,e in [([1]*5,[1,2]),([1,2,3,4,51],[1,2]),([1,2,3,4,5],[2,2]),([1,2,3,4,5],[0,2])]:
            with self.assertRaises(ValueError):validate_ticket(g,m,e)
    def test_german_zero(self):self.assertEqual(validate_ticket(GAMES['de'],[1,2,3,4,5,6],[0])[1],[0])
    def test_bonus_not_selected(self):
        with self.assertRaises(ValueError):validate_ticket(GAMES['ca'],[1,2,3,4,5,6],[7])
    def test_ticket_and_duplicate(self):
        r=self.s.ensure('pb',self.now);t=random_ticket(GAMES['pb'])
        self.assertTrue(self.s.put(1,'pb',r['day'],t,r['created']+1))
        self.assertFalse(self.s.put(1,'pb',r['day'],t,r['created']+2))
        self.assertEqual(self.s.ticket(1,'pb',r['day']),t)
        self.assertIsNone(self.s.ticket(2,'pb',r['day']))
    def test_cutoff(self):
        r=self.s.ensure('pb',self.now)
        with self.assertRaises(ValueError):self.s.put(1,'pb',r['day'],r['ai'],r['cutoff'])
    def test_result_blocks_ticket(self):
        r=self.s.ensure('pb',self.now)
        d=record('pb',r['day'],r['ai']['main'],r['ai']['extra'],'https://example.test')
        when=datetime.fromtimestamp(r['scheduled'],UTC)+timedelta(hours=1)
        self.s.save_draws('pb',[d],when)
        with self.assertRaises(ValueError):self.s.put(1,'pb',r['day'],r['ai'],r['created']+1)
    def test_future_and_premature(self):
        d=record('pb','2026-12-30',[1,2,3,4,5],[1],'https://example.test')
        with self.assertRaises(ValueError):self.s.save_draws('pb',[d],self.now)
    def test_notify_and_reopen(self):
        r=self.s.ensure('pb',self.now);t=r['ai'];self.s.put(1,'pb',r['day'],t,r['created']+1)
        d=record('pb',r['day'],t['main'],t['extra'],'https://example.test')
        self.s.save_draws('pb',[d],datetime.fromtimestamp(r['scheduled'],UTC)+timedelta(hours=1))
        self.assertEqual(len(self.s.pending()),1)
        self.assertIn('Ничья',result_message(GAMES['pb'],r,d,t))
        self.assertEqual(self.s.stats()['n'],1)
        self.assertEqual(self.s.stats()['ai_prizes'],1)
        self.s.sent(1,'pb',r['day'])
        self.assertEqual(Store(self.s.path).pending(),[])
    def test_conflict(self):
        a=record('pb','2026-12-26',[1,2,3,4,5],[1],'https://example.test')
        b=record('pb','2026-12-26',[2,3,4,5,6],[1],'https://example.test')
        self.assertEqual(self.s.save_draws('pb',[a],self.now),(1,0))
        self.assertEqual(self.s.save_draws('pb',[b],self.now),(0,1))
        self.assertEqual(self.s.draw('pb','2026-12-26')['main'],a['main'])
    def test_prize_update(self):
        d=record('ej','2026-12-25',[1,2,3,4,5],[1,2],'https://example.test')
        self.s.save_draws('ej',[d],self.now)
        d['prizes']={'2+1':'12.50'}
        self.s.save_draws('ej',[d],self.now)
        self.assertEqual(self.s.draw('ej',d['day'])['prizes']['2+1'],'12.50')
    def test_prizes(self):
        self.assertEqual(prize(GAMES['pb'],'4+1',{})[1],'50000')
        self.assertIsNone(prize(GAMES['mm'],'0+1',{})[1])
        self.assertIsNone(prize(GAMES['ej'],'4+2',{})[1])
        self.assertEqual(tier(GAMES['ca'],5,1),'5+1')
        self.assertIsNone(tier(GAMES['ej'],2,0))
        self.assertEqual(tier(GAMES['em'],2,0),'2+0')
        self.assertEqual(tier(GAMES['oz'],3,2),'3+1')
    def test_no_lookahead(self):
        g=GAMES['pb'];future=record('pb','2026-12-30',[1,2,3,4,5],[1],'https://example.test')
        self.assertEqual(train(g,[],'2026-12-28'),train(g,[future],'2026-12-28'))
    def test_bonus_match(self):
        g=GAMES['ca'];m,e=match(g,{'main':[1,2,3,4,5,6],'extra':[]},{'main':[1,2,3,4,5,7],'extra':[6]})
        self.assertEqual((m,e),(5,1))
    def test_ny_parser(self):
        rows=ny_records('pb',b'[{"draw_date":"2026-12-26T00:00:00","winning_numbers":"01 02 03 04 05 06","double_play_winning_numbers":"10 11 12 13 14 15"}]')
        self.assertEqual(rows[0]['extra'],[6])
    def test_csv_import(self):
        d=import_csv('pl',b'date,main,extra,prizes\n2026-12-26,1 2 3 4 5 6,,{}\n','https://example.test')[0]
        self.assertTrue(d['manual']);self.assertEqual(d['extra'],[])
    def test_forget(self):
        r=self.s.ensure('pb',self.now);self.s.put(1,'pb',r['day'],r['ai'],r['created']+1)
        self.s.forget(1);self.assertEqual(self.s.tickets(1),[]);self.assertFalse(self.s.opted(1))
    def test_mute(self):
        self.s.user(1);self.assertTrue(self.s.opted(1));self.s.notify(1,False);self.assertFalse(self.s.opted(1))
    def test_timezone(self):
        # US Monday evening appears Tuesday in Poland, date stays US draw date.
        day,when,lock=next_round(GAMES['pb'],self.now)
        self.assertEqual(day,'2026-12-28');self.assertEqual(when.astimezone(ZoneInfo('Europe/Warsaw')).day,29)
    def test_old_formats(self):
        d=record('mm','2014-01-03',[1,2,3,4,75],[15],'https://example.test')
        self.assertEqual(train(GAMES['mm'],[d],'2026-12-28')[2]['history'],0)
    def test_public_history_no_fake_historical_predictions(self):
        old=record('pl','2026-12-26',[1,2,3,4,5,6],[],'https://example.test')
        self.s.save_draws('pl',[old],self.now)
        self.assertEqual(self.s.public_history()[1],0)
        r=self.s.ensure('pl',self.now)
        rows,total=self.s.public_history('pl')
        self.assertEqual(total,1);self.assertFalse(rows[0]['evaluated'])
        self.assertEqual(self.s.stats('pl')['pending'],1)
        self.assertEqual(self.s.stats('pl')['n'],0)
    def test_public_history_and_rates(self):
        import bot
        previous=bot.DB;bot.DB=self.s
        try:
            r=self.s.ensure('pb',self.now)
            t=r['ai']
            d=record('pb',r['day'],t['main'],t['extra'],'https://example.test')
            self.s.save_draws('pb',[d], datetime.fromtimestamp(r['scheduled'],UTC)+timedelta(hours=1))
            rows,total=self.s.public_history('pb')
            self.assertEqual(total,1);self.assertTrue(rows[0]['evaluated'])
            self.assertEqual(self.s.stats('pb')['ai_jackpots'],1)
            text,kb=bot.history_card('pb',0)
            self.assertIn('Факт:',text);self.assertIn('Записано:',text)
            self.assertIn('100.0%',bot.stats_text('pb'))
            detail,kb=bot.ai_detail('pb',r['day'],'pb',0)
            self.assertIn('Случайный контроль',detail)
            self.assertTrue(all(len(b.callback_data.encode())<=64 for row in kb.inline_keyboard for b in row))
        finally:bot.DB=previous
    def test_history_pages(self):
        for k in GAMES:self.s.ensure(k,self.now)
        a,n=self.s.public_history(offset=0,limit=5)
        b,m=self.s.public_history(offset=5,limit=5)
        self.assertEqual((n,m,len(a),len(b)),(10,10,5,5))
        self.assertFalse({(x['game'],x['day']) for x in a}&{(x['game'],x['day']) for x in b})
if __name__=='__main__':unittest.main(verbosity=2)
