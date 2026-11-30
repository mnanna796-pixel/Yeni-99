import asyncio
import html
import json
import logging
import os
import random
import time
from datetime import datetime, timedelta

import aiohttp
import aiosqlite
from aiohttp import web
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatMemberStatus, ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import CommandStart, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import (BotCommand, InlineKeyboardButton, KeyboardButton,
                           ReplyKeyboardMarkup)
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ==========================================
# ⚙️ KONFİQURASİYA
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise SystemExit("❌ BOT_TOKEN mühit dəyişəni təyin edilməyib!")

ADMIN_ID = int(os.getenv("ADMIN_ID", "9068477963"))
CHANNEL_ID = os.getenv("CHANNEL_ID", "-1003723372949")
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/XmarketAz")
DB_PATH = os.getenv("DB_PATH", "xmarket.db")

REF_BONUS = 5.0
BONUS_MIN, BONUS_MAX = 1, 50
AD_REWARD = 2.0
AD_PACKAGES = {"5": (5, 15.0), "10": (10, 25.0), "20": (20, 40.0)}
CATEGORIES = {"smm_acc": "👤 Sosial Media Hesabları", "game": "🎮 Oyun Hesabları", "number": "📞 Sanal Nömrələr"}
STATUS_TEXT = {"pending": "🕓 Gözləyir", "completed": "✅ Təhvil verildi", "rejected": "❌ Rədd edildi",
               "processing": "⚙️ İcra olunur", "partial": "◐ Qismən tamamlandı"}

# SMM panel (API v2) — dəyərlər yalnız mühit dəyişənlərindən oxunur
SMM_API_URL = os.getenv("SMM_API_URL", "").strip().rstrip("/")
SMM_API_KEY = os.getenv("SMM_API_KEY", "").strip()
SMM_COIN_RATE = float(os.getenv("SMM_COIN_RATE", "1"))
SMM_CHECK_INTERVAL = int(os.getenv("SMM_CHECK_INTERVAL", "300"))
if SMM_API_URL and not SMM_API_URL.endswith("/api/v2"):
    SMM_API_URL += "/api/v2"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("xmarket")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(events_isolation=SimpleEventIsolation())
user_router = Router(name="user")
admin_router = Router(name="admin")
fallback_router = Router(name="fallback")

# ==========================================
# 🔘 DÜYMƏ MƏTNLƏRİ
# ==========================================
B_PROFILE = "👤 Profilim"
B_BONUS = "🎁 Günlük Bonus"
B_MARKET = "🛒 Market"
B_TASKS = "📋 Görevlər"
B_AD = "📢 Reklam Ver"
B_REF = "👥 Dost Dəvəti"
B_PROMO = "🎟 Promo Kod"
B_SUPPORT = "💬 Dəstək"
B_BALANCE = "💰 Balans"
B_ADMIN = "🛡 Admin Paneli"
B_CANCEL = "❌ Ləğv et"


def h(text) -> str:
    return html.escape(str(text)) if text is not None else ""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def fmt(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def parse_amount(text: str):
    try:
        val = float((text or "").replace(",", ".").strip())
        return val if 0 < val < 1e9 else None
    except ValueError:
        return None


def parse_int(text: str):
    try:
        val = int((text or "").strip())
        return val if val > 0 else None
    except ValueError:
        return None


# ==========================================
# 📝 VƏZİYYƏTLƏR (FSM)
# ==========================================
class PromoState(StatesGroup):
    code = State()


class SupportState(StatesGroup):
    message = State()


class AdState(StatesGroup):
    title = State()
    link = State()
    chat_id = State()


class AdminProductState(StatesGroup):
    name = State()
    price = State()


class AdminTaskState(StatesGroup):
    title = State()
    link = State()
    chat_id = State()
    reward = State()
    max_users = State()


class AdminPromoState(StatesGroup):
    code = State()
    amount = State()
    limit = State()


class AdminOrderState(StatesGroup):
    delivery = State()


class AdminReplyState(StatesGroup):
    text = State()


class AdminUserState(StatesGroup):
    user_id = State()
    amount = State()


class BroadcastState(StatesGroup):
    text = State()


class SmmOrderState(StatesGroup):
    link = State()
    quantity = State()


class AdminSmmState(StatesGroup):
    api_id = State()
    name = State()
    price = State()
    min_qty = State()
    max_qty = State()


# ==========================================
# 🗄️ VERİLƏNLƏR BAZASI
# ==========================================
def connect():
    return aiosqlite.connect(DB_PATH, timeout=30)


async def fetchone(sql, params=()):
    async with connect() as db:
        async with db.execute(sql, params) as c:
            return await c.fetchone()


async def fetchall(sql, params=()):
    async with connect() as db:
        async with db.execute(sql, params) as c:
            return await c.fetchall()


async def execute(sql, params=()) -> int:
    async with connect() as db:
        c = await db.execute(sql, params)
        await db.commit()
        return c.rowcount


async def add_column(db, table, column, definition):
    async with db.execute(f"PRAGMA table_info({table})") as c:
        cols = [r[1] for r in await c.fetchall()]
    if column not in cols:
        await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


async def init_db():
    async with connect() as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, full_name TEXT, balance REAL DEFAULT 0.0,
            last_bonus TEXT, is_blocked INTEGER DEFAULT 0, referal_count INTEGER DEFAULT 0)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT, name TEXT, price REAL)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, product_id INTEGER,
            price REAL, status TEXT DEFAULT 'pending', created_at TEXT)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo (
            code TEXT PRIMARY KEY, amount REAL, usage_limit INTEGER, used INTEGER DEFAULT 0)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_uses (
            code TEXT, user_id INTEGER, PRIMARY KEY (code, user_id))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, link TEXT, chat_id TEXT,
            reward REAL, max_users INTEGER, current_users INTEGER DEFAULT 0,
            status TEXT DEFAULT 'approved', creator_id INTEGER)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS task_completions (
            user_id INTEGER, task_id INTEGER, PRIMARY KEY (user_id, task_id))""")

        await add_column(db, "users", "referred_by", "INTEGER")
        await add_column(db, "users", "ref_paid", "INTEGER DEFAULT 0")
        await add_column(db, "users", "joined_at", "TEXT")
        await add_column(db, "orders", "product_name", "TEXT")
        await add_column(db, "orders", "delivery", "TEXT")
        await add_column(db, "tasks", "price", "REAL DEFAULT 0")
        await add_column(db, "tasks", "created_at", "TEXT")
        await add_column(db, "orders", "link", "TEXT")
        await add_column(db, "orders", "quantity", "INTEGER")
        await db.execute("""CREATE TABLE IF NOT EXISTS smm_services (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, price_per_1000 REAL,
            min_qty INTEGER, max_qty INTEGER)""")
        await db.execute("UPDATE products SET category = 'smm_acc' WHERE category = 'smm'")
        await add_column(db, "smm_services", "api_service_id", "TEXT")
        await add_column(db, "orders", "api_order_id", "TEXT")

        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, full_name, joined_at) VALUES (?, ?, ?)",
            (ADMIN_ID, "Admin", now_str()))
        await db.commit()


async def ensure_user(user: types.User, referred_by=None) -> bool:
    """Returns True if the user was newly created."""
    rows = await execute(
        "INSERT OR IGNORE INTO users (user_id, full_name, referred_by, joined_at) VALUES (?, ?, ?, ?)",
        (user.id, user.full_name, referred_by, now_str()))
    if not rows:
        await execute("UPDATE users SET full_name = ? WHERE user_id = ?", (user.full_name, user.id))
    return bool(rows)


async def get_balance(user_id: int) -> float:
    row = await fetchone("SELECT balance FROM users WHERE user_id = ?", (user_id,))
    return row[0] if row else 0.0


async def pay_referral(user_id: int):
    """Referal bonusu yalnız dəvət olunan kanala qoşulduqdan sonra verilir (1 dəfə)."""
    async with connect() as db:
        async with db.execute("SELECT referred_by FROM users WHERE user_id = ? AND ref_paid = 0", (user_id,)) as c:
            row = await c.fetchone()
        if not row or not row[0]:
            return
        ref_id = row[0]
        c = await db.execute("UPDATE users SET ref_paid = 1 WHERE user_id = ? AND ref_paid = 0", (user_id,))
        if not c.rowcount:
            return
        await db.execute("UPDATE users SET balance = balance + ?, referal_count = referal_count + 1 WHERE user_id = ?",
                         (REF_BONUS, ref_id))
        await db.commit()
    await safe_send(ref_id, f"🎉 Yeni dəvət! Dostunuz qoşuldu. <b>+{fmt(REF_BONUS)} Coin</b> qazandınız.")


# ==========================================
# ✅ YOXLAMALAR
# ==========================================
class IsAdmin(Filter):
    async def __call__(self, event) -> bool:
        return event.from_user is not None and event.from_user.id == ADMIN_ID


_sub_cache: dict[int, float] = {}


async def check_sub(chat_id, user_id) -> bool:
    try:
        member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
    except Exception as e:
        log.warning("get_chat_member uğursuz (%s, %s): %s", chat_id, user_id, e)
        return False
    if member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
        return False
    if member.status == ChatMemberStatus.RESTRICTED:
        return bool(getattr(member, "is_member", False))
    return True


async def check_main_sub(user_id: int) -> bool:
    if user_id == ADMIN_ID:
        return True
    if _sub_cache.get(user_id, 0) > time.time():
        return True
    ok = await check_sub(CHANNEL_ID, user_id)
    if ok:
        _sub_cache[user_id] = time.time() + 120
    return ok


async def bot_is_admin_in(chat_ref: str):
    """Returns (chat_id_str, title) if the bot is admin in the chat, else None."""
    ref = chat_ref.strip()
    if ref.lstrip("-").isdigit():
        ref = int(ref)
    elif not ref.startswith("@"):
        ref = "@" + ref.split("/")[-1]
    try:
        chat = await bot.get_chat(ref)
        me = await bot.get_chat_member(chat.id, bot.id)
    except Exception as e:
        log.info("Chat yoxlanışı uğursuz (%s): %s", chat_ref, e)
        return None
    if me.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR):
        return None
    return str(chat.id), chat.title or str(chat.id)


async def safe_send(chat_id, text, **kwargs):
    try:
        return await bot.send_message(chat_id, text, **kwargs)
    except Exception as e:
        log.info("Mesaj göndərilmədi (%s): %s", chat_id, e)


async def safe_edit(callback: types.CallbackQuery, text, reply_markup=None):
    try:
        await callback.message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            await callback.message.answer(text, reply_markup=reply_markup)


# ==========================================
# 🎛️ KLAVİATURALAR
# ==========================================
def kb_btn(text):
    return KeyboardButton(text=text)


def main_menu(user_id):
    kb = [
        [kb_btn(B_PROFILE), kb_btn(B_BONUS)],
        [kb_btn(B_MARKET), kb_btn(B_TASKS)],
        [kb_btn(B_AD), kb_btn(B_REF)],
        [kb_btn(B_PROMO), kb_btn(B_SUPPORT)],
        [kb_btn(B_BALANCE)],
    ]
    if user_id == ADMIN_ID:
        kb.append([kb_btn(B_ADMIN)])
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


def cancel_kb():
    return ReplyKeyboardMarkup(keyboard=[[kb_btn(B_CANCEL)]], resize_keyboard=True)


def sub_kb():
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📢 Kanala qoşul", url=CHANNEL_URL))
    b.row(InlineKeyboardButton(text="✅ Yoxla", callback_data="check_sub"))
    return b.as_markup()


def market_kb():
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📱 Sosial Media", callback_data="cat_smm"))
    b.row(InlineKeyboardButton(text=CATEGORIES["game"], callback_data="cat_game"))
    b.row(InlineKeyboardButton(text=CATEGORIES["number"], callback_data="cat_number"))
    return b.as_markup()


def social_kb():
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="👤 Hesab Al", callback_data="cat_smm_acc"))
    b.row(InlineKeyboardButton(text="📈 SMM Panel (izləyici, bəyənmə...)", callback_data="smm_panel"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="back_market"))
    return b.as_markup()


def ad_packages_kb():
    b = InlineKeyboardBuilder()
    for key, (users, price) in AD_PACKAGES.items():
        b.row(InlineKeyboardButton(text=f"{users} nəfər - {fmt(price)} Coin", callback_data=f"pkg_{key}"))
    return b.as_markup()


def admin_kb():
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📊 Statistika", callback_data="adm_stats"))
    b.row(InlineKeyboardButton(text="🛒 Məhsul Əlavə Et", callback_data="adm_add_prod"),
          InlineKeyboardButton(text="🗃 Məhsullar", callback_data="adm_prods"))
    b.row(InlineKeyboardButton(text="📈 SMM Xidməti Əlavə Et", callback_data="adm_add_smm"),
          InlineKeyboardButton(text="📈 SMM Xidmətləri", callback_data="adm_smms"))
    b.row(InlineKeyboardButton(text="🔎 Panel Xidmətləri", callback_data="adm_panel_srv"),
          InlineKeyboardButton(text="💳 Panel Balansı", callback_data="adm_panel_bal"))
    b.row(InlineKeyboardButton(text="🔄 SMM Statuslarını Yoxla", callback_data="adm_smm_check"))
    b.row(InlineKeyboardButton(text="📋 Sistem Tapşırığı Yarat", callback_data="adm_add_task"),
          InlineKeyboardButton(text="🗂 Tapşırıqlar", callback_data="adm_tasks"))
    b.row(InlineKeyboardButton(text="📢 Gözləyən Reklamlar", callback_data="adm_ads"))
    b.row(InlineKeyboardButton(text="📦 Sifarişlər", callback_data="adm_orders"))
    b.row(InlineKeyboardButton(text="🎟 Promo Yarat", callback_data="adm_promo"),
          InlineKeyboardButton(text="🎫 Promolar", callback_data="adm_promos"))
    b.row(InlineKeyboardButton(text="👤 İstifadəçi İdarəsi", callback_data="adm_user"))
    b.row(InlineKeyboardButton(text="📣 Hamıya Mesaj", callback_data="adm_broadcast"))
    return b.as_markup()


def back_admin_kb():
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🔙 Admin Paneli", callback_data="adm_home"))
    return b.as_markup()


def ad_approve_kb(ad_id):
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="✅ Təsdiqlə", callback_data=f"ad_ok_{ad_id}"),
          InlineKeyboardButton(text="❌ Rədd et (Pulu qaytar)", callback_data=f"ad_no_{ad_id}"))
    return b.as_markup()


def order_kb(order_id):
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="✅ Təsdiqlə və təhvil ver", callback_data=f"ord_ok_{order_id}"),
          InlineKeyboardButton(text="❌ Rədd et (Pulu qaytar)", callback_data=f"ord_no_{order_id}"))
    return b.as_markup()


def reply_kb(user_id):
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="✍️ Cavab ver", callback_data=f"reply_{user_id}"))
    return b.as_markup()


# ==========================================
# 🛡 GİRİŞ NƏZARƏTİ (blok + kanal abunəliyi)
# ==========================================
class AccessMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user is None or user.is_bot:
            return
        is_cb = isinstance(event, types.CallbackQuery)
        if not is_cb and event.chat.type != "private":
            return
        is_start = not is_cb and (event.text or "").startswith("/start")

        row = await fetchone("SELECT is_blocked FROM users WHERE user_id = ?", (user.id,))
        if row and row[0] == 1 and user.id != ADMIN_ID:
            if is_cb:
                await event.answer("❌ Hesabınız bloklanıb.", show_alert=True)
            else:
                await event.answer("❌ Hesabınız bloklanıb.")
            return
        if is_start:
            return await handler(event, data)
        if not row:
            await ensure_user(user)
        if is_cb and event.data == "check_sub":
            return await handler(event, data)
        if not await check_main_sub(user.id):
            text = "📢 Botdan istifadə üçün əvvəlcə kanalımıza qoşulun:"
            if is_cb:
                await event.answer("❌ Əvvəlcə kanala qoşulun!", show_alert=True)
                await event.message.answer(text, reply_markup=sub_kb())
            else:
                await event.answer(text, reply_markup=sub_kb())
            return
        return await handler(event, data)


# ==========================================
# 🤖 START VƏ ABUNƏLİK
# ==========================================
@user_router.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    user = message.from_user
    args = (message.text or "").split()
    ref_id = None
    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_id = int(args[1][4:])
        except ValueError:
            ref_id = None
        if ref_id == user.id or not (ref_id and await fetchone("SELECT 1 FROM users WHERE user_id = ?", (ref_id,))):
            ref_id = None

    await ensure_user(user, referred_by=ref_id)

    if not await check_main_sub(user.id):
        return await message.answer("Salam! 👋 Botdan istifadə üçün kanalımıza qoşulun və <b>✅ Yoxla</b> düyməsinə basın:",
                                    reply_markup=sub_kb())
    await pay_referral(user.id)
    await message.answer(f"Salam, <b>{h(user.first_name)}</b>! 👋\nRəsmi Xmarket Botuna xoş gəldiniz.",
                         reply_markup=main_menu(user.id))


@user_router.callback_query(F.data == "check_sub")
async def check_sub_cb(callback: types.CallbackQuery):
    if await check_main_sub(callback.from_user.id):
        await pay_referral(callback.from_user.id)
        try:
            await callback.message.delete()
        except TelegramBadRequest:
            pass
        await callback.message.answer("✅ Təşəkkür edirik! Menyudan seçim edin:", reply_markup=main_menu(callback.from_user.id))
        await callback.answer()
    else:
        await callback.answer("❌ Siz hələ kanala qoşulmamısınız!", show_alert=True)


# ==========================================
# 📱 ƏSAS MENYU (istənilən vəziyyətdə işləyir)
# ==========================================
@user_router.message(F.text == B_CANCEL)
async def cancel_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Əməliyyat ləğv edildi.", reply_markup=main_menu(message.from_user.id))


@user_router.message(F.text == B_PROFILE)
async def profile_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    u = await fetchone("SELECT full_name, balance, referal_count, joined_at FROM users WHERE user_id = ?", (uid,))
    orders = (await fetchone("SELECT COUNT(*) FROM orders WHERE user_id = ?", (uid,)))[0]
    tasks = (await fetchone("SELECT COUNT(*) FROM task_completions WHERE user_id = ?", (uid,)))[0]
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📦 Sifarişlərim", callback_data="my_orders"))
    b.row(InlineKeyboardButton(text="📢 Reklamlarım", callback_data="my_ads"))
    await message.answer(
        f"👤 <b>Profilim</b>\n\n"
        f"📛 Ad: {h(u[0])}\n"
        f"🆔 ID: <code>{uid}</code>\n"
        f"💰 Balans: <b>{fmt(u[1])} Coin</b>\n"
        f"👥 Dəvət etdiyiniz: {u[2]} nəfər\n"
        f"📦 Sifarişlər: {orders}\n"
        f"📋 Tamamlanan görevlər: {tasks}\n"
        f"📅 Qeydiyyat: {h(u[3] or '-')}",
        reply_markup=b.as_markup())


@user_router.callback_query(F.data == "my_orders")
async def my_orders_cb(callback: types.CallbackQuery):
    rows = await fetchall("SELECT id, product_name, price, status, created_at FROM orders WHERE user_id = ? "
                          "ORDER BY id DESC LIMIT 10", (callback.from_user.id,))
    if not rows:
        return await callback.answer("Hələ sifarişiniz yoxdur.", show_alert=True)
    text = "📦 <b>Son sifarişləriniz:</b>\n\n"
    for r in rows:
        text += f"#{r[0]} | {h(r[1] or 'Məhsul')} | {fmt(r[2])} Coin | {STATUS_TEXT.get(r[3], r[3])}\n"
    await callback.message.answer(text)
    await callback.answer()


@user_router.callback_query(F.data == "my_ads")
async def my_ads_cb(callback: types.CallbackQuery):
    rows = await fetchall("SELECT id, title, current_users, max_users, status FROM tasks WHERE creator_id = ? "
                          "AND price > 0 ORDER BY id DESC LIMIT 10", (callback.from_user.id,))
    if not rows:
        return await callback.answer("Hələ reklamınız yoxdur.", show_alert=True)
    names = {"pending": "🕓 Təsdiq gözləyir", "approved": "🟢 Aktiv", "completed": "✅ Tamamlandı"}
    text = "📢 <b>Reklamlarınız:</b>\n\n"
    for r in rows:
        text += f"#{r[0]} | {h(r[1])} | {r[2]}/{r[3]} | {names.get(r[4], r[4])}\n"
    await callback.message.answer(text)
    await callback.answer()


@user_router.message(F.text == B_BALANCE)
async def balance_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    bal = await get_balance(message.from_user.id)
    await message.answer(f"💰 <b>Balansınız:</b> {fmt(bal)} Coin\n\n"
                         f"Coin qazanmaq üçün: 🎁 Günlük Bonus, 📋 Görevlər, 👥 Dost Dəvəti, 🎟 Promo Kod")


@user_router.message(F.text == B_BONUS)
async def bonus_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    now = datetime.now()
    async with connect() as db:
        async with db.execute("SELECT last_bonus FROM users WHERE user_id = ?", (uid,)) as c:
            row = await c.fetchone()
        if row and row[0]:
            try:
                next_time = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S") + timedelta(hours=24)
            except ValueError:
                next_time = now
            if now < next_time:
                left = next_time - now
                hours, rem = divmod(int(left.total_seconds()), 3600)
                return await message.answer(f"⏳ Bonusu artıq almısınız.\nNövbəti bonus: <b>{hours} saat {rem // 60} dəqiqə</b> sonra.")
        bonus = random.randint(BONUS_MIN, BONUS_MAX)
        c = await db.execute("UPDATE users SET balance = balance + ?, last_bonus = ? WHERE user_id = ? "
                             "AND (last_bonus IS NULL OR last_bonus = ?)",
                             (bonus, now.strftime("%Y-%m-%d %H:%M:%S"), uid, row[0] if row else None))
        await db.commit()
    if c.rowcount:
        await message.answer(f"🎁 Təbriklər! Bonusunuz: <b>{bonus} Coin</b>")
    else:
        await message.answer("⏳ Bonusu artıq almısınız.")


@user_router.message(F.text == B_REF)
async def ref_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    me = await bot.get_me()
    row = await fetchone("SELECT referal_count FROM users WHERE user_id = ?", (message.from_user.id,))
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    await message.answer(
        f"👥 <b>Dost Dəvəti</b>\n\nLinkiniz:\n<code>{link}</code>\n\n"
        f"Dostunuz botu açıb kanala qoşulduqda <b>{fmt(REF_BONUS)} Coin</b> qazanırsınız.\n"
        f"👥 Dəvət etdiyiniz: <b>{row[0] if row else 0}</b> nəfər")


@user_router.message(F.text == B_PROMO)
async def promo_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    await state.set_state(PromoState.code)
    await message.answer("🎟 Promo kodu yazın:", reply_markup=cancel_kb())


@user_router.message(F.text == B_SUPPORT)
async def support_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    await state.set_state(SupportState.message)
    await message.answer("💬 Mesajınızı yazın (şəkil də göndərə bilərsiniz). Admin tezliklə cavab verəcək:",
                         reply_markup=cancel_kb())


@user_router.message(F.text == B_MARKET)
async def open_market(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("🛍 Kateqoriya seçin:", reply_markup=market_kb())


@user_router.message(F.text == B_AD)
async def ad_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "📢 <b>Reklam Sifarişi</b>\n\n"
        "Kanalınız/qrupunuz Görevlər bölməsində yayımlanacaq və istifadəçilər qoşulacaq.\n"
        "Paket qiyməti <b>əvvəlcədən</b> balansdan çıxılır. Admin rədd etsə, pul geri qaytarılır.\n\n"
        "⚠️ Bot sizin kanalda/qrupda <b>admin</b> olmalıdır.\n\nPaket seçin:",
        reply_markup=ad_packages_kb())


@user_router.message(F.text == B_TASKS)
async def tasks_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    tasks = await fetchall(
        "SELECT id, title, reward, max_users, current_users FROM tasks "
        "WHERE status = 'approved' AND current_users < max_users AND (creator_id IS NULL OR creator_id != ?) "
        "AND id NOT IN (SELECT task_id FROM task_completions WHERE user_id = ?) ORDER BY id DESC LIMIT 30",
        (uid, uid))
    if not tasks:
        return await message.answer("📋 Hazırda sizin üçün aktiv görev yoxdur. Sonra yenidən yoxlayın!")
    text = "📋 <b>Aktiv Görevlər:</b>\nGörevlərə qoşularaq coin qazanın!\n\n"
    b = InlineKeyboardBuilder()
    for t in tasks:
        text += f"🔹 {h(t[1])} | 💰 {fmt(t[2])} Coin | Qalan yer: {t[3] - t[4]}/{t[3]}\n"
        b.row(InlineKeyboardButton(text=f"👉 {t[1]} (+{fmt(t[2])})", callback_data=f"task_{t[0]}"))
    await message.answer(text, reply_markup=b.as_markup())


@user_router.message(F.text == B_ADMIN, IsAdmin())
async def admin_panel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("🛡 <b>Admin Panelinə Xoş Gəldiniz!</b>", reply_markup=admin_kb())


# ==========================================
# 🎟 PROMO KOD
# ==========================================
@user_router.message(PromoState.code, F.text)
async def promo_enter(message: types.Message, state: FSMContext):
    code = message.text.strip().upper()
    uid = message.from_user.id
    async with connect() as db:
        async with db.execute("SELECT amount, usage_limit, used FROM promo WHERE code = ?", (code,)) as c:
            promo = await c.fetchone()
        if not promo:
            return await message.answer("❌ Belə promo kod yoxdur. Yenidən yazın və ya ❌ Ləğv et basın.")
        if promo[2] >= promo[1]:
            await state.clear()
            return await message.answer("❌ Bu promo kodun istifadə limiti bitib.", reply_markup=main_menu(uid))
        c = await db.execute("INSERT OR IGNORE INTO promo_uses (code, user_id) VALUES (?, ?)", (code, uid))
        if not c.rowcount:
            await state.clear()
            return await message.answer("❌ Siz bu promo kodu artıq istifadə etmisiniz.", reply_markup=main_menu(uid))
        c = await db.execute("UPDATE promo SET used = used + 1 WHERE code = ? AND used < usage_limit", (code,))
        if not c.rowcount:
            await db.rollback()
            await state.clear()
            return await message.answer("❌ Bu promo kodun istifadə limiti bitib.", reply_markup=main_menu(uid))
        await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (promo[0], uid))
        await db.commit()
    await state.clear()
    await message.answer(f"✅ Promo kod aktivləşdi! <b>+{fmt(promo[0])} Coin</b>", reply_markup=main_menu(uid))


# ==========================================
# 💬 DƏSTƏK
# ==========================================
@user_router.message(SupportState.message)
async def support_send(message: types.Message, state: FSMContext):
    user = message.from_user
    try:
        await bot.send_message(ADMIN_ID, f"💬 <b>Dəstək mesajı</b>\n👤 {h(user.full_name)} "
                                         f"(@{h(user.username or '-')})\n🆔 <code>{user.id}</code>")
        await message.copy_to(ADMIN_ID, reply_markup=reply_kb(user.id))
    except Exception as e:
        log.error("Dəstək mesajı göndərilmədi: %s", e)
        return await message.answer("❌ Mesaj göndərilmədi, sonra yenidən cəhd edin.")
    await state.clear()
    await message.answer("✅ Mesajınız adminə göndərildi. Cavab bu bota gələcək.", reply_markup=main_menu(user.id))


# ==========================================
# 📋 GÖREVLƏR
# ==========================================
@user_router.callback_query(F.data.startswith("task_"))
async def task_view(callback: types.CallbackQuery):
    task_id = int(callback.data.split("_")[1])
    uid = callback.from_user.id
    if await fetchone("SELECT 1 FROM task_completions WHERE user_id = ? AND task_id = ?", (uid, task_id)):
        return await callback.answer("❌ Siz bu görevi artıq yerinə yetirmisiniz!", show_alert=True)
    task = await fetchone("SELECT link, reward, title, status, current_users, max_users, creator_id "
                          "FROM tasks WHERE id = ?", (task_id,))
    if not task or task[3] != "approved" or task[4] >= task[5]:
        return await callback.answer("❌ Bu görev artıq aktiv deyil.", show_alert=True)
    if task[6] == uid:
        return await callback.answer("❌ Öz reklamınıza qoşularaq coin qazana bilməzsiniz.", show_alert=True)
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🔗 Keçid et və Qoşul", url=task[0]))
    b.row(InlineKeyboardButton(text="✅ Qoşuldum", callback_data=f"verify_{task_id}"))
    await safe_edit(callback,
                    f"📌 <b>Görev:</b> {h(task[2])}\n\n"
                    f"1. Yuxarıdakı düyməyə basıb kanala/qrupa qoşulun.\n"
                    f"2. Qoşulduqdan sonra <b>✅ Qoşuldum</b> düyməsinə basın.\n\n"
                    f"💰 Mükafat: <b>{fmt(task[1])} Coin</b>",
                    reply_markup=b.as_markup())
    await callback.answer()


@user_router.callback_query(F.data.startswith("verify_"))
async def verify_task(callback: types.CallbackQuery):
    task_id = int(callback.data.split("_")[1])
    uid = callback.from_user.id
    task = await fetchone("SELECT reward, chat_id, status, creator_id, title FROM tasks WHERE id = ?", (task_id,))
    if not task or task[2] != "approved":
        return await callback.answer("❌ Bu görev artıq aktiv deyil.", show_alert=True)
    if task[3] == uid:
        return await callback.answer("❌ Öz reklamınıza qoşularaq coin qazana bilməzsiniz.", show_alert=True)
    if not await check_sub(task[1], uid):
        return await callback.answer("❌ Siz hələ qoşulmamısınız! Zəhmət olmasa qoşulun.", show_alert=True)

    finished = False
    async with connect() as db:
        c = await db.execute("INSERT OR IGNORE INTO task_completions (user_id, task_id) VALUES (?, ?)", (uid, task_id))
        if not c.rowcount:
            await db.rollback()
            return await callback.answer("❌ Siz bu görevi artıq yerinə yetirmisiniz!", show_alert=True)
        c = await db.execute("UPDATE tasks SET current_users = current_users + 1 WHERE id = ? "
                             "AND status = 'approved' AND current_users < max_users", (task_id,))
        if not c.rowcount:
            await db.rollback()
            return await callback.answer("❌ Bu görevin yerləri dolub.", show_alert=True)
        await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (task[0], uid))
        c = await db.execute("UPDATE tasks SET status = 'completed' WHERE id = ? AND current_users >= max_users", (task_id,))
        finished = bool(c.rowcount)
        await db.commit()

    await safe_edit(callback, f"✅ <b>Təbriklər!</b> Görev yerinə yetirildi. <b>+{fmt(task[0])} Coin</b> balansınıza əlavə edildi.")
    await callback.answer()
    if finished and task[3] and task[3] != ADMIN_ID:
        await safe_send(task[3], f"🎉 Reklamınız tamamlandı: <b>{h(task[4])}</b>. Bütün yerlər doldu!")


# ==========================================
# 📢 REKLAM VER
# ==========================================
@user_router.callback_query(F.data.startswith("pkg_"))
async def ad_package_selected(callback: types.CallbackQuery, state: FSMContext):
    key = callback.data.split("_")[1]
    if key not in AD_PACKAGES:
        return await callback.answer("❌ Paket tapılmadı.", show_alert=True)
    max_u, price = AD_PACKAGES[key]
    if await get_balance(callback.from_user.id) < price:
        return await callback.answer(f"❌ Balansınız kifayət etmir! Lazım: {fmt(price)} Coin", show_alert=True)
    await state.clear()
    await state.update_data(pkg=key)
    await state.set_state(AdState.title)
    await safe_edit(callback, f"✅ <b>{max_u} nəfərlik paket seçildi ({fmt(price)} Coin).</b>")
    await callback.message.answer("Reklam etmək istədiyiniz kanalın/qrupun adını yazın:", reply_markup=cancel_kb())
    await callback.answer()


@user_router.message(AdState.title, F.text)
async def ad_title(message: types.Message, state: FSMContext):
    title = message.text.strip()[:60]
    await state.update_data(title=title)
    await state.set_state(AdState.link)
    await message.answer("🔗 Linki yazın (məsələn: https://t.me/kanal_adi):")


@user_router.message(AdState.link, F.text)
async def ad_link(message: types.Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith(("https://t.me/", "http://t.me/", "t.me/")):
        return await message.answer("❌ Link düzgün deyil. Nümunə: https://t.me/kanal_adi")
    if link.startswith("t.me/"):
        link = "https://" + link
    await state.update_data(link=link)
    await state.set_state(AdState.chat_id)
    await message.answer("🆔 Kanalın/Qrupun ID-sini yazın (məsələn: @kanal_adi və ya -100...).\n"
                         "⚠️ Bot orada <b>admin</b> olmalıdır, əks halda qoşulmanı yoxlaya bilmərik.")


@user_router.message(AdState.chat_id, F.text)
async def ad_chat_id(message: types.Message, state: FSMContext):
    data = await state.get_data()
    uid = message.from_user.id
    if data.get("pkg") not in AD_PACKAGES:
        await state.clear()
        return await message.answer("❌ Xəta baş verdi, yenidən başlayın.", reply_markup=main_menu(uid))
    chat = await bot_is_admin_in(message.text)
    if not chat:
        return await message.answer("❌ Kanal tapılmadı və ya bot orada admin deyil.\n"
                                    "Botu kanala admin edin və ID-ni yenidən yazın.")
    max_u, price = AD_PACKAGES[data["pkg"]]
    async with connect() as db:
        c = await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ? AND balance >= ?", (price, uid, price))
        if not c.rowcount:
            await db.rollback()
            await state.clear()
            return await message.answer("❌ Balansınız kifayət etmir!", reply_markup=main_menu(uid))
        c = await db.execute(
            "INSERT INTO tasks (title, link, chat_id, reward, max_users, status, creator_id, price, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (data["title"], data["link"], chat[0], AD_REWARD, max_u, uid, price, now_str()))
        ad_id = c.lastrowid
        await db.commit()
    await state.clear()
    await message.answer(f"✅ Reklam sifarişiniz (#{ad_id}) adminə göndərildi. {fmt(price)} Coin balansdan çıxıldı.\n"
                         f"Təsdiqləndikdən sonra Görevlər bölməsində yayımlanacaq.", reply_markup=main_menu(uid))
    await safe_send(ADMIN_ID,
                    f"📢 <b>YENİ REKLAM SİFARİŞİ #{ad_id}</b>\n\n"
                    f"👤 İstifadəçi: {h(message.from_user.full_name)}\n"
                    f"🆔 ID: <code>{uid}</code>\n"
                    f"📦 Paket: {max_u} nəfər\n"
                    f"💰 Ödənildi: {fmt(price)} Coin\n"
                    f"📌 Başlıq: {h(data['title'])}\n"
                    f"🔗 Link: {h(data['link'])}\n"
                    f"💬 Kanal: {h(chat[1])} (<code>{h(chat[0])}</code>)",
                    reply_markup=ad_approve_kb(ad_id), disable_web_page_preview=True)


# ==========================================
# 🛒 MARKET
# ==========================================
@user_router.callback_query(F.data == "cat_smm")
async def social_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(callback, "📱 <b>Sosial Media</b>\n\n👤 <b>Hesab Al</b> — hazır sosial media hesabları\n"
                              "📈 <b>SMM Panel</b> — izləyici, bəyənmə, baxış sifarişi", reply_markup=social_kb())
    await callback.answer()


@user_router.callback_query(F.data.startswith("cat_"))
async def show_category(callback: types.CallbackQuery):
    cat = callback.data.split("_", 1)[1]
    prods = await fetchall("SELECT id, name, price FROM products WHERE category = ? ORDER BY price", (cat,))
    if not prods:
        return await callback.answer("❌ Bu kateqoriyada hələ məhsul yoxdur.", show_alert=True)
    b = InlineKeyboardBuilder()
    for p in prods:
        b.row(InlineKeyboardButton(text=f"{p[1]} - {fmt(p[2])} Coin", callback_data=f"buy_{p[0]}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="cat_smm" if cat == "smm_acc" else "back_market"))
    await safe_edit(callback, f"{CATEGORIES.get(cat, cat)}\n\nMəhsul seçin:", reply_markup=b.as_markup())
    await callback.answer()


@user_router.callback_query(F.data == "back_market")
async def back_market(callback: types.CallbackQuery):
    await safe_edit(callback, "🛍 Kateqoriya seçin:", reply_markup=market_kb())
    await callback.answer()


@user_router.callback_query(F.data.startswith("buy_"))
async def buy_product(callback: types.CallbackQuery):
    prod_id = int(callback.data.split("_")[1])
    prod = await fetchone("SELECT name, price, category FROM products WHERE id = ?", (prod_id,))
    if not prod:
        return await callback.answer("❌ Məhsul artıq mövcud deyil.", show_alert=True)
    bal = await get_balance(callback.from_user.id)
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="✅ Satın al", callback_data=f"confirm_{prod_id}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data=f"cat_{prod[2]}"))
    await safe_edit(callback, f"🛒 <b>{h(prod[0])}</b>\n\n💰 Qiymət: <b>{fmt(prod[1])} Coin</b>\n"
                              f"👛 Balansınız: {fmt(bal)} Coin\n\nAlışı təsdiqləyirsiniz?",
                    reply_markup=b.as_markup())
    await callback.answer()


@user_router.callback_query(F.data.startswith("confirm_"))
async def confirm_buy(callback: types.CallbackQuery):
    prod_id = int(callback.data.split("_")[1])
    uid = callback.from_user.id
    prod = await fetchone("SELECT name, price FROM products WHERE id = ?", (prod_id,))
    if not prod:
        return await callback.answer("❌ Məhsul artıq mövcud deyil.", show_alert=True)
    async with connect() as db:
        c = await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ? AND balance >= ?", (prod[1], uid, prod[1]))
        if not c.rowcount:
            await db.rollback()
            return await callback.answer("❌ Balansınız kifayət etmir!", show_alert=True)
        c = await db.execute("INSERT INTO orders (user_id, product_id, product_name, price, status, created_at) "
                             "VALUES (?, ?, ?, ?, 'pending', ?)", (uid, prod_id, prod[0], prod[1], now_str()))
        order_id = c.lastrowid
        await db.commit()
    await safe_edit(callback, f"✅ <b>Sifarişiniz qeydə alındı! (#{order_id})</b>\n\nMəhsul: {h(prod[0])}\n"
                              f"Ödənildi: {fmt(prod[1])} Coin\nStatus: 🕓 Admin təsdiqi gözlənilir.")
    await callback.answer()
    await safe_send(ADMIN_ID, f"🔔 <b>YENİ SİFARİŞ #{order_id}</b>\n👤 {h(callback.from_user.full_name)}\n"
                              f"🆔 <code>{uid}</code>\n📦 Məhsul: {h(prod[0])}\n💰 Qiymət: {fmt(prod[1])} Coin",
                    reply_markup=order_kb(order_id))


# ==========================================
# 🔌 SMM PANEL API (API v2: services / add / status / balance)
# ==========================================
class SmmApiError(Exception):
    """Panel sorğunu açıq şəkildə rədd etdi (pul qaytarıla bilər)."""


def smm_enabled() -> bool:
    return bool(SMM_API_URL and SMM_API_KEY)


async def smm_api(action: str, **params):
    if not smm_enabled():
        raise SmmApiError("SMM panel qoşulmayıb (SMM_API_URL / SMM_API_KEY yoxdur)")
    payload = {"key": SMM_API_KEY, "action": action, **{k: str(v) for k, v in params.items()}}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with session.post(SMM_API_URL, data=payload) as resp:
            body = await resp.text()
    try:
        data = json.loads(body)
    except ValueError:
        raise RuntimeError(f"Paneldən gözlənilməz cavab (HTTP {resp.status}): {body[:200]}")
    if isinstance(data, dict) and data.get("error"):
        raise SmmApiError(str(data["error"]))
    return data


async def finish_api_order(order_id: int, status: str, refund: float, note: str):
    """processing → yekun status; lazım olsa coin qaytarılır. Yalnız 1 dəfə işləyir."""
    async with connect() as db:
        async with db.execute("SELECT user_id FROM orders WHERE id = ? AND status = 'processing'", (order_id,)) as c:
            row = await c.fetchone()
        if not row:
            return None
        c = await db.execute("UPDATE orders SET status = ?, delivery = ? WHERE id = ? AND status = 'processing'",
                             (status, note, order_id))
        if not c.rowcount:
            return None
        if refund > 0:
            await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (refund, row[0]))
        await db.commit()
    return row[0]


async def place_api_order(order_id, api_service_id, link, qty, cost, name, user):
    """Sifarişi panelə göndərir. Qaytarır: istifadəçiyə göstəriləcək mətn."""
    try:
        data = await smm_api("add", service=api_service_id, link=link, quantity=qty)
        api_order = data.get("order") if isinstance(data, dict) else None
        if not api_order:
            raise SmmApiError("Panel sifariş nömrəsi qaytarmadı")
    except SmmApiError as e:
        await finish_api_order(order_id, "rejected", cost, f"Panel xətası: {e}")
        await safe_send(ADMIN_ID, f"⚠️ <b>Panel SMM sifarişini qəbul etmədi #{order_id}</b>\n📈 {h(name)}\n"
                                  f"❗ {h(e)}\n💰 {fmt(cost)} Coin istifadəçiyə qaytarıldı.")
        return (f"❌ <b>Sifariş qəbul edilmədi (#{order_id})</b>\nSəbəb: {h(e)}\n"
                f"💰 {fmt(cost)} Coin balansınıza qaytarıldı.")
    except Exception as e:
        # Cavab bilinmir — sifariş paneldə yaranmış ola bilər, ona görə admin yoxlayır.
        log.error("SMM add xətası (#%s): %s", order_id, e)
        await execute("UPDATE orders SET status = 'pending' WHERE id = ? AND status = 'processing'", (order_id,))
        await safe_send(ADMIN_ID, f"⚠️ <b>Panel cavab vermədi — SMM sifarişi #{order_id}</b>\n👤 {h(user.full_name)} "
                                  f"(<code>{user.id}</code>)\n📈 {h(name)}\n🔗 {h(link)}\n💰 {fmt(cost)} Coin\n❗ {h(e)}\n\n"
                                  f"Paneldə yoxlayın: sifariş yaranıbsa təsdiqləyin, yoxdursa rədd edin (pul qaytarılır).",
                        reply_markup=order_kb(order_id), disable_web_page_preview=True)
        return (f"⚠️ <b>Sifariş #{order_id} qeydə alındı</b>, amma panel hazırda cavab vermir.\n"
                f"Admin yoxlayıb təsdiqləyəcək. Alınmasa, coin geri qaytarılacaq.")
    await execute("UPDATE orders SET api_order_id = ? WHERE id = ?", (str(api_order), order_id))
    await safe_send(ADMIN_ID, f"🤖 <b>Avtomatik SMM sifarişi #{order_id}</b> → panel №{h(api_order)}\n"
                              f"👤 {h(user.full_name)} (<code>{user.id}</code>)\n📈 {h(name)}\n🔗 {h(link)}\n💰 {fmt(cost)} Coin",
                    disable_web_page_preview=True)
    return (f"✅ <b>SMM sifarişiniz panelə göndərildi! (#{order_id})</b>\n\n📈 {h(name)}\n🔗 {h(link)}\n"
            f"💰 Ödənildi: {fmt(cost)} Coin\n🆔 Panel sifarişi: {h(api_order)}\nStatus: ⚙️ İcra olunur\n\n"
            f"Tamamlananda bildiriş alacaqsınız. Ləğv olunsa, coin avtomatik qaytarılır.")


async def to_admin_review(order_id: int, reason: str):
    """Sifarişi admin yoxlamasına keçirir (təsdiq / rədd düymələri ilə)."""
    row = await fetchone("SELECT user_id, product_name, link, price, api_order_id FROM orders WHERE id = ?", (order_id,))
    if not row or not await execute("UPDATE orders SET status = 'pending' WHERE id = ? AND status = 'processing'", (order_id,)):
        return
    await safe_send(ADMIN_ID, f"⚠️ <b>SMM sifarişi #{order_id} yoxlama tələb edir</b>\n👤 <code>{row[0]}</code>\n📈 {h(row[1])}\n"
                              f"🔗 {h(row[2])}\n💰 {fmt(row[3])} Coin\n🆔 Panel: {h(row[4] or '-')}\n❗ {h(reason)}\n\n"
                              f"Paneldə yoxlayın: icra olunubsa təsdiqləyin, olunmayıbsa rədd edin (pul qaytarılır).",
                    reply_markup=order_kb(order_id), disable_web_page_preview=True)


async def check_smm_orders() -> int:
    stale = await fetchall("SELECT id FROM orders WHERE status = 'processing' AND api_order_id IS NULL AND created_at < ?",
                           ((datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"),))
    for (order_id,) in stale:
        await to_admin_review(order_id, "Panel sifariş nömrəsi saxlanmayıb (bot yenidən başlamış ola bilər)")
    rows = await fetchall("SELECT id, api_order_id, price, quantity, product_name FROM orders "
                          "WHERE status = 'processing' AND api_order_id IS NOT NULL")
    changed = len(stale)
    for order_id, api_order, price, qty, name in rows:
        try:
            data = await smm_api("status", order=api_order)
        except SmmApiError as e:
            await to_admin_review(order_id, f"Panel status xətası: {e}")
            changed += 1
            continue
        except Exception as e:
            log.warning("SMM status xətası (#%s): %s", order_id, e)
            continue
        status = str(data.get("status", "") if isinstance(data, dict) else "").lower().replace(" ", "")
        if status == "completed":
            uid = await finish_api_order(order_id, "completed", 0, "Panel: completed")
            if uid:
                await safe_send(uid, f"✅ <b>SMM sifarişiniz tamamlandı! (#{order_id})</b>\n📈 {h(name)}")
        elif status in ("canceled", "cancelled", "refunded"):
            uid = await finish_api_order(order_id, "rejected", price, f"Panel: {status}")
            if uid:
                await safe_send(uid, f"❌ SMM sifarişiniz panel tərəfindən ləğv edildi (#{order_id}).\n"
                                     f"💰 {fmt(price)} Coin balansınıza qaytarıldı.")
        elif status == "partial":
            try:
                remains = max(0, min(int(float(data["remains"])), qty or 0))
            except (KeyError, TypeError, ValueError):
                await to_admin_review(order_id, "Panel 'Partial' qaytardı, amma qalan miqdar (remains) bilinmir")
                changed += 1
                continue
            refund = round(price * remains / qty, 2) if qty else 0
            uid = await finish_api_order(order_id, "partial", refund, f"Panel: partial, qalan {remains}")
            if uid:
                await safe_send(uid, f"◐ SMM sifarişiniz qismən tamamlandı (#{order_id}).\n📈 {h(name)}\n"
                                     f"Göndərilməyən: {remains} | 💰 {fmt(refund)} Coin balansınıza qaytarıldı.")
        else:
            continue
        changed += 1
        await asyncio.sleep(0.3)
    return changed


async def smm_status_worker():
    while True:
        await asyncio.sleep(SMM_CHECK_INTERVAL)
        if smm_enabled():
            try:
                await check_smm_orders()
            except Exception:
                log.exception("SMM status yoxlaması uğursuz oldu")


# ==========================================
# 📈 SMM PANEL
# ==========================================
@user_router.callback_query(F.data == "smm_panel")
async def smm_panel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    services = await fetchall("SELECT id, name, price_per_1000 FROM smm_services ORDER BY name")
    if not services:
        return await callback.answer("❌ Hazırda SMM xidməti yoxdur.", show_alert=True)
    b = InlineKeyboardBuilder()
    for s in services:
        b.row(InlineKeyboardButton(text=f"{s[1]} - {fmt(s[2])} Coin / 1000", callback_data=f"smmsrv_{s[0]}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="cat_smm"))
    await safe_edit(callback, "📈 <b>SMM Panel</b>\n\nXidmət seçin (qiymət hər 1000 ədəd üçündür):", reply_markup=b.as_markup())
    await callback.answer()


@user_router.callback_query(F.data.startswith("smmsrv_"))
async def smm_service(callback: types.CallbackQuery, state: FSMContext):
    srv_id = int(callback.data.split("_")[1])
    s = await fetchone("SELECT name, price_per_1000, min_qty, max_qty, api_service_id FROM smm_services WHERE id = ?", (srv_id,))
    if not s:
        return await callback.answer("❌ Xidmət artıq mövcud deyil.", show_alert=True)
    await state.clear()
    await state.update_data(srv_id=srv_id)
    await state.set_state(SmmOrderState.link)
    mode = "⚡ Avtomatik icra" if s[4] and smm_enabled() else "👨‍💼 Admin tərəfindən icra"
    await safe_edit(callback, f"📈 <b>{h(s[0])}</b>\n💰 {fmt(s[1])} Coin / 1000\n📊 Min: {s[2]} | Max: {s[3]}\n{mode}")
    await callback.message.answer("🔗 Profil və ya paylaşım linkini yazın:", reply_markup=cancel_kb())
    await callback.answer()


@user_router.message(SmmOrderState.link, F.text)
async def smm_link(message: types.Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith(("https://", "http://")) or " " in link:
        return await message.answer("❌ Link düzgün deyil. https:// ilə başlayan link yazın.")
    s = await fetchone("SELECT min_qty, max_qty FROM smm_services WHERE id = ?", ((await state.get_data())["srv_id"],))
    if not s:
        await state.clear()
        return await message.answer("❌ Xidmət artıq mövcud deyil.", reply_markup=main_menu(message.from_user.id))
    await state.update_data(link=link[:300])
    await state.set_state(SmmOrderState.quantity)
    await message.answer(f"🔢 Miqdarı yazın ({s[0]} - {s[1]}):")


@user_router.message(SmmOrderState.quantity, F.text)
async def smm_quantity(message: types.Message, state: FSMContext):
    data = await state.get_data()
    s = await fetchone("SELECT name, price_per_1000, min_qty, max_qty FROM smm_services WHERE id = ?", (data["srv_id"],))
    if not s:
        await state.clear()
        return await message.answer("❌ Xidmət artıq mövcud deyil.", reply_markup=main_menu(message.from_user.id))
    qty = parse_int(message.text)
    if qty is None or qty < s[2] or qty > s[3]:
        return await message.answer(f"❌ Miqdar {s[2]} ilə {s[3]} arasında olmalıdır.")
    cost = max(round(s[1] * qty / 1000, 2), 0.01)
    await state.update_data(qty=qty)
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text=f"✅ Təsdiqlə ({fmt(cost)} Coin)", callback_data="smm_confirm"),
          InlineKeyboardButton(text="❌ Ləğv et", callback_data="smm_cancel"))
    await message.answer(f"📈 <b>{h(s[0])}</b>\n🔗 {h(data['link'])}\n🔢 Miqdar: {qty}\n💰 Məbləğ: <b>{fmt(cost)} Coin</b>\n"
                         f"👛 Balansınız: {fmt(await get_balance(message.from_user.id))} Coin\n\nSifarişi təsdiqləyirsiniz?",
                         reply_markup=b.as_markup(), disable_web_page_preview=True)


@user_router.callback_query(F.data == "smm_cancel")
async def smm_cancel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(callback, "❌ SMM sifarişi ləğv edildi.")
    await callback.message.answer("Menyudan seçim edin:", reply_markup=main_menu(callback.from_user.id))
    await callback.answer()


@user_router.callback_query(F.data == "smm_confirm")
async def smm_confirm(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    uid = callback.from_user.id
    if not data.get("qty") or not data.get("link"):
        return await callback.answer("⚠️ Sifariş məlumatı tapılmadı, yenidən başlayın.", show_alert=True)
    s = await fetchone("SELECT name, price_per_1000, api_service_id FROM smm_services WHERE id = ?", (data["srv_id"],))
    if not s:
        await state.clear()
        return await callback.answer("❌ Xidmət artıq mövcud deyil.", show_alert=True)
    qty, link = data["qty"], data["link"]
    cost = max(round(s[1] * qty / 1000, 2), 0.01)
    name = f"{s[0]} x{qty}"
    auto = bool(s[2]) and smm_enabled()
    async with connect() as db:
        c = await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ? AND balance >= ?", (cost, uid, cost))
        if not c.rowcount:
            await db.rollback()
            return await callback.answer(f"❌ Balansınız kifayət etmir! Lazım: {fmt(cost)} Coin", show_alert=True)
        c = await db.execute("INSERT INTO orders (user_id, product_id, product_name, price, status, created_at, link, quantity) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (uid, -data["srv_id"], name, cost, "processing" if auto else "pending", now_str(), link, qty))
        order_id = c.lastrowid
        await db.commit()
    await state.clear()
    if auto:
        await safe_edit(callback, "⏳ Sifariş panelə göndərilir...")
        text = await place_api_order(order_id, s[2], link, qty, cost, name, callback.from_user)
        await safe_edit(callback, text)
        await callback.message.answer("Menyu:", reply_markup=main_menu(uid))
        return await callback.answer()
    await safe_edit(callback, f"✅ <b>SMM sifarişiniz qeydə alındı! (#{order_id})</b>\n\n📈 {h(name)}\n🔗 {h(link)}\n"
                              f"💰 Ödənildi: {fmt(cost)} Coin\nStatus: 🕓 Admin təsdiqi gözlənilir.")
    await callback.message.answer("Menyu:", reply_markup=main_menu(uid))
    await callback.answer()
    await safe_send(ADMIN_ID, f"🔔 <b>YENİ SMM SİFARİŞİ #{order_id}</b>\n👤 {h(callback.from_user.full_name)}\n"
                              f"🆔 <code>{uid}</code>\n📈 Xidmət: {h(name)}\n🔗 Link: {h(link)}\n💰 {fmt(cost)} Coin",
                    reply_markup=order_kb(order_id), disable_web_page_preview=True)


# ==========================================
# 🛡 ADMIN PANEL
# ==========================================
admin_router.message.filter(IsAdmin())
admin_router.callback_query.filter(IsAdmin())


@admin_router.callback_query(F.data == "adm_home")
async def adm_home(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(callback, "🛡 <b>Admin Paneli</b>", reply_markup=admin_kb())
    await callback.answer()


@admin_router.callback_query(F.data == "adm_stats")
async def adm_stats(callback: types.CallbackQuery):
    async def one(sql):
        return (await fetchone(sql))[0] or 0
    users = await one("SELECT COUNT(*) FROM users")
    blocked = await one("SELECT COUNT(*) FROM users WHERE is_blocked = 1")
    today = await one(f"SELECT COUNT(*) FROM users WHERE joined_at LIKE '{datetime.now():%Y-%m-%d}%'")
    total_bal = await one("SELECT SUM(balance) FROM users")
    prods = await one("SELECT COUNT(*) FROM products")
    o_pending = await one("SELECT COUNT(*) FROM orders WHERE status = 'pending'")
    o_done = await one("SELECT COUNT(*) FROM orders WHERE status = 'completed'")
    spent = await one("SELECT SUM(price) FROM orders WHERE status = 'completed'")
    tasks = await one("SELECT COUNT(*) FROM tasks WHERE status = 'approved'")
    ads = await one("SELECT COUNT(*) FROM tasks WHERE status = 'pending'")
    completions = await one("SELECT COUNT(*) FROM task_completions")
    await safe_edit(callback,
                    f"📊 <b>Statistika</b>\n\n"
                    f"👥 İstifadəçilər: {users} (bu gün: +{today})\n"
                    f"🚫 Bloklanmış: {blocked}\n"
                    f"💰 Ümumi balans: {fmt(total_bal)} Coin\n\n"
                    f"🛒 Məhsullar: {prods}\n"
                    f"📦 Gözləyən sifarişlər: {o_pending}\n"
                    f"✅ Tamamlanan sifarişlər: {o_done} ({fmt(spent)} Coin)\n\n"
                    f"📋 Aktiv görevlər: {tasks}\n"
                    f"📢 Gözləyən reklamlar: {ads}\n"
                    f"✔️ Yerinə yetirilən görevlər: {completions}",
                    reply_markup=back_admin_kb())
    await callback.answer()


# --- Məhsullar ---
@admin_router.callback_query(F.data == "adm_add_prod")
async def add_prod_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    b = InlineKeyboardBuilder()
    for key, title in CATEGORIES.items():
        b.row(InlineKeyboardButton(text=title, callback_data=f"adm_pcat_{key}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="adm_home"))
    await safe_edit(callback, "Kateqoriyanı seçin:", reply_markup=b.as_markup())
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_pcat_"))
async def add_prod_cat(callback: types.CallbackQuery, state: FSMContext):
    cat = callback.data.split("_", 2)[2]
    await state.update_data(cat=cat)
    await state.set_state(AdminProductState.name)
    await safe_edit(callback, f"Kateqoriya: {CATEGORIES.get(cat, cat)}")
    await callback.message.answer("Məhsulun adını yazın:", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminProductState.name, F.text)
async def add_prod_name(message: types.Message, state: FSMContext):
    await state.update_data(name=message.text.strip()[:50])
    await state.set_state(AdminProductState.price)
    await message.answer("Qiymətini yazın (Coin):")


@admin_router.message(AdminProductState.price, F.text)
async def add_prod_price(message: types.Message, state: FSMContext):
    price = parse_amount(message.text)
    if price is None:
        return await message.answer("❌ Müsbət rəqəm yazın (məsələn: 25).")
    data = await state.get_data()
    await execute("INSERT INTO products (category, name, price) VALUES (?, ?, ?)", (data["cat"], data["name"], price))
    await state.clear()
    await message.answer(f"✅ Məhsul əlavə edildi: {h(data['name'])} - {fmt(price)} Coin", reply_markup=main_menu(ADMIN_ID))
    await message.answer("🛡 Admin Paneli", reply_markup=admin_kb())


@admin_router.callback_query(F.data == "adm_prods")
async def adm_prods(callback: types.CallbackQuery):
    prods = await fetchall("SELECT id, category, name, price FROM products ORDER BY category, price")
    b = InlineKeyboardBuilder()
    for p in prods:
        b.row(InlineKeyboardButton(text=f"🗑 [{p[1]}] {p[2]} - {fmt(p[3])}", callback_data=f"adm_delprod_{p[0]}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="adm_home"))
    text = "🗃 <b>Məhsullar</b>\nSilmək üçün üzərinə basın." if prods else "🗃 Məhsul yoxdur."
    await safe_edit(callback, text, reply_markup=b.as_markup())
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_delprod_"))
async def adm_delprod(callback: types.CallbackQuery):
    await execute("DELETE FROM products WHERE id = ?", (int(callback.data.split("_")[-1]),))
    await callback.answer("🗑 Məhsul silindi.")
    await adm_prods(callback)


# --- SMM xidmətləri ---
@admin_router.callback_query(F.data == "adm_add_smm")
async def add_smm_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if smm_enabled():
        await state.set_state(AdminSmmState.api_id)
        await callback.message.answer("🔌 Paneldəki xidmətin <b>ID</b>-sini yazın (siyahı: 🔎 Panel Xidmətləri).\n"
                                      "Panelsiz (əl ilə icra) xidmət üçün <code>0</code> yazın:", reply_markup=cancel_kb())
    else:
        await state.set_state(AdminSmmState.name)
        await callback.message.answer("ℹ️ SMM panel qoşulmayıb — xidmət əl ilə icra olunacaq.\n\n"
                                      "📈 Xidmətin adını yazın (məsələn: Instagram İzləyici):", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminSmmState.api_id, F.text)
async def add_smm_api_id(message: types.Message, state: FSMContext):
    sid = message.text.strip()
    if sid == "0":
        await state.set_state(AdminSmmState.name)
        return await message.answer("📈 Xidmətin adını yazın (məsələn: Instagram İzləyici):")
    try:
        services = await smm_api("services")
    except Exception as e:
        return await message.answer(f"❌ Panelə qoşulmaq alınmadı: {h(e)}\nYenidən ID yazın və ya ❌ Ləğv et basın.")
    srv = next((x for x in services if isinstance(x, dict) and str(x.get("service")) == sid), None) \
        if isinstance(services, list) else None
    if not srv:
        return await message.answer("❌ Paneldə bu ID ilə xidmət tapılmadı. Yenidən yazın:")
    try:
        rate, min_q, max_q = float(srv.get("rate") or 0), int(float(srv.get("min") or 1)), int(float(srv.get("max") or 1))
    except (TypeError, ValueError):
        return await message.answer("❌ Panel xidmət məlumatı düzgün deyil.")
    suggested = round(rate * SMM_COIN_RATE, 2)
    await state.update_data(api_id=sid, panel_name=str(srv.get("name", ""))[:50], rate=rate,
                            min_qty=max(min_q, 1), max_qty=max(max_q, min_q, 1), suggested=suggested)
    await state.set_state(AdminSmmState.name)
    await message.answer(f"✅ Tapıldı: <b>{h(srv.get('name'))}</b>\n📂 {h(srv.get('category', '-'))}\n"
                         f"💵 Panel qiyməti: {h(srv.get('rate'))} / 1000\n📊 Min: {min_q} | Max: {max_q}\n\n"
                         f"Botda görünəcək adı yazın (panel adını saxlamaq üçün <code>-</code>):")


@admin_router.message(AdminSmmState.name, F.text)
async def add_smm_name(message: types.Message, state: FSMContext):
    d = await state.get_data()
    name = message.text.strip()
    if name == "-" and d.get("panel_name"):
        name = d["panel_name"]
    await state.update_data(name=name[:50])
    await state.set_state(AdminSmmState.price)
    hint = f"\n(Təklif: {fmt(d['suggested'])} — qəbul etmək üçün <code>-</code> yazın)" if d.get("api_id") else ""
    await message.answer(f"💰 Hər 1000 ədəd üçün qiymət (Coin):{hint}")


@admin_router.message(AdminSmmState.price, F.text)
async def add_smm_price(message: types.Message, state: FSMContext):
    d = await state.get_data()
    price = d["suggested"] if d.get("api_id") and message.text.strip() == "-" else parse_amount(message.text)
    if price is None or price <= 0:
        return await message.answer("❌ Müsbət rəqəm yazın.")
    if d.get("api_id"):
        await execute("INSERT INTO smm_services (name, price_per_1000, min_qty, max_qty, api_service_id) VALUES (?, ?, ?, ?, ?)",
                      (d["name"], price, d["min_qty"], d["max_qty"], d["api_id"]))
        await state.clear()
        warn = ""
        if price < d["rate"] * SMM_COIN_RATE:
            warn = "\n⚠️ Diqqət: qiymət panel qiymətindən aşağıdır, zərərə satacaqsınız."
        await message.answer(f"✅ Avtomatik SMM xidməti əlavə edildi: {h(d['name'])} | {fmt(price)} Coin/1000 | "
                             f"{d['min_qty']}-{d['max_qty']} | panel ID {h(d['api_id'])}{warn}", reply_markup=main_menu(ADMIN_ID))
        return await message.answer("🛡 Admin Paneli", reply_markup=admin_kb())
    await state.update_data(price=price)
    await state.set_state(AdminSmmState.min_qty)
    await message.answer("🔢 Minimum miqdar:")


@admin_router.message(AdminSmmState.min_qty, F.text)
async def add_smm_min(message: types.Message, state: FSMContext):
    min_q = parse_int(message.text)
    if min_q is None:
        return await message.answer("❌ Müsbət tam ədəd yazın.")
    await state.update_data(min_qty=min_q)
    await state.set_state(AdminSmmState.max_qty)
    await message.answer("🔢 Maksimum miqdar:")


@admin_router.message(AdminSmmState.max_qty, F.text)
async def add_smm_max(message: types.Message, state: FSMContext):
    d = await state.get_data()
    max_q = parse_int(message.text)
    if max_q is None or max_q < d["min_qty"]:
        return await message.answer(f"❌ Minimumdan ({d['min_qty']}) böyük və ya bərabər tam ədəd yazın.")
    await execute("INSERT INTO smm_services (name, price_per_1000, min_qty, max_qty) VALUES (?, ?, ?, ?)",
                  (d["name"], d["price"], d["min_qty"], max_q))
    await state.clear()
    await message.answer(f"✅ SMM xidməti əlavə edildi: {h(d['name'])} | {fmt(d['price'])} Coin/1000 | "
                         f"{d['min_qty']}-{max_q}", reply_markup=main_menu(ADMIN_ID))
    await message.answer("🛡 Admin Paneli", reply_markup=admin_kb())


@admin_router.callback_query(F.data == "adm_smms")
async def adm_smms(callback: types.CallbackQuery):
    rows = await fetchall("SELECT id, name, price_per_1000, min_qty, max_qty, api_service_id FROM smm_services ORDER BY name")
    b = InlineKeyboardBuilder()
    for r in rows:
        mark = f"⚡{r[5]}" if r[5] else "👨‍💼"
        b.row(InlineKeyboardButton(text=f"🗑 {mark} {r[1]} | {fmt(r[2])}/1000 | {r[3]}-{r[4]}", callback_data=f"adm_delsmm_{r[0]}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="adm_home"))
    text = ("📈 <b>SMM Xidmətləri</b>\n⚡ = paneldən avtomatik (panel ID), 👨‍💼 = əl ilə\nSilmək üçün basın."
            if rows else "📈 SMM xidməti yoxdur.")
    await safe_edit(callback, text, reply_markup=b.as_markup())
    await callback.answer()


@admin_router.callback_query(F.data == "adm_panel_srv")
async def adm_panel_services(callback: types.CallbackQuery):
    if not smm_enabled():
        return await callback.answer("❌ SMM panel qoşulmayıb (SMM_API_URL / SMM_API_KEY).", show_alert=True)
    await callback.answer("⏳ Yüklənir...")
    try:
        services = await smm_api("services")
    except Exception as e:
        return await callback.message.answer(f"❌ Panel xətası: {h(e)}")
    if not isinstance(services, list) or not services:
        return await callback.message.answer("📭 Paneldə xidmət tapılmadı.")
    chunks, cur, last_cat = [], "🔎 <b>Panel Xidmətləri</b> (ID | ad | qiymət/1000 | min-max)\n", None
    for s in services:
        if not isinstance(s, dict):
            continue
        line = ""
        if s.get("category") != last_cat:
            last_cat = s.get("category")
            line += f"\n📂 <b>{h(last_cat)}</b>\n"
        line += f"<code>{h(s.get('service'))}</code> | {h(str(s.get('name', ''))[:60])} | {h(s.get('rate'))} | {h(s.get('min'))}-{h(s.get('max'))}\n"
        if len(cur) + len(line) > 3800:
            chunks.append(cur)
            cur = ""
        cur += line
    chunks.append(cur)
    for part in chunks[:15]:
        await callback.message.answer(part)
    if len(chunks) > 15:
        await callback.message.answer(f"… və daha {len(chunks) - 15} hissə. Xidmət ID-sini paneldən də götürə bilərsiniz.")


@admin_router.callback_query(F.data == "adm_panel_bal")
async def adm_panel_balance(callback: types.CallbackQuery):
    if not smm_enabled():
        return await callback.answer("❌ SMM panel qoşulmayıb (SMM_API_URL / SMM_API_KEY).", show_alert=True)
    try:
        data = await smm_api("balance")
    except Exception as e:
        return await callback.answer(f"❌ Panel xətası: {str(e)[:150]}", show_alert=True)
    if not isinstance(data, dict):
        return await callback.answer("❌ Paneldən gözlənilməz cavab.", show_alert=True)
    await callback.answer(f"💳 Panel balansı: {data.get('balance')} {data.get('currency', '')}", show_alert=True)


@admin_router.callback_query(F.data == "adm_smm_check")
async def adm_smm_check(callback: types.CallbackQuery):
    if not smm_enabled():
        return await callback.answer("❌ SMM panel qoşulmayıb (SMM_API_URL / SMM_API_KEY).", show_alert=True)
    await callback.answer("⏳ Yoxlanılır...")
    active = (await fetchone("SELECT COUNT(*) FROM orders WHERE status = 'processing'"))[0]
    changed = await check_smm_orders()
    await callback.message.answer(f"🔄 SMM statusları yoxlandı.\n⚙️ Aktiv: {active}\n✅ Yenilənən: {changed}")


@admin_router.callback_query(F.data.startswith("adm_delsmm_"))
async def adm_delsmm(callback: types.CallbackQuery):
    await execute("DELETE FROM smm_services WHERE id = ?", (int(callback.data.split("_")[-1]),))
    await callback.answer("🗑 Xidmət silindi.")
    await adm_smms(callback)


# --- Sistem tapşırıqları ---
@admin_router.callback_query(F.data == "adm_add_task")
async def add_task_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(AdminTaskState.title)
    await callback.message.answer("📋 Tapşırığın başlığını yazın:", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminTaskState.title, F.text)
async def add_task_title(message: types.Message, state: FSMContext):
    await state.update_data(title=message.text.strip()[:60])
    await state.set_state(AdminTaskState.link)
    await message.answer("🔗 Linki yazın (https://t.me/...):")


@admin_router.message(AdminTaskState.link, F.text)
async def add_task_link(message: types.Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith(("https://", "http://")):
        return await message.answer("❌ Link https:// ilə başlamalıdır.")
    await state.update_data(link=link)
    await state.set_state(AdminTaskState.chat_id)
    await message.answer("🆔 Kanal/qrup ID-si (@kanal və ya -100...). Bot orada admin olmalıdır:")


@admin_router.message(AdminTaskState.chat_id, F.text)
async def add_task_chat(message: types.Message, state: FSMContext):
    chat = await bot_is_admin_in(message.text)
    if not chat:
        return await message.answer("❌ Kanal tapılmadı və ya bot orada admin deyil. Yenidən yazın:")
    await state.update_data(chat_id=chat[0])
    await state.set_state(AdminTaskState.reward)
    await message.answer(f"✅ Kanal: {h(chat[1])}\n\n💰 Hər istifadəçiyə mükafat (Coin):")


@admin_router.message(AdminTaskState.reward, F.text)
async def add_task_reward(message: types.Message, state: FSMContext):
    reward = parse_amount(message.text)
    if reward is None:
        return await message.answer("❌ Müsbət rəqəm yazın.")
    await state.update_data(reward=reward)
    await state.set_state(AdminTaskState.max_users)
    await message.answer("👥 Maksimum iştirakçı sayı:")


@admin_router.message(AdminTaskState.max_users, F.text)
async def add_task_max(message: types.Message, state: FSMContext):
    max_u = parse_int(message.text)
    if max_u is None:
        return await message.answer("❌ Müsbət tam ədəd yazın.")
    d = await state.get_data()
    await execute("INSERT INTO tasks (title, link, chat_id, reward, max_users, status, creator_id, price, created_at) "
                  "VALUES (?, ?, ?, ?, ?, 'approved', ?, 0, ?)",
                  (d["title"], d["link"], d["chat_id"], d["reward"], max_u, ADMIN_ID, now_str()))
    await state.clear()
    await message.answer(f"✅ Tapşırıq yaradıldı: {h(d['title'])} | {fmt(d['reward'])} Coin | {max_u} nəfər",
                         reply_markup=main_menu(ADMIN_ID))
    await message.answer("🛡 Admin Paneli", reply_markup=admin_kb())


@admin_router.callback_query(F.data == "adm_tasks")
async def adm_tasks(callback: types.CallbackQuery):
    tasks = await fetchall("SELECT id, title, current_users, max_users FROM tasks WHERE status = 'approved' ORDER BY id DESC")
    b = InlineKeyboardBuilder()
    for t in tasks:
        b.row(InlineKeyboardButton(text=f"🗑 #{t[0]} {t[1]} ({t[2]}/{t[3]})", callback_data=f"adm_deltask_{t[0]}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="adm_home"))
    text = ("🗂 <b>Aktiv tapşırıqlar</b>\nSilmək üçün basın (reklamlarda qalan hissə sahibinə qaytarılır)."
            if tasks else "🗂 Aktiv tapşırıq yoxdur.")
    await safe_edit(callback, text, reply_markup=b.as_markup())
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_deltask_"))
async def adm_deltask(callback: types.CallbackQuery):
    task_id = int(callback.data.split("_")[-1])
    refund, creator = 0.0, None
    async with connect() as db:
        async with db.execute("SELECT creator_id, price, current_users, max_users FROM tasks WHERE id = ?", (task_id,)) as c:
            t = await c.fetchone()
        if t:
            creator = t[0]
            if t[1] and creator and creator != ADMIN_ID:
                refund = round(t[1] * (t[3] - t[2]) / t[3], 2)
                if refund > 0:
                    await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (refund, creator))
            await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            await db.commit()
    if refund > 0:
        await safe_send(creator, f"ℹ️ Reklamınız (#{task_id}) admin tərəfindən dayandırıldı. {fmt(refund)} Coin qaytarıldı.")
    await callback.answer("🗑 Tapşırıq silindi.")
    await adm_tasks(callback)


# --- Reklam təsdiqi ---
@admin_router.callback_query(F.data == "adm_ads")
async def adm_ads(callback: types.CallbackQuery):
    ads = await fetchall("SELECT id, title, link, max_users, price, creator_id FROM tasks WHERE status = 'pending' ORDER BY id")
    if not ads:
        return await callback.answer("📢 Gözləyən reklam yoxdur.", show_alert=True)
    for a in ads:
        await callback.message.answer(f"📢 <b>Reklam #{a[0]}</b>\n📌 {h(a[1])}\n🔗 {h(a[2])}\n📦 {a[3]} nəfər | "
                                      f"💰 {fmt(a[4])} Coin\n👤 <code>{a[5]}</code>",
                                      reply_markup=ad_approve_kb(a[0]), disable_web_page_preview=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("ad_ok_"))
async def ad_approve(callback: types.CallbackQuery):
    task_id = int(callback.data.split("_")[2])
    row = await fetchone("SELECT creator_id, title FROM tasks WHERE id = ? AND status = 'pending'", (task_id,))
    if not row or not await execute("UPDATE tasks SET status = 'approved' WHERE id = ? AND status = 'pending'", (task_id,)):
        await safe_edit(callback, "⚠️ Bu reklam artıq emal edilib.")
        return await callback.answer()
    await safe_edit(callback, f"✅ Reklam #{task_id} təsdiqləndi və Görevlərə əlavə edildi.")
    await callback.answer()
    await safe_send(row[0], f"✅ Reklamınız təsdiqləndi: <b>{h(row[1])}</b>\nArtıq Görevlər bölməsində yayımlanır.")


@admin_router.callback_query(F.data.startswith("ad_no_"))
async def ad_reject(callback: types.CallbackQuery):
    task_id = int(callback.data.split("_")[2])
    async with connect() as db:
        async with db.execute("SELECT creator_id, price, title FROM tasks WHERE id = ? AND status = 'pending'", (task_id,)) as c:
            t = await c.fetchone()
        if not t:
            await safe_edit(callback, "⚠️ Bu reklam artıq emal edilib.")
            return await callback.answer()
        c = await db.execute("DELETE FROM tasks WHERE id = ? AND status = 'pending'", (task_id,))
        if c.rowcount:
            await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (t[1], t[0]))
        await db.commit()
    await safe_edit(callback, f"❌ Reklam #{task_id} rədd edildi, {fmt(t[1])} Coin istifadəçiyə qaytarıldı.")
    await callback.answer()
    await safe_send(t[0], f"❌ Reklamınız rədd edildi: <b>{h(t[2])}</b>\n💰 {fmt(t[1])} Coin balansınıza qaytarıldı.")


# --- Sifarişlər ---
@admin_router.callback_query(F.data == "adm_orders")
async def adm_orders(callback: types.CallbackQuery):
    orders = await fetchall("SELECT o.id, o.user_id, o.product_name, o.price, o.created_at, u.full_name, o.link "
                            "FROM orders o LEFT JOIN users u ON u.user_id = o.user_id "
                            "WHERE o.status = 'pending' ORDER BY o.id LIMIT 20")
    if not orders:
        return await callback.answer("📦 Gözləyən sifariş yoxdur.", show_alert=True)
    for o in orders:
        link = f"\n🔗 {h(o[6])}" if o[6] else ""
        await callback.message.answer(f"📦 <b>Sifariş #{o[0]}</b>\n👤 {h(o[5])} (<code>{o[1]}</code>)\n"
                                      f"🛒 {h(o[2])}{link}\n💰 {fmt(o[3])} Coin\n📅 {h(o[4])}",
                                      reply_markup=order_kb(o[0]), disable_web_page_preview=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("ord_ok_"))
async def order_ok(callback: types.CallbackQuery, state: FSMContext):
    order_id = int(callback.data.split("_")[2])
    if not await fetchone("SELECT 1 FROM orders WHERE id = ? AND status = 'pending'", (order_id,)):
        await safe_edit(callback, "⚠️ Bu sifariş artıq emal edilib.")
        return await callback.answer()
    await state.clear()
    await state.update_data(order_id=order_id)
    await state.set_state(AdminOrderState.delivery)
    await callback.message.answer(f"✍️ Sifariş #{order_id} üçün istifadəçiyə göndəriləcək məlumatı yazın "
                                  f"(hesab məlumatı, nömrə, kod və s.):", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminOrderState.delivery, F.text)
async def order_deliver(message: types.Message, state: FSMContext):
    order_id = (await state.get_data())["order_id"]
    row = await fetchone("SELECT user_id, product_name FROM orders WHERE id = ? AND status = 'pending'", (order_id,))
    await state.clear()
    if not row or not await execute("UPDATE orders SET status = 'completed', delivery = ? WHERE id = ? AND status = 'pending'",
                                    (message.text, order_id)):
        return await message.answer("⚠️ Bu sifariş artıq emal edilib.", reply_markup=main_menu(ADMIN_ID))
    sent = await safe_send(row[0], f"✅ <b>Sifarişiniz təhvil verildi! (#{order_id})</b>\n📦 Məhsul: {h(row[1])}\n\n"
                                   f"📄 Məlumat:\n<code>{h(message.text)}</code>")
    note = "" if sent else "\n⚠️ İstifadəçiyə mesaj çatmadı (botu bloklayıb)."
    await message.answer(f"✅ Sifariş #{order_id} təhvil verildi.{note}", reply_markup=main_menu(ADMIN_ID))


@admin_router.callback_query(F.data.startswith("ord_no_"))
async def order_no(callback: types.CallbackQuery):
    order_id = int(callback.data.split("_")[2])
    async with connect() as db:
        async with db.execute("SELECT user_id, price, product_name FROM orders WHERE id = ? AND status = 'pending'", (order_id,)) as c:
            o = await c.fetchone()
        if not o:
            await safe_edit(callback, "⚠️ Bu sifariş artıq emal edilib.")
            return await callback.answer()
        c = await db.execute("UPDATE orders SET status = 'rejected' WHERE id = ? AND status = 'pending'", (order_id,))
        if c.rowcount:
            await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (o[1], o[0]))
        await db.commit()
    await safe_edit(callback, f"❌ Sifariş #{order_id} rədd edildi, {fmt(o[1])} Coin qaytarıldı.")
    await callback.answer()
    await safe_send(o[0], f"❌ Sifarişiniz rədd edildi (#{order_id}): {h(o[2])}\n💰 {fmt(o[1])} Coin balansınıza qaytarıldı.")


# --- Promo ---
@admin_router.callback_query(F.data == "adm_promo")
async def promo_create_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(AdminPromoState.code)
    await callback.message.answer("🎟 Yeni promo kodu yazın (məsələn: XMARKET50):", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminPromoState.code, F.text)
async def promo_create_code(message: types.Message, state: FSMContext):
    code = message.text.strip().upper()
    if not code.replace("_", "").isalnum() or len(code) > 32:
        return await message.answer("❌ Kod yalnız hərf və rəqəmlərdən ibarət olmalıdır (max 32).")
    if await fetchone("SELECT 1 FROM promo WHERE code = ?", (code,)):
        return await message.answer("❌ Bu kod artıq mövcuddur. Başqa kod yazın:")
    await state.update_data(code=code)
    await state.set_state(AdminPromoState.amount)
    await message.answer("💰 Promo məbləği (Coin):")


@admin_router.message(AdminPromoState.amount, F.text)
async def promo_create_amount(message: types.Message, state: FSMContext):
    amount = parse_amount(message.text)
    if amount is None:
        return await message.answer("❌ Müsbət rəqəm yazın.")
    await state.update_data(amount=amount)
    await state.set_state(AdminPromoState.limit)
    await message.answer("👥 Neçə nəfər istifadə edə bilər?")


@admin_router.message(AdminPromoState.limit, F.text)
async def promo_create_limit(message: types.Message, state: FSMContext):
    limit = parse_int(message.text)
    if limit is None:
        return await message.answer("❌ Müsbət tam ədəd yazın.")
    d = await state.get_data()
    await execute("INSERT OR REPLACE INTO promo (code, amount, usage_limit, used) VALUES (?, ?, ?, 0)", (d["code"], d["amount"], limit))
    await state.clear()
    await message.answer(f"✅ Promo yaradıldı: <code>{h(d['code'])}</code> | {fmt(d['amount'])} Coin | {limit} nəfər",
                         reply_markup=main_menu(ADMIN_ID))


@admin_router.callback_query(F.data == "adm_promos")
async def adm_promos(callback: types.CallbackQuery):
    rows = await fetchall("SELECT code, amount, used, usage_limit FROM promo ORDER BY rowid DESC LIMIT 30")
    b = InlineKeyboardBuilder()
    for r in rows:
        b.row(InlineKeyboardButton(text=f"🗑 {r[0]} | {fmt(r[1])} | {r[2]}/{r[3]}", callback_data=f"adm_delpromo_{r[0]}"))
    b.row(InlineKeyboardButton(text="🔙 Geri", callback_data="adm_home"))
    await safe_edit(callback, "🎫 <b>Promolar</b>\nSilmək üçün basın." if rows else "🎫 Promo yoxdur.", reply_markup=b.as_markup())
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_delpromo_"))
async def adm_delpromo(callback: types.CallbackQuery):
    await execute("DELETE FROM promo WHERE code = ?", (callback.data.split("_", 2)[2],))
    await callback.answer("🗑 Promo silindi.")
    await adm_promos(callback)


# --- Dəstək cavabı ---
@admin_router.callback_query(F.data.startswith("reply_"))
async def support_reply_start(callback: types.CallbackQuery, state: FSMContext):
    target = int(callback.data.split("_")[1])
    await state.clear()
    await state.update_data(target=target)
    await state.set_state(AdminReplyState.text)
    await callback.message.answer(f"✍️ <code>{target}</code> istifadəçisinə cavabınızı yazın:", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminReplyState.text)
async def support_reply_send(message: types.Message, state: FSMContext):
    target = (await state.get_data())["target"]
    await state.clear()
    try:
        await bot.send_message(target, "💬 <b>Dəstək cavabı:</b>")
        await message.copy_to(target)
        await message.answer("✅ Cavab göndərildi.", reply_markup=main_menu(ADMIN_ID))
    except Exception:
        await message.answer("❌ Cavab çatmadı (istifadəçi botu bloklayıb).", reply_markup=main_menu(ADMIN_ID))


# --- İstifadəçi idarəsi ---
async def user_card(uid: int):
    u = await fetchone("SELECT full_name, balance, referal_count, is_blocked, joined_at FROM users WHERE user_id = ?", (uid,))
    if not u:
        return None, None
    orders = (await fetchone("SELECT COUNT(*) FROM orders WHERE user_id = ?", (uid,)))[0]
    text = (f"👤 <b>{h(u[0])}</b>\n🆔 <code>{uid}</code>\n💰 Balans: {fmt(u[1])} Coin\n"
            f"👥 Referal: {u[2]}\n📦 Sifariş: {orders}\n📅 {h(u[4] or '-')}\n"
            f"Status: {'🚫 Bloklanıb' if u[3] else '✅ Aktiv'}")
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="➕ Balans artır", callback_data=f"adm_baladd_{uid}"),
          InlineKeyboardButton(text="➖ Balans azalt", callback_data=f"adm_balsub_{uid}"))
    if uid != ADMIN_ID:
        b.row(InlineKeyboardButton(text="✅ Blokdan çıxar" if u[3] else "🚫 Blokla", callback_data=f"adm_block_{uid}"))
    b.row(InlineKeyboardButton(text="🔙 Admin Paneli", callback_data="adm_home"))
    return text, b.as_markup()


@admin_router.callback_query(F.data == "adm_user")
async def adm_user_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(AdminUserState.user_id)
    await callback.message.answer("🆔 İstifadəçinin ID-sini yazın:", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminUserState.user_id, F.text)
async def adm_user_show(message: types.Message, state: FSMContext):
    uid = parse_int(message.text)
    text, kb = await user_card(uid) if uid else (None, None)
    if not text:
        return await message.answer("❌ İstifadəçi tapılmadı. ID-ni yenidən yazın:")
    await state.clear()
    await message.answer("✅ Tapıldı.", reply_markup=main_menu(ADMIN_ID))
    await message.answer(text, reply_markup=kb)


@admin_router.callback_query(F.data.startswith("adm_block_"))
async def adm_block(callback: types.CallbackQuery):
    uid = int(callback.data.split("_")[-1])
    if uid == ADMIN_ID:
        return await callback.answer("❌ Admini bloklamaq olmaz.", show_alert=True)
    await execute("UPDATE users SET is_blocked = 1 - is_blocked WHERE user_id = ?", (uid,))
    text, kb = await user_card(uid)
    await safe_edit(callback, text, reply_markup=kb)
    await callback.answer("✅ Yeniləndi.")


@admin_router.callback_query(F.data.startswith("adm_baladd_") | F.data.startswith("adm_balsub_"))
async def adm_bal_start(callback: types.CallbackQuery, state: FSMContext):
    _, mode, uid = callback.data.split("_")
    await state.clear()
    await state.update_data(target=int(uid), mode=mode)
    await state.set_state(AdminUserState.amount)
    word = "artırılacaq" if mode == "baladd" else "azaldılacaq"
    await callback.message.answer(f"💰 Nə qədər Coin {word}?", reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(AdminUserState.amount, F.text)
async def adm_bal_apply(message: types.Message, state: FSMContext):
    amount = parse_amount(message.text)
    if amount is None:
        return await message.answer("❌ Müsbət rəqəm yazın.")
    d = await state.get_data()
    await state.clear()
    if d["mode"] == "baladd":
        await execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, d["target"]))
        await safe_send(d["target"], f"💰 Balansınıza <b>+{fmt(amount)} Coin</b> əlavə edildi.")
    else:
        await execute("UPDATE users SET balance = MAX(balance - ?, 0) WHERE user_id = ?", (amount, d["target"]))
    text, kb = await user_card(d["target"])
    await message.answer("✅ Balans yeniləndi.", reply_markup=main_menu(ADMIN_ID))
    await message.answer(text, reply_markup=kb)


# --- Hamıya mesaj ---
@admin_router.callback_query(F.data == "adm_broadcast")
async def broadcast_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(BroadcastState.text)
    await callback.message.answer("📣 Bütün istifadəçilərə göndəriləcək mesajı yazın (mətn/şəkil/video):",
                                  reply_markup=cancel_kb())
    await callback.answer()


@admin_router.message(BroadcastState.text)
async def broadcast_send(message: types.Message, state: FSMContext):
    await state.clear()
    users = await fetchall("SELECT user_id FROM users WHERE is_blocked = 0 AND user_id != ?", (ADMIN_ID,))
    await message.answer(f"⏳ Göndərilir... ({len(users)} istifadəçi)", reply_markup=main_menu(ADMIN_ID))
    ok = fail = 0
    for (uid,) in users:
        try:
            await message.copy_to(uid)
            ok += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
            try:
                await message.copy_to(uid)
                ok += 1
            except Exception:
                fail += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await message.answer(f"✅ Göndərildi: {ok}\n❌ Çatmadı: {fail}")


# ==========================================
# 🔁 DİGƏR MESAJLAR
# ==========================================
@fallback_router.message()
async def fallback(message: types.Message, state: FSMContext):
    if await state.get_state():
        return await message.answer("✍️ Zəhmət olmasa mətn yazın və ya ❌ Ləğv et basın.")
    await message.answer("🤔 Menyudan seçim edin:", reply_markup=main_menu(message.from_user.id))


@fallback_router.callback_query()
async def fallback_cb(callback: types.CallbackQuery):
    await callback.answer("⚠️ Bu düymə artıq aktiv deyil.", show_alert=True)


# ==========================================
# 🌐 VEB SERVER (hosting üçün health-check)
# ==========================================
async def health(request):
    return web.Response(text="Bot işləyir!")


async def web_server():
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080")))
    await site.start()


async def main():
    await init_db()
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())
    dp.include_routers(user_router, admin_router, fallback_router)
    await web_server()
    await bot.set_my_commands([BotCommand(command="start", description="Botu başlat")])
    await bot.delete_webhook(drop_pending_updates=True)
    dp["smm_task"] = asyncio.create_task(smm_status_worker())
    log.info("SMM panel: %s", "qoşulub" if smm_enabled() else "qoşulmayıb (SMM_API_URL / SMM_API_KEY yoxdur)")
    log.info("Bot işə düşdü...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
