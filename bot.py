
import os
import json
import hmac
import hashlib
import sqlite3
import time
from urllib.parse import parse_qsl
from datetime import datetime, timezone

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
PORT = int(os.getenv("PORT", "8080"))

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

db = sqlite3.connect("good_millovin.db")
db.row_factory = sqlite3.Row

db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    stars_balance INTEGER NOT NULL DEFAULT 0,
    last_bonus TEXT
);

CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    amount INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gift_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    gift_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);
""")
db.commit()


def ensure_user(user):
    db.execute(
        """INSERT INTO users(user_id, username)
           VALUES (?, ?)
           ON CONFLICT(user_id) DO UPDATE SET username=excluded.username""",
        (user["id"], user.get("username"))
    )
    db.commit()


def verify_init_data(init_data):
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = values.pop("hash")
        check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(values.items())
        )
        secret = hmac.new(
            b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
        ).digest()
        calculated = hmac.new(
            secret, check_string.encode(), hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated, received_hash):
            return None

        auth_date = int(values["auth_date"])
        if time.time() - auth_date > 86400:
            return None

        return json.loads(values["user"])
    except (ValueError, KeyError, TypeError):
        return None


def get_user(request):
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    user = verify_init_data(init_data)
    if not user:
        return None
    ensure_user(user)
    return user


async def auth(request):
    user = get_user(request)
    if not user:
        return web.json_response({"error": "Unauthorized"}, status=401)

    row = db.execute(
        "SELECT stars_balance FROM users WHERE user_id=?",
        (user["id"],)
    ).fetchone()

    return web.json_response({
        "user_id": user["id"],
        "username": user.get("username"),
        "stars_balance": row["stars_balance"]
    })


async def history(request):
    user = get_user(request)
    if not user:
        return web.json_response({"error": "Unauthorized"}, status=401)

    rows = db.execute(
        """SELECT kind, amount, created_at FROM operations
           WHERE user_id=? ORDER BY id DESC LIMIT 50""",
        (user["id"],)
    ).fetchall()

    return web.json_response({"history": [dict(row) for row in rows]})


async def bonus(request):
    user = get_user(request)
    if not user:
        return web.json_response({"error": "Unauthorized"}, status=401)

    now = datetime.now(timezone.utc)
    row = db.execute(
        "SELECT last_bonus FROM users WHERE user_id=?",
        (user["id"],)
    ).fetchone()

    if row["last_bonus"]:
        previous = datetime.fromisoformat(row["last_bonus"])
        if (now - previous).total_seconds() < 86400:
            return web.json_response(
                {"error": "Bonus already claimed"}, status=409
            )

    db.execute(
        """UPDATE users SET stars_balance=stars_balance+10,
           last_bonus=? WHERE user_id=?""",
        (now.isoformat(), user["id"])
    )
    db.execute(
        """INSERT INTO operations(user_id,kind,amount,created_at)
           VALUES (?, 'daily_bonus', 10, ?)""",
        (user["id"], now.isoformat())
    )
    db.commit()

    return web.json_response({
        "success": True,
        "stars_balance": db.execute(
            "SELECT stars_balance FROM users WHERE user_id=?",
            (user["id"],)
        ).fetchone()["stars_balance"]
    })


async def gift_request(request):
    user = get_user(request)
    if not user:
        return web.json_response({"error": "Unauthorized"}, status=401)

    try:
        data = await request.json()
        gift_name = str(data.get("gift_name", "")).strip()
        if not gift_name or len(gift_name) > 100:
            raise ValueError()
    except (ValueError, TypeError):
        return web.json_response({"error": "Invalid gift"}, status=400)

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """INSERT INTO gift_requests(user_id,gift_name,created_at)
           VALUES (?,?,?)""",
        (user["id"], gift_name, now)
    )
    db.commit()

    await bot.send_message(
        ADMIN_ID,
        f"🎁 Новая заявка GOOD MILLOVIN\n"
        f"Игрок: {user['id']}\nПодарок: {gift_name}"
    )

    return web.json_response({"success": True, "status": "pending"})


async def start_command(message: Message):
    await message.answer(
        "⭐ GOOD MILLOVIN\n"
        "Открой Mini App, чтобы продолжить."
    )


@dp.message(CommandStart())
async def start(message: Message):
    await start_command(message)


async def handle_options(request):
    response = web.Response(status=204)
    response.headers["Access-Control-Allow-Origin"] = (
        "https://goodmillovin.github.io"
    )
    response.headers["Access-Control-Allow-Headers"] = (
        "Content-Type, X-Telegram-Init-Data"
    )
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@web.middleware
async def cors_middleware(request, handler):
    if request.method == "OPTIONS":
        return await handle_options(request)

    response = await handler(request)
    origin = request.headers.get("Origin")
    if origin == "https://goodmillovin.github.io":
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Headers"] = (
            "Content-Type, X-Telegram-Init-Data"
        )
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


async def run_web():
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_route("OPTIONS", "/{tail:.*}", handle_options)
    app.router.add_get("/api/auth", auth)
    app.router.add_get("/api/history", history)
    app.router.add_post("/api/bonus", bonus)
    app.router.add_post("/api/gift", gift_request)
    app.router.add_get("/", lambda request: web.Response(text="GOOD MILLOVIN API OK"))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    return runner


async def main():
    runner = await run_web()
    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
