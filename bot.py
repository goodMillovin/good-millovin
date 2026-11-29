
import os
import json
import hmac
import hashlib
import sqlite3
import asyncio
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
    WebAppInfo
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", "8080"))
WEBAPP_URL = "https://goodmillovin.github.io/good-millovin/"

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher(storage=MemoryStorage())

db = sqlite3.connect("good_millovin.db")
db.row_factory = sqlite3.Row

db.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    balance REAL DEFAULT 0,
    last_bonus TEXT
)
""")

# Новый внутренний баланс Stars
columns = [r["name"] for r in db.execute("PRAGMA table_info(users)")]
if "stars_balance" not in columns:
    db.execute(
        "ALTER TABLE users ADD COLUMN stars_balance INTEGER DEFAULT 0"
    )

db.execute("""
CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    amount INTEGER,
    status TEXT DEFAULT 'pending',
    created_at TEXT
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS asset_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    kind TEXT,
    amount INTEGER DEFAULT 0,
    nft_url TEXT,
    note TEXT,
    status TEXT DEFAULT 'pending',
    created_at TEXT
)
""")
db.commit()


class WithdrawState(StatesGroup):
    amount = State()


def ensure_user(user_id, username=None):
    db.execute(
        "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
        (user_id, username)
    )
    db.execute(
        "UPDATE users SET username=? WHERE user_id=?",
        (username, user_id)
    )
    db.commit()


def verify_init_data(init_data):
    if not init_data:
        return None

    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = values.pop("hash", None)

        if not received_hash:
            return None

        auth_date = int(values.get("auth_date", "0"))
        now = int(datetime.now(timezone.utc).timestamp())

        if auth_date > now + 30 or now - auth_date > 86400:
            return None

        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(values.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        user = json.loads(values.get("user", "{}"))

        if not user.get("id"):
            return None

        return user

    except (ValueError, TypeError, json.JSONDecodeError):
        return None


async def authenticated_user(request):
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    return verify_init_data(init_data)


async def api_auth(request):
    user = await authenticated_user(request)

    if not user:
        return web.json_response(
            {"ok": False, "error": "Telegram authentication failed"},
            status=401
        )

    ensure_user(user["id"], user.get("username"))

    row = db.execute(
        "SELECT stars_balance FROM users WHERE user_id=?",
        (user["id"],)
    ).fetchone()

    return web.json_response({
        "ok": True,
        "user": {
            "id": user["id"],
            "first_name": user.get("first_name", ""),
            "username": user.get("username", "")
        },
        "stars_balance": row["stars_balance"] or 0
    })


async def api_history(request):
    user = await authenticated_user(request)

    if not user:
        return web.json_response({"ok": False}, status=401)

    rows = db.execute("""
        SELECT id, kind, amount, nft_url, status, created_at
        FROM asset_requests
        WHERE user_id=?
        ORDER BY id DESC LIMIT 30
    """, (user["id"],)).fetchall()

    return web.json_response({
        "ok": True,
        "history": [dict(row) for row in rows]
    })


async def api_nft(request):
    user = await authenticated_user(request)

    if not user:
        return web.json_response({"ok": False}, status=401)

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    url = str(data.get("url", "")).strip()

    if not url.startswith(("https://", "http://")) or len(url) > 1000:
        return web.json_response(
            {"ok": False, "error": "Invalid NFT URL"},
            status=400
        )

    ensure_user(user["id"], user.get("username"))

    cursor = db.execute("""
        INSERT INTO asset_requests
        (user_id, username, kind, nft_url, status, created_at)
        VALUES (?, ?, 'nft_in', ?, 'pending', ?)
    """, (
        user["id"],
        user.get("username"),
        url,
        datetime.now(timezone.utc).isoformat()
    ))
    db.commit()

    request_id = cursor.lastrowid

    if ADMIN_ID:
        try:
            await bot.send_message(
                ADMIN_ID,
                "💎 <b>Новая NFT-заявка</b>\n\n"
                f"Заявка №{request_id}\n"
                f"Пользователь: @{user.get('username') or 'без username'}\n"
                f"ID: <code>{user['id']}</code>\n"
                f"Ссылка: {url}"
            )
        except Exception:
            pass

    return web.json_response({
        "ok": True,
        "request_id": request_id
    })


def menu():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👤 Профиль"),
             KeyboardButton(text="⭐ Stars")],
            [KeyboardButton(text="⭐ Вывести Stars"),
             KeyboardButton(text="💎 NFT")],
            [KeyboardButton(text="🎮 Игры"),
             KeyboardButton(text="🎁 Кейсы")],
            [KeyboardButton(text="📱 Открыть Mini App",
                            web_app=WebAppInfo(url=WEBAPP_URL))],
            [KeyboardButton(text="ℹ️ Помощь")]
        ],
        resize_keyboard=True
    )


@dp.message(Command("start"))
async def start(message: Message):
    ensure_user(message.from_user.id, message.from_user.username)

    await message.answer(
        "💎 <b>GOOD MILLOVIN</b>\n\n"
        "Добро пожаловать! Открой Mini App, чтобы пользоваться приложением.",
        reply_markup=menu()
    )


@dp.message(Command("id"))
async def show_id(message: Message):
    await message.answer(
        f"Твой Telegram ID: <code>{message.from_user.id}</code>"
    )


@dp.message(F.text == "👤 Профиль")
async def profile(message: Message):
    ensure_user(message.from_user.id, message.from_user.username)

    row = db.execute(
        "SELECT stars_balance FROM users WHERE user_id=?",
        (message.from_user.id,)
    ).fetchone()

    await message.answer(
        "👤 <b>Твой профиль</b>\n\n"
        f"ID: <code>{message.from_user.id}</code>\n"
        f"Внутренний баланс: <b>{row['stars_balance']} ⭐</b>\n\n"
        "Это внутренний учёт, не подтверждение перевода Telegram Stars."
    )


@dp.message(F.text == "⭐ Stars")
async def stars_info(message: Message):
    await message.answer(
        "⭐ <b>Telegram Stars</b>\n\n"
        "Пополнение и вывод требуют проверки платежа и ручной обработки владельцем."
    )


@dp.message(F.text == "💎 NFT")
async def nft_info(message: Message):
    await message.answer(
        "💎 NFT-заявки можно отправить через Mini App.\n"
        "Владелец проверяет ссылку и вручную рассматривает заявку."
    )


@dp.message(F.text == "⭐ Вывести Stars")
async def withdraw_start(message: Message, state: FSMContext):
    await state.set_state(WithdrawState.amount)
    await message.answer("Введи количество Stars для заявки.")


@dp.message(WithdrawState.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = int(message.text.strip())
    except (ValueError, AttributeError):
        await message.answer("Введи целое число.")
        return

    if amount < 1:
        await message.answer("Количество должно быть больше нуля.")
        return

    if not ADMIN_ID:
        await message.answer("Заявки пока не настроены.")
        await state.clear()
        return

    user = message.from_user
    ensure_user(user.id, user.username)
    username = f"@{user.username}" if user.username else "без username"

    cursor = db.execute("""
        INSERT INTO withdrawals
        (user_id, username, amount, created_at)
        VALUES (?, ?, ?, ?)
    """, (
        user.id,
        username,
        amount,
        datetime.now(timezone.utc).isoformat()
    ))
    db.commit()

    request_id = cursor.lastrowid

    buttons = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ Одобрить",
            callback_data=f"withdraw:approve:{request_id}"
        ),
        InlineKeyboardButton(
            text="❌ Отклонить",
            callback_data=f"withdraw:reject:{request_id}"
        )
    ]])

    await bot.send_message(
        ADMIN_ID,
        "⭐ <b>Новая заявка на вывод</b>\n\n"
        f"Заявка №{request_id}\n"
        f"Пользователь: {username}\n"
        f"Telegram ID: <code>{user.id}</code>\n"
        f"Сумма: <b>{amount} ⭐</b>",
        reply_markup=buttons
    )

    await message.answer(
        f"Заявка №{request_id} отправлена владельцу на рассмотрение."
    )
    await state.clear()


@dp.callback_query(F.data.startswith("withdraw:"))
async def handle_withdrawal(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    _, action, request_id = callback.data.split(":")

    row = db.execute(
        "SELECT user_id, status FROM withdrawals WHERE id=?",
        (request_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await callback.answer("Заявка уже обработана.")
        return

    status = "approved" if action == "approve" else "rejected"

    db.execute(
        "UPDATE withdrawals SET status=? WHERE id=?",
        (status, request_id)
    )
    db.commit()

    text = (
        "Заявка одобрена. Фактический перевод Stars выполняется отдельно."
        if status == "approved"
        else "Заявка отклонена владельцем."
    )

    await bot.send_message(row["user_id"], text)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Статус обновлён.")


@dp.message(F.text == "🎮 Игры")
async def games(message: Message):
    await message.answer("🎮 Игры доступны в Mini App.")


@dp.message(F.text == "🎁 Кейсы")
async def cases(message: Message):
    await message.answer("🎁 Кейсы доступны в Mini App.")


@dp.message(F.text == "ℹ️ Помощь")
async def help_message(message: Message):
    await message.answer(
        "По вопросам работы GOOD MILLOVIN обращайся к владельцу: @xsekee"
    )


async def main():
    app = web.Application()
    app.router.add_post("/api/auth", api_auth)
    app.router.add_get("/api/history", api_history)
    app.router.add_post("/api/nft", api_nft)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    print(f"Mini App API запущен на порту {PORT}")

    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())

@dp.message(F.text == "🎁 Бонус")
async def daily_bonus(message: Message):
    user = message.from_user
    ensure_user(user.id, user.username)

    now = datetime.now(timezone.utc)

    row = db.execute(
        "SELECT last_bonus FROM users WHERE user_id=?",
        (user.id,)
    ).fetchone()

    last_bonus = row["last_bonus"]

    if last_bonus:
        previous = datetime.fromisoformat(last_bonus)
        remaining = timedelta(hours=24) - (now - previous)

        if remaining.total_seconds() > 0:
            hours = int(remaining.total_seconds() // 3600)
            minutes = int((remaining.total_seconds() % 3600) // 60)
            await message.answer(
                f"⏳ Следующий бонус через {hours} ч. {minutes} мин."
            )
            return

    db.execute(
        "UPDATE users SET stars_balance = COALESCE(stars_balance, 0) + 10, "
        "last_bonus = ? WHERE user_id = ?",
        (now.isoformat(), user.id)
    )
    db.commit()

    await message.answer("🎉 Начислено +10 ⭐! Возвращайся через 24 часа.")
