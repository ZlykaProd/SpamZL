import asyncio
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton

TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_UID = int(os.getenv("ADMIN_UID", "0"))
DEFAULT_ZONE = os.getenv("BOT_TZ", "Europe/Moscow")
BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("DB_PATH", str(BASE / "autochatzl.db")))
db = sqlite3.connect(DB_PATH)
db.execute("PRAGMA journal_mode=WAL")
db.execute("CREATE TABLE IF NOT EXISTS licenses (key TEXT PRIMARY KEY, uid INTEGER UNIQUE)")
db.execute("""CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
 chat_id INTEGER NOT NULL, body TEXT NOT NULL, next_run REAL NOT NULL,
 hour INTEGER NOT NULL, minute INTEGER NOT NULL, zone TEXT NOT NULL,
 days TEXT NOT NULL, repeat INTEGER NOT NULL, active INTEGER DEFAULT 1
)""")
db.execute("""CREATE TABLE IF NOT EXISTS logs (
 id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, job_id INTEGER,
 created REAL, result TEXT
)""")
db.execute("CREATE TABLE IF NOT EXISTS prefs (uid INTEGER PRIMARY KEY, zone TEXT NOT NULL)")
db.execute("CREATE TABLE IF NOT EXISTS templates (uid INTEGER, name TEXT, body TEXT, PRIMARY KEY(uid,name))")
db.execute("CREATE TABLE IF NOT EXISTS revoked_keys (key TEXT PRIMARY KEY)")
db.commit()

def import_keys():
    path = BASE / "keys.txt"
    if not path.exists():
        return 0
    values = [(line.strip().upper(), line.strip().upper())
              for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    before = db.total_changes
    db.executemany("INSERT OR IGNORE INTO licenses(key) SELECT ? WHERE NOT EXISTS (SELECT 1 FROM revoked_keys WHERE key=?)", values)
    db.commit()
    return db.total_changes - before

dp = Dispatcher()
menu = ReplyKeyboardMarkup(keyboard=[
 [KeyboardButton(text="🔑 Активировать ключ")],
 [KeyboardButton(text="🔑 Активировать ключ")],
 [KeyboardButton(text="➕ Новое задание"), KeyboardButton(text="📋 Мои задания")],
 [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="📊 Статистика")],
 [KeyboardButton(text="📚 Шаблоны"), KeyboardButton(text="❔ Помощь")],
 [KeyboardButton(text="🔑 Активировать ключ")],
 [KeyboardButton(text="💬 Связаться с поддержкой")],
 [KeyboardButton(text="💬 Связаться с поддержкой")]
], resize_keyboard=True)

locked_menu = ReplyKeyboardMarkup(keyboard=[
 [KeyboardButton(text="🔑 Активировать ключ")],
 [KeyboardButton(text="🔒 Новое задание"), KeyboardButton(text="🔒 Мои задания")],
 [KeyboardButton(text="🔒 Статистика"), KeyboardButton(text="🔒 Шаблоны")],
 [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="❔ Помощь")]
], resize_keyboard=True)

class Wizard(StatesGroup):
    license = State()
    chat = State()
    body = State()
    when = State()
    days = State()
    confirm = State()

def licensed(uid):
    return db.execute("SELECT 1 FROM licenses WHERE uid=?", (uid,)).fetchone() is not None

def get_zone(uid):
    row = db.execute("SELECT zone FROM prefs WHERE uid=?", (uid,)).fetchone()
    return ZoneInfo(row[0] if row else DEFAULT_ZONE)

async def has_access(bot, uid, chat_id):
    try:
        chat = await bot.get_chat(chat_id)
        if chat.type not in ("group", "supergroup", "channel"):
            return False
        member = await bot.get_chat_member(chat_id, uid)
        self_member = await bot.get_chat_member(chat_id, bot.id)
        return (member.status in ("creator", "administrator")
                and self_member.status == "administrator"
                and (chat.type != "channel" or self_member.can_post_messages))
    except Exception:
        return False

def next_occurrence(hour, minute, zone, days, after):
    local = datetime.fromtimestamp(after, ZoneInfo(zone))
    for offset in range(9):
        candidate = (local + timedelta(days=offset)).replace(
            hour=hour, minute=minute, second=0, microsecond=0)
        if candidate.timestamp() > after and str(candidate.isoweekday()) in days:
            return candidate.timestamp()
    raise ValueError("No matching weekday")

@dp.message(F.text == "💬 Связаться с поддержкой", F.chat.type == "private")
@dp.message(Command("support"), F.chat.type == "private")
async def support(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("💬 Поддержка: @YaZlyka", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Написать в поддержку", url="https://t.me/YaZlyka")]]))

@dp.message(F.text == "🔑 Активировать ключ", F.chat.type == "private")
@dp.message(Command("activate"), F.chat.type == "private")
async def activation_menu(m: Message, state: FSMContext):
    await state.clear()
    if licensed(m.from_user.id):
        return await m.answer("💎 Premium уже активирован.", reply_markup=menu)
    await state.set_state(Wizard.license)
    await m.answer("Введите ключ активации.")

def menu_help():
    return ("/start — главное меню и активация\n"
            "/profile — UID и Premium\n"
            "/activate — активация ключа\n"
            "/support — поддержка @YaZlyka\n"
            "/tz Europe/Moscow — часовой пояс\n"
            "/check CHAT_ID — проверить права\n"
            "/pause ID /resume ID /delete ID — управление заданиями\n"
            "/edit ID новый текст — изменить сообщение\n"
            "/template имя текст — сохранить шаблон\n"
            "/templates — посмотреть шаблоны\n"
            "/history /stats — история и статистика\n"
            "/cancel — отменить создание\n"
            "Владелец: /admin /newkey /revoke КЛЮЧ /backup\n"
            "Рассылки доступны только администраторам собственных чатов.")

@dp.message(F.text == "💬 Связаться с поддержкой", F.chat.type == "private")
async def support(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("💬 Поддержка AutoChatZL: @YaZlyka", reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Написать @YaZlyka", url="https://t.me/YaZlyka")]]))

@dp.message(Command("cancel"), F.chat.type == "private")
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Отменено.", reply_markup=menu if licensed(m.from_user.id) else locked_menu)

@dp.message(CommandStart(), F.chat.type == "private")
async def start(m: Message, state: FSMContext):
    await state.clear()
    if licensed(m.from_user.id):
        await m.answer("🍇 AutoChatZL Premium — активен навсегда!", reply_markup=menu)
    else:
        await m.answer("🍇 AutoChatZL — добро пожаловать!\n🔒 Premium не активирован. Нажмите кнопку активации.", reply_markup=locked_menu)

@dp.message(Command("activate"), F.chat.type == "private")
@dp.message(F.text == "🔑 Активировать ключ", F.chat.type == "private")
async def activation_menu(m: Message, state: FSMContext):
    await state.clear()
    if licensed(m.from_user.id):
        return await m.answer("💎 Ваш UID уже имеет бессрочный Premium.", reply_markup=menu)
    await state.set_state(Wizard.license)
    await m.answer("🔑 Введите ключ активации. /cancel — отмена.", reply_markup=locked_menu)

@dp.message(F.text.in_({"🔒 Новое задание", "🔒 Мои задания", "🔒 Статистика", "🔒 Шаблоны"}), F.chat.type == "private")
async def locked_button(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Для Premium-функций нажмите 🔑 Активировать ключ.", reply_markup=menu if licensed(m.from_user.id) else locked_menu)

@dp.message(F.text.in_({"👤 Профиль", "📊 Статистика", "📚 Шаблоны", "❔ Помощь"}), F.chat.type == "private")
async def shortcuts(m: Message, bot: Bot, state: FSMContext):
    await state.clear()
    mapping = {"👤 Профиль":"/profile", "📊 Статистика":"/stats", "📚 Шаблоны":"/templates", "❔ Помощь":"/help"}
    await commands(m, bot, command_text=mapping[m.text])

@dp.message(Command("help", "profile", "tz", "check", "pause", "resume",
                   "delete", "edit", "template", "templates", "history",
                   "stats", "admin", "newkey", "revoke", "backup"),
            F.chat.type == "private")
async def commands(m: Message, bot: Bot, command_text=None):
    uid = m.from_user.id
    parts = (command_text or m.text or "").split(maxsplit=2)
    cmd = parts[0].split("@")[0].removeprefix("/")
    args = parts[1:]
    if cmd == "help":
        return await m.answer(menu_help())
    if cmd == "profile":
        return await m.answer(f"👤 UID: {uid}\n💎 Premium: {'навсегда' if licensed(uid) else 'не активирован'}")
    if cmd in ("admin", "newkey", "revoke", "backup"):
        if uid != ADMIN_UID or not ADMIN_UID:
            return await m.answer("Нет доступа.")
        if cmd == "admin":
            total, used = db.execute("SELECT count(*), count(uid) FROM licenses").fetchone()
            return await m.answer(f"👑 Ключей: {total}; активировано: {used}; свободно: {total-used}")
        if cmd == "newkey":
            key = "ZL-" + secrets.token_hex(16).upper()
            db.execute("INSERT INTO licenses(key) VALUES(?)", (key,))
            db.commit()
            return await m.answer("Новый бессрочный ключ:\n" + key)
        if cmd == "revoke":
            if not args:
                return await m.answer("Пример: /revoke ZL-...")
            key = args[0].strip().upper()
            db.execute("INSERT OR IGNORE INTO revoked_keys VALUES(?)", (key,))
            n = db.execute("DELETE FROM licenses WHERE key=?", (key,)).rowcount
            db.commit()
            return await m.answer("Отозвано: " + str(n))
        if cmd == "backup":
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "backup.db"
                with sqlite3.connect(path) as output:
                    db.backup(output)
                await m.answer_document(FSInputFile(path))
            return
    if not licensed(uid):
        return await m.answer("Сначала нажмите 🔑 Активировать ключ")
    try:
        if cmd == "tz" and args:
            value = str(ZoneInfo(args[0]))
            db.execute("INSERT OR REPLACE INTO prefs VALUES(?,?)", (uid, value))
            db.commit()
            return await m.answer("Часовой пояс новых заданий: " + value)
        if cmd == "check" and args:
            ok = await has_access(bot, uid, int(args[0]))
            return await m.answer("✅ Доступ разрешён" if ok else "❌ Требуются права администратора у вас и бота")
        if cmd == "template" and len(args) == 2:
            if len(args[1]) > 4096:
                return await m.answer("Текст слишком длинный.")
            db.execute("INSERT OR REPLACE INTO templates VALUES(?,?,?)",
                       (uid, args[0][:40], args[1]))
            db.commit()
            return await m.answer("✅ Шаблон сохранён")
        if cmd == "templates":
            rows = db.execute("SELECT name, body FROM templates WHERE uid=? LIMIT 20", (uid,)).fetchall()
            return await m.answer("\n".join(f"{name}: {body[:100]}" for name, body in rows) or "Шаблонов пока нет")
        if cmd == "stats":
            sent = db.execute("SELECT count(*) FROM logs WHERE uid=? AND result='OK'", (uid,)).fetchone()[0]
            failed = db.execute("SELECT count(*) FROM logs WHERE uid=? AND result!='OK'", (uid,)).fetchone()[0]
            active = db.execute("SELECT count(*) FROM jobs WHERE uid=? AND active=1", (uid,)).fetchone()[0]
            return await m.answer(f"📊 Отправлено: {sent}; ошибок: {failed}; активных заданий: {active}")
        if cmd == "history":
            rows = db.execute("SELECT job_id, created, result FROM logs WHERE uid=? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
            return await m.answer("\n".join(f"#{i}: {datetime.fromtimestamp(t, get_zone(uid)):%d.%m %H:%M} {r}" for i,t,r in rows) or "История пуста")
        if cmd in ("pause", "resume", "delete", "edit") and args:
            job_id = int(args[0])
            job = db.execute("SELECT chat_id, hour, minute, zone, days, repeat FROM jobs WHERE id=? AND uid=?", (job_id, uid)).fetchone()
            if not job:
                return await m.answer("Задание не найдено.")
            if cmd == "pause":
                db.execute("UPDATE jobs SET active=0 WHERE id=?", (job_id,))
            elif cmd == "delete":
                db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            elif cmd == "edit":
                if len(args) != 2 or not (1 <= len(args[1]) <= 4096):
                    return await m.answer("Используйте /edit ID новый текст")
                db.execute("UPDATE jobs SET body=? WHERE id=?", (args[1], job_id))
            else:
                if not await has_access(bot, uid, job[0]):
                    return await m.answer("Нет прав администратора в чате.")
                due = (next_occurrence(job[1], job[2], job[3], job[4], time.time())
                       if job[5] else max(time.time()+60,
                       db.execute("SELECT next_run FROM jobs WHERE id=?", (job_id,)).fetchone()[0]))
                db.execute("UPDATE jobs SET next_run=?, active=1 WHERE id=?", (due, job_id))
            db.commit()
            return await m.answer("✅ Изменения сохранены")
    except (ValueError, IndexError, ZoneInfoNotFoundError):
        return await m.answer("Проверьте аргументы команды. /help")
    await m.answer(menu_help())

@dp.message(F.text == "🔑 Активировать ключ", F.chat.type == "private")
async def activation_menu(m: Message, state: FSMContext):
    await state.clear()
    if licensed(m.from_user.id):
        return await m.answer("💎 Premium уже активирован навсегда.", reply_markup=menu)
    await state.set_state(Wizard.license)
    await m.answer("🔑 Введите ключ активации. /cancel — отмена.")

@dp.message(Wizard.license, F.chat.type == "private", F.text)
async def activate(m: Message, state: FSMContext):
    uid = m.from_user.id
    if not licensed(uid):
        try:
            row = db.execute("UPDATE licenses SET uid=? WHERE key=? AND uid IS NULL",
                             (uid, m.text.strip().upper().replace("–", "-").replace("—", "-")) )
            db.commit()
        except sqlite3.IntegrityError:
            return await m.answer("К этому UID уже привязан ключ.")
        if not row.rowcount:
            return await m.answer("❌ Ключ неверный или уже привязан к другому UID.")
    await state.clear()
    await m.answer("💎 Premium активирован навсегда! Один ключ — один UID.", reply_markup=menu)

@dp.message(F.text == "➕ Новое задание", F.chat.type == "private")
async def create(m: Message, state: FSMContext):
    if not licensed(m.from_user.id):
        return await m.answer("Нажмите 🔑 Активировать ключ.")
    if db.execute("SELECT count(*) FROM jobs WHERE uid=?", (m.from_user.id,)).fetchone()[0] >= 20:
        return await m.answer("Максимум 20 заданий.")
    await state.set_state(Wizard.chat)
    await m.answer("Введите числовой ID группы или канала. Вы и бот должны быть администраторами. /cancel — отмена.")

@dp.message(Wizard.chat, F.chat.type == "private", F.text)
async def choose_chat(m: Message, state: FSMContext, bot: Bot):
    if not licensed(m.from_user.id):
        await state.clear()
        return await m.answer("🔒 Активируйте Premium.", reply_markup=menu)
    try:
        chat_id = int(m.text.strip())
    except ValueError:
        return await m.answer("Введите числовой ID.")
    if not await has_access(bot, m.from_user.id, chat_id):
        return await m.answer("Нет прав для отправки в этот чат.")
    await state.update_data(chat_id=chat_id)
    await state.set_state(Wizard.body)
    await m.answer("Введите текст сообщения (до 4096 символов).")

@dp.message(Wizard.body, F.chat.type == "private", F.text)
async def choose_body(m: Message, state: FSMContext):
    if not licensed(m.from_user.id):
        await state.clear()
        return await m.answer("🔒 Активируйте Premium.", reply_markup=menu)
    if len(m.text) > 4096:
        return await m.answer("Слишком длинное сообщение.")
    await state.update_data(body=m.text)
    await state.set_state(Wizard.when)
    await m.answer(f"Укажите дату и время: ГГГГ-ММ-ДД ЧЧ:ММ\nЧасовой пояс: {get_zone(m.from_user.id)}")

@dp.message(Wizard.when, F.chat.type == "private", F.text)
async def choose_date(m: Message, state: FSMContext):
    if not licensed(m.from_user.id):
        await state.clear()
        return await m.answer("🔒 Активируйте Premium.", reply_markup=menu)
    try:
        local = datetime.strptime(m.text, "%Y-%m-%d %H:%M").replace(tzinfo=get_zone(m.from_user.id))
        due = local.timestamp()
        if due < time.time() + 30:
            return await m.answer("Укажите будущее время.")
    except ValueError:
        return await m.answer("Формат: 2027-01-15 18:30")
    await state.update_data(next_run=due, hour=local.hour, minute=local.minute,
                            zone=str(get_zone(m.from_user.id)))
    await state.set_state(Wizard.days)
    await m.answer("Повторять? Напишите 0 — один раз, 1 — ежедневно, либо 1,3,5 — пн/ср/пт.")

@dp.message(Wizard.days, F.chat.type == "private", F.text)
async def choose_days(m: Message, state: FSMContext):
    if not licensed(m.from_user.id):
        await state.clear()
        return await m.answer("🔒 Активируйте Premium.", reply_markup=menu)
    raw = m.text.strip()
    if raw == "0":
        repeat, days = 0, "1234567"
    elif raw == "1":
        repeat, days = 1, "1234567"
    else:
        values = raw.split(",")
        if not values or any(len(x) != 1 or x not in "1234567" for x in values):
            return await m.answer("Введите 0, 1 или дни формата 1,3,5")
        repeat, days = 1, "".join(sorted(set(values)))
    await state.update_data(repeat=repeat, days=days)
    data = await state.get_data()
    await state.set_state(Wizard.confirm)
    await m.answer(f"👁 Предпросмотр:\n\n{data['body']}\n\nНапишите ДА для сохранения, /cancel — отмена.")

@dp.message(Wizard.confirm, F.chat.type == "private", F.text)
async def save_job(m: Message, state: FSMContext, bot: Bot):
    if m.text.strip().upper() != "ДА":
        return await m.answer("Введите ДА или /cancel.")
    data = await state.get_data()
    uid = m.from_user.id
    if not licensed(uid) or not await has_access(bot, uid, data["chat_id"]):
        await state.clear()
        return await m.answer("Доступ к чату или лицензия потеряны.")
    db.execute("""INSERT INTO jobs(uid,chat_id,body,next_run,hour,minute,zone,days,repeat)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
               (uid, data["chat_id"], data["body"], data["next_run"], data["hour"],
                data["minute"], data["zone"], data["days"], data["repeat"]))
    db.commit()
    await state.clear()
    await m.answer("✅ Задание создано.", reply_markup=menu)

@dp.message(F.text == "📋 Мои задания", F.chat.type == "private")
async def jobs(m: Message):
    if not licensed(m.from_user.id):
        return await m.answer("Сначала нажмите 🔑 Активировать ключ")
    rows = db.execute("SELECT id,chat_id,next_run,zone,active FROM jobs WHERE uid=? ORDER BY id DESC LIMIT 20",
                      (m.from_user.id,)).fetchall()
    result = []
    for job_id, chat_id, when, zone, active in rows:
        result.append(f"#{job_id} | чат {chat_id} | {datetime.fromtimestamp(when, ZoneInfo(zone)):%d.%m.%Y %H:%M} | {'🟢' if active else '⏸'}")
    await m.answer("\n".join(result) or "Заданий пока нет.")

async def worker(bot: Bot):
    while True:
        row = db.execute("""SELECT id,uid,chat_id,body,next_run,hour,minute,zone,days,repeat
                            FROM jobs WHERE active=1 AND next_run<=?
                            ORDER BY next_run LIMIT 1""", (time.time(),)).fetchone()
        if row is None:
            await asyncio.sleep(5)
            continue
        job_id, uid, chat_id, body, due, hour, minute, zone, days, repeat = row
        now = time.time()
        # Claim before network work to avoid repeated sends on long requests.
        db.execute("UPDATE jobs SET active=0 WHERE id=? AND next_run=?", (job_id, due))
        db.commit()
        try:
            if not licensed(uid) or not await has_access(bot, uid, chat_id):
                raise PermissionError("Лицензия или права доступа отсутствуют")
            last = db.execute("""SELECT max(l.created) FROM logs l JOIN jobs j ON l.job_id=j.id
                                 WHERE j.chat_id=? AND l.result='OK'""", (chat_id,)).fetchone()[0]
            if last is not None and last > now - 300:
                postpone = max(now + 300, last + 300)
                db.execute("UPDATE jobs SET next_run=?, active=1 WHERE id=?", (postpone, job_id))
                db.commit()
                continue
            await bot.send_message(chat_id, body)
            db.execute("INSERT INTO logs(uid,job_id,created,result) VALUES(?,?,?,'OK')", (uid,job_id,time.time()))
            if repeat:
                next_run = next_occurrence(hour, minute, zone, days, time.time())
                db.execute("UPDATE jobs SET next_run=?, active=1 WHERE id=?", (next_run, job_id))
        except Exception as exc:
            db.execute("INSERT INTO logs(uid,job_id,created,result) VALUES(?,?,?,?)",
                       (uid, job_id, time.time(), "ERROR: " + str(exc)[:150]))
            try:
                await bot.send_message(uid, f"⚠️ Задание #{job_id} остановлено: {str(exc)[:100]}")
            except Exception:
                pass
        db.commit()

async def main():
    import_keys()
    if not TOKEN:
        raise RuntimeError("Установите BOT_TOKEN")
    print(f"Новых ключей загружено: {import_keys()}")
    bot = Bot(TOKEN)
    task = asyncio.create_task(worker(bot))
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await bot.session.close()
        db.close()

if __name__ == "__main__":
    import sys
    if "--import-keys" in sys.argv:
        print(f"Новых ключей импортировано: {import_keys()}")
    else:
        asyncio.run(main())
