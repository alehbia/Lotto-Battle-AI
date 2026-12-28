"""Lotto Battle AI Telegram app: purely virtual, free beta."""
import asyncio,logging,os,time
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton as B, InlineKeyboardMarkup as K, BotCommand
from telegram.ext import Application,CommandHandler,CallbackQueryHandler,MessageHandler,filters,ContextTypes
from telegram.error import Forbidden,RetryAfter,TelegramError
from games import GAMES,validate_ticket,match,tier,prize
from model import NAMES,random_ticket
from storage import Store
from sources import collect,import_csv,record

BASE=Path(__file__).resolve().parent
load_dotenv(BASE/'.env')
logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
for name in ('httpx','httpcore'):logging.getLogger(name).setLevel(logging.WARNING)
log=logging.getLogger('lotto')
ADMIN=int(os.getenv('ADMIN_ID','0'))
DISPLAY_TZ=ZoneInfo(os.getenv('DISPLAY_TZ','Europe/Warsaw'))
SYNC_INTERVAL=max(1800,int(os.getenv('SYNC_SECONDS','3600')))
ADMIN_ALERT_MIN=max(1,int(os.getenv('ADMIN_ALERT_MIN_MATCHES','1')))
DB=None
UTC=timezone.utc

def db():return DB
def utcnow():return datetime.now(UTC)
def dt(t):return datetime.fromtimestamp(t,UTC).astimezone(DISPLAY_TZ).strftime('%d.%m.%Y %H:%M %Z')
def balls(t):return ' '.join(f'{x:02}' for x in t['main'])+('  |  '+' '.join(f'{x:02}' for x in t['extra']) if t['extra'] else '')
def main_menu():
    return K([[B('🎰 Выбрать лотерею',callback_data='games')],[B('🎟 Мои ставки',callback_data='mine'),B('📈 Статистика ИИ',callback_data='stats')],[B('📜 История ИИ',callback_data='hist:all:0')],[B('📚 Последние тиражи',callback_data='results'),B('🌐 Источники',callback_data='sources')],[B('🔔 Уведомления',callback_data='notify'),B('ℹ️ Правила',callback_data='about')]])
def games_menu(action='g'):
    return K([[B(g.name,callback_data=f'{action}:{k}')] for k,g in GAMES.items()]+[[B('⬅️ Главное меню',callback_data='home')]])
BACK=K([[B('⬅️ Главное меню',callback_data='home')]])
def home():
    return ('🎰 LOTTO BATTLE AI\n\n'
      'Человек против ИИ. Сравни свои числа с экспериментальной моделью и реальными результатами.\n\n'
      '🎟 Только виртуальные ставки. Бесплатно. Без покупок билетов, денежных призов и вывода средств.\n'
      'Случайные тиражи нельзя надёжно предсказывать.')
def source_text(k):
    g=GAMES[k];s=db().summary(k);status=db().source_status(k)
    mode=('авто, независимый источник' if k in ('it','pl') else 'автоматически') if g.automatic else 'ручная загрузка администратором'
    health=(' · '+status['message']+' · '+dt(status['checked']) if status else ' · ещё не проверен')
    return f'{g.name}: {mode}\n{ s["n"] } тиражей'+(f' · {s["first"]} — {s["last"]}' if s['n'] else '')+health
def game_card(k,u):
    g=GAMES[k]; r=db().ensure(k)
    t=db().ticket(u,k,r['day']);s=db().summary(k)
    text=(f'{g.name}\n\n📅 Дата тиража: {r["day"]} (местная дата лотереи)\n'
          f'Ориентировочное время/закрытие реального тиража: {dt(r["scheduled"])}\n'
          f'Виртуальные ставки до: {dt(r["cutoff"])}\n'
          f'🤖 Числа модели: {balls(r["ai"])}\n'
          f'Сохранено: {dt(r["created"])}\n'
          f'Модель: {NAMES[r["model"]["kind"]]} · {r["model"]["history"]} совместимых тиражей\n\n'
          f'👤 Твои числа: {balls(t) if t else "ещё не выбраны"}\n'
          f'Архив: {s["n"]} тиражей.\n'
          f'Шанс основного джекпота на одну случайную линию: 1 к {g.odds:,}.\n'
          'Время ориентировочное, праздничные переносы возможны. Ставка виртуальная.')
    if g.key=='uk':text+='\nТолько первый раунд; второй не моделируется.'
    if g.key=='ca':text+='\nТолько Classic; Gold Ball не моделируется.'
    if k in ('it','pl'):text+='\nРезультаты из независимого каталога; сверяй с официальным оператором.'
    if k=='pl':text+='\nАрхив с пробелами: 1957–2016 (даты с двойными тиражами исключены) и недавние тиражи, если доступны.'
    if not g.automatic:text+='\n⚠️ Для этой лотереи результат вводит администратор. Уведомление только после ввода.'
    if not s['n']:text+='\nИстория пока недоступна: используется случайная модель.'
    kb=[]
    if not t:kb += [[B('✍️ Ввести свои числа',callback_data=f'enter:{k}:{r["day"]}')],[B('🎲 Случайные числа',callback_data=f'random:{k}:{r["day"]}')]]
    kb += [[B('📊 Статистика ИИ',callback_data=f'stat:{k}'),B('📜 История ИИ',callback_data=f'hist:{k}:0')],[B('📚 Последние результаты',callback_data=f'r:{k}')],[B('⬅️ Лотереи',callback_data='games'),B('🏠 Меню',callback_data='home')]]
    return text,K(kb)
def result_message(g,r,d,user_ticket=None):
    if not r or not d:return 'Результат ещё не поступил.'
    def line(label,t):
        m,e=match(g,t,d);p,_=prize(g,tier(g,m,e),d)
        return f'{label}: {balls(t)}\nСовпадения: {m} основных'+(f' + {e} дополнительных' if g.extra_count else '')+f'\n{p}',m+e
    a,aa=line('🤖 ИИ',r['ai'])
    text=f'🎯 {g.name} · {d["day"]}\n\n🔢 Фактически: {balls(d)}\n\n{a}'
    if user_ticket is not None:
        b,bb=line('👤 Ты',user_ticket)
        text+=f'\n\n{b}\n\n'+('🏆 У тебя больше совпадений!' if bb>aa else '🤖 У модели больше совпадений.' if bb<aa else '🤝 Ничья по числу совпадений.')
    text+='\n\n'+(('Введено администратором: ' if d.get('manual') else 'Независимый источник (сверяй с оператором): ' if d.get('secondary') else 'Источник: ')+d['source']+'\n')+'Виртуальная проверка. Суммы ориентировочные, до налогов; при отсутствии данных — не считаются.'
    return text
def stats_text(k=None):
    s=db().stats(k)
    n=s['n']
    def rate(x):
        return f'{x}/{n} ({100*x/n:.1f}%)' if n else f'{x}/0 (пока нет данных)'
    title=GAMES[k].name if k else 'Все 10 лотерей'
    return (f'📊 Статистика ИИ — {title}\n\n'
        f'📝 Всего зафиксировано прогнозов: {s["total"]}\n'
        f'✅ Проверено после тиража: {n}\n'
        f'⏳ Без результата: {s["pending"]}\n'
        +(f'⚠️ Некорректных/непроверяемых: {s["invalid"]}\n' if s['invalid'] else '')
        +f'\n🎯 Как часто угадывает ИИ:\n'
        f'• Хотя бы 1 число: {rate(s["ai_any"])}\n'
        f'• Хотя бы 2 числа: {rate(s["ai_two"])}\n'
        f'• Хотя бы 3 числа: {rate(s["ai_three"])}\n'
        f'• Хотя бы 4 числа: {rate(s["ai_four"])}\n'
        f'• Ни одного: {rate(s["ai_zero"])}\n'
        f'• Призовая категория: {rate(s["ai_prizes"])}\n'
        f'• Джекпот: {rate(s["ai_jackpots"])}\n\n'
        f'🤖 ИИ против случайного выбора\n'
        f'Совпадений: {s["ai_hits"]} / {s["baseline_hits"]}\n'
        f'Призовых комбинаций: {s["ai_prizes"]} / {s["baseline_prizes"]}\n'
        f'ИИ впереди: {s["ai_better"]} · контроль впереди: {s["baseline_better"]} · ничьих: {s["ties"]}\n\n'
        'Проценты считаются по завершённым виртуальным ставкам. Показаны основные и дополнительные совпадения вместе; пороги накопительные. '
        'Архив старых реальных тиражей не является историей прогнозов ИИ. Случайные лотереи не предсказываются надёжно.')
def stats_menu(k=None):
    return K([[B('📜 Смотреть историю прогнозов',callback_data=f'hist:{k or "all"}:0')],[B('🎰 Статистика по лотереям',callback_data='statgames')],[B('🏠 Меню',callback_data='home')]])
def history_card(k,page):
    page=max(0,min(100000,page));rows,total=db().public_history(k,page*5,5)
    pages=max(1,(total+4)//5)
    if page>=pages:
        page=pages-1;rows,total=db().public_history(k,page*5,5)
    scope=k or 'all'
    text='📜 Открытая история ИИ — '+(GAMES[k].name if k else 'все лотереи')+f'\nСтраница {page+1}/{pages} · записей {total}\n\n'
    kb=[]
    if not rows:text+='Пока нет сохранённых прогнозов. Они появятся после запуска фоновой проверки. Старые розыгрыши не выдаются за прогнозы.'
    for r in rows:
        g=GAMES[r['game']];d=r['result']
        text+=f'{g.name} · {r["day"]}\n🤖 {balls(r["ai"])}\nЗаписано: {dt(r["created"])}\n'
        if r['evaluated']:
            m,e=match(g,r['ai'],d);t=tier(g,m,e)
            text+=f'🔢 Факт: {balls(d)}\nСовпало: {m} осн.'+(f' + {e} доп.' if g.extra_count else '')+(' · призовая категория' if t else ' · без приза')+'\n'
        elif d:text+='⚠️ Не включён в статистику: результат невалиден.\n'
        else:text+='⏳ Результат ещё не поступил.\n'
        text+='\n'
        kb.append([B(f'Детали · {g.name} {r["day"]}',callback_data=f'airec:{r["game"]}:{r["day"]}:{scope}:{page}')])
    nav=[]
    if page>0:nav.append(B('⬅️ Предыдущие',callback_data=f'hist:{scope}:{page-1}'))
    if page+1<pages:nav.append(B('Следующие ➡️',callback_data=f'hist:{scope}:{page+1}'))
    if nav:kb.append(nav)
    kb.extend([[B('📊 Статистика',callback_data=f'stat:{k}' if k else 'stats'),B('🎰 По лотереям',callback_data='histgames')],[B('🏠 Меню',callback_data='home')]])
    return text,K(kb)
def ai_detail(k,day,scope,page):
    r=db().round(k,day);d=db().draw(k,day);g=GAMES[k]
    if not r:raise ValueError('Прогноз не найден.')
    text=(result_message(g,r,d) if d else f'{g.name} · {day}\n🤖 Прогноз: {balls(r["ai"])}\n⏳ Ожидается результат.')
    text+=f'\n\n🕒 Прогноз записан: {dt(r["created"])}\nПриём до: {dt(r["cutoff"])}\nМетод: {NAMES[r["model"]["kind"]]}\n🎲 Случайный контроль: {balls(r["baseline"])}'
    if d:
        m,e=match(g,r['baseline'],d);text+=f'\nСовпадения контроля: {m} осн.'+(f' + {e} доп.' if g.extra_count else '')
    return text,K([[B('⬅️ История ИИ',callback_data=f'hist:{scope}:{page}')],[B('🏠 Меню',callback_data='home')]])
def is_private(u):return u.effective_chat is not None and u.effective_chat.type=='private'
async def start(update:Update,context:ContextTypes.DEFAULT_TYPE):
    if not is_private(update):return
    db().user(update.effective_user.id);context.user_data.pop('entry',None)
    await update.message.reply_text(home(),reply_markup=main_menu())
async def menu(update:Update,context:ContextTypes.DEFAULT_TYPE):
    if not is_private(update):return
    q=update.callback_query;await q.answer()
    u=q.from_user.id;db().user(u);context.user_data.pop('entry',None)
    a=q.data.split(':');action=a[0]
    try:
        if action=='home':text,kb=home(),main_menu()
        elif action=='games':text,kb='Выбери лотерею. Все ставки виртуальные.',games_menu()
        elif action=='results':text,kb='Выбери лотерею для просмотра последних результатов.',games_menu('r')
        elif action=='g' and len(a)==2:text,kb=await asyncio.to_thread(game_card,a[1],u)
        elif action=='r' and len(a)==2:
            k=a[1];g=GAMES[k];rows=db().latest(k,8)
            text=g.name+' · последние результаты\n\n'+('\n'.join(f'{r["day"]}: {balls(r)}' for r in rows) if rows else 'Нет загруженных результатов.')+'\n\nИсточник: '+g.source
            kb=K([[B('⬅️ Лотерея',callback_data=f'g:{k}'),B('🏠 Меню',callback_data='home')]])
        elif action in ('enter','random') and len(a)==3:
            _,k,day=a;g=GAMES[k];r=db().round(k,day)
            if not r or time.time()>=r['cutoff'] or db().draw(k,day):raise ValueError('Этот тираж закрыт. Выбери следующий.')
            if action=='random':
                if not db().put(u,k,day,random_ticket(g)):raise ValueError('Ты уже сохранил ставку на этот тираж.')
                text,kb=await asyncio.to_thread(game_card,k,u)
            else:
                context.user_data['entry']=(k,day)
                text=f'✍️ Введи {g.count} разных чисел от 1 до {g.maximum} через пробел.'
                if g.user_extra:text+=f'\nЗатем символ | и {g.user_extra} доп. число(а) от {g.extra_min} до {g.extra_max}.'
                text+='\nПример: '+balls({'main':list(range(1,g.count+1)),'extra':list(range(g.extra_min,g.extra_min+g.user_extra))})+'\n\nОдна неизменяемая виртуальная комбинация на тираж. /cancel — отменить.'
                kb=K([[B('⬅️ Отмена',callback_data=f'g:{k}')]])
        elif action=='mine':
            rows=db().tickets(u)
            text='🎟 Мои последние ставки\n\n'
            for t in rows:
                d=db().draw(t['game'],t['day']);g=GAMES[t['game']]
                info='ожидается результат'
                if d:
                    m,e=match(g,t['data'],d);info=f'{m}+{e}, '+('призовая категория' if tier(g,m,e) else 'без приза')
                text+=f'{g.name} · {t["day"]}\n{balls(t["data"])}\n{info}\n\n'
            if not rows:text+='У тебя пока нет ставок.'
            kb=K([[B(f'{GAMES[t["game"]].name} {t["day"]}',callback_data=f'detail:{t["game"]}:{t["day"]}')] for t in rows[:8]]+[[B('🏠 Меню',callback_data='home')]])
        elif action=='detail' and len(a)==3:
            _,k,day=a;t=db().ticket(u,k,day)
            if not t:raise ValueError('Ставка не найдена.')
            text=result_message(GAMES[k],db().round(k,day),db().draw(k,day),t);kb=K([[B('⬅️ Мои ставки',callback_data='mine')]])
        elif action=='stats':text,kb=stats_text(),stats_menu()
        elif action=='statgames':text,kb='Выбери лотерею для статистики ИИ.',games_menu('stat')
        elif action=='stat' and len(a)==2:text,kb=stats_text(a[1]),stats_menu(a[1])
        elif action=='histgames':text,kb='Выбери лотерею для истории ИИ.',games_menu('hist0')
        elif action=='hist0' and len(a)==2:text,kb=history_card(a[1],0)
        elif action=='hist' and len(a)==3:text,kb=history_card(None if a[1]=='all' else a[1],int(a[2]))
        elif action=='airec' and len(a)==5:text,kb=ai_detail(a[1],a[2],a[3],int(a[4]))
        elif action=='sources':
            text='🌐 Источники и состояние\n\n'+'\n\n'.join(source_text(k) for k in GAMES)
            kb=BACK
        elif action=='notify':
            enabled=db().opted(u);text='🔔 Уведомления: '+('включены' if enabled else 'выключены')+'\nПосле завершения виртуальной ставки. Без рекламных рассылок.'
            kb=K([[B('Включить',callback_data='on'),B('Выключить',callback_data='off')],[B('🏠 Меню',callback_data='home')]])
        elif action in ('on','off'):
            db().notify(u,action=='on');text='Уведомления '+('включены' if action=='on' else 'выключены');kb=BACK
        elif action=='about':
            text='ℹ️ Правила\nБесплатная виртуальная симуляция. Одна ставка на игру и дату. Числа после сохранения не меняются. Тиражи независимы. Никаких реальных ставок или платежей.\nХраним Telegram ID, числа и настройки. /forget удаляет твои ставки и ID. /cancel отменяет ввод.\nЕсли результат или сумма не подтверждены — не выдумываем их. Сравнение по числу совпавших шаров, призовые категории отдельно.';kb=BACK
        else:text,kb='Команда не найдена.',BACK
    except (ValueError,KeyError) as e:text,kb=str(e),BACK
    await q.edit_message_text(text[:4000],reply_markup=kb,disable_web_page_preview=True)
async def receive(update:Update,context:ContextTypes.DEFAULT_TYPE):
    if not is_private(update):return
    entry=context.user_data.get('entry')
    if not entry:return
    k,day=entry;u=update.effective_user.id
    try:
        a=update.message.text.replace(',',' ').split('|')
        if len(a)>2:raise ValueError('Не более одного символа |.')
        m=[int(x) for x in a[0].split()];e=[int(x) for x in a[1].split()] if len(a)==2 else []
        m,e=validate_ticket(GAMES[k],m,e)
        ok=db().put(u,k,day,{'main':m,'extra':e})
        context.user_data.pop('entry',None)
        await update.message.reply_text('✅ Ставка сохранена: '+balls({'main':m,'extra':e}) if ok else 'Ставка уже была сохранена.',reply_markup=main_menu())
    except ValueError as ex:await update.message.reply_text('Проверь числа: '+str(ex)+'\nПовтори ввод или /cancel.')
async def cancel(update,context):
    if is_private(update):
        context.user_data.pop('entry',None);await update.message.reply_text('Ввод отменён.',reply_markup=main_menu())
async def forget(update,context):
    if is_private(update):
        db().forget(update.effective_user.id);context.user_data.clear();await update.message.reply_text('Твой ID, ставки и настройки удалены. /start — начать заново.')
async def admin(update,context):
    if not is_private(update) or update.effective_user.id!=ADMIN:return
    await update.message.reply_text('Админ\n/sync — проверка источников в фоне\n/import KEY HTTPS_URL — подпись к CSV (date,main,extra,prizes)\nКоды: '+', '.join(GAMES)+'\n/admin — этот экран.\n\n'+'\n'.join(source_text(k) for k in GAMES))
async def sync_cmd(update,context):
    if not is_private(update) or update.effective_user.id!=ADMIN:return
    context.application.bot_data['sync_event'].set();await update.message.reply_text('Запрошена проверка. Статус — «Источники».')
async def files(update,context):
    if not is_private(update) or update.effective_user.id!=ADMIN:return
    msg=update.message;args=(msg.caption or '').split(maxsplit=2)
    if len(args)!=3 or args[0]!='/import' or args[1] not in GAMES:return
    k,url=args[1:];doc=msg.document
    if doc.file_size and doc.file_size>2_000_000:return await msg.reply_text('CSV слишком большой (макс. 2 МБ).')
    try:
        f=await doc.get_file();data=bytes(await f.download_as_bytearray())
        if len(data)>2_000_000:raise ValueError('CSV too large')
        rows=import_csv(k,data,url)
        added,conflicts=await asyncio.to_thread(db().save_draws,k,rows)
        db().status(k,not conflicts,f'импорт: +{added}, конфликтов {conflicts}')
        await msg.reply_text(f'Импорт завершён: +{added}, конфликтов {conflicts}. Уведомления отправятся при следующем цикле.')
    except Exception as e:await msg.reply_text('Импорт не выполнен: '+str(e)[:250])
async def collect_one(k):
    try:
        full=db().summary(k)['n']<500
        rows=await asyncio.to_thread(collect,k,full,db().earliest(k))
        if not rows:raise ValueError('empty source')
        added,conflicts=await asyncio.to_thread(db().save_draws,k,rows)
        latest=db().summary(k)['last']
        from datetime import date,timedelta
        stale=(utcnow().astimezone(ZoneInfo(GAMES[k].zone)).date()-date.fromisoformat(latest)).days>8 if latest else True
        db().status(k,not conflicts and not stale,f'ОК, +{added}' if not conflicts and not stale else f'данные запаздывают/конфликты: {conflicts}; +{added}')
        log.info('%s: +%s, conflicts %s',k,added,conflicts)
    except Exception as e:
        db().status(k,False,'недоступен: '+type(e).__name__)
        log.warning('%s: %s %s',k,type(e).__name__,str(e)[:200])
async def sync_all():
    sem=asyncio.Semaphore(3)
    async def one(k):
        async with sem:await collect_one(k)
    await asyncio.gather(*(one(k) for k,g in GAMES.items() if g.automatic))
async def notifications(app):
    for t in db().pending():
        k,day,u=t['game'],t['day'],t['user']
        r=db().round(k,day);d=db().draw(k,day)
        if not r or not d:continue
        try:
            await app.bot.send_message(u,result_message(GAMES[k],r,d,t['data']),disable_web_page_preview=True)
            db().sent(u,k,day);await asyncio.sleep(.2)
        except Forbidden:db().notify(u,False)
        except RetryAfter:break
        except TelegramError:log.warning('Notification failed; retry later')
    for k,day in db().admin_pending():
        r=db().round(k,day);d=db().draw(k,day);g=GAMES[k]
        m,e=match(g,r['ai'],d)
        if ADMIN and (m+e>=ADMIN_ALERT_MIN or tier(g,m,e)):
            try:await app.bot.send_message(ADMIN,result_message(g,r,d),disable_web_page_preview=True)
            except Forbidden:pass
            except TelegramError:break
        db().admin_sent(k,day)
async def worker(app):
    ev=app.bot_data['sync_event'];last=0
    while True:
        try:
            if time.monotonic()-last>=SYNC_INTERVAL or ev.is_set() or not last:
                ev.clear();await sync_all();last=time.monotonic()
            for k in GAMES:
                try:await asyncio.to_thread(db().ensure,k)
                except Exception as e:log.warning('Round %s: %s',k,type(e).__name__)
            await notifications(app)
        except asyncio.CancelledError:raise
        except Exception as e:log.warning('Worker: %s',type(e).__name__)
        try:await asyncio.wait_for(ev.wait(),timeout=60)
        except asyncio.TimeoutError:pass
async def startup(app):
    await app.bot.set_my_commands([BotCommand('start','Главное меню'),BotCommand('cancel','Отмена ввода'),BotCommand('forget','Удалить мои данные')])
    app.bot_data['sync_event']=asyncio.Event()
    app.bot_data['task']=asyncio.create_task(worker(app))
async def shutdown(app):
    t=app.bot_data.get('task')
    if t:
        t.cancel()
        try:await t
        except asyncio.CancelledError:pass
async def error(update,context):
    log.warning('Telegram handler: %s',type(context.error).__name__)
def main():
    global DB
    token=os.getenv('BOT_TOKEN','')
    if not token or ADMIN<=0:raise SystemExit('Создайте .env с BOT_TOKEN и ADMIN_ID.')
    DB=Store(BASE/'data'/'lotto.sqlite3')
    app=Application.builder().token(token).post_init(startup).post_stop(shutdown).build()
    for command,fn in [('start',start),('cancel',cancel),('forget',forget),('admin',admin),('sync',sync_cmd)]:
        app.add_handler(CommandHandler(command,fn))
    app.add_handler(CallbackQueryHandler(menu))
    app.add_handler(MessageHandler(filters.Document.ALL,files))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,receive))
    app.add_error_handler(error)
    log.info('Lotto Battle AI запущен. Виртуальный режим.')
    app.run_polling(allowed_updates=['message','callback_query'])
if __name__=='__main__':main()
