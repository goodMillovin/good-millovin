
import os
import sqlite3
from datetime import datetime, timezone, timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher(storage=MemoryStorage())

db = sqlite3.connect("good_millovin.db")
db.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    balance REAL DEFAULT 0,
    last_bonus TEXT
)
""")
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
db.commit()


class WithdrawState(StatesGroup):
    amount = State()


def menu():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👤 Профиль"),
             KeyboardButton(text="🎁 Бонус")],
            [KeyboardButton(text="⭐ Вывести Stars"),
             KeyboardButton(text="🎮 Игры")],
            [KeyboardButton(text="🎁 Кейсы"),
             KeyboardButton(text="ℹ️ Помощь")]
        ],
        resize_keyboard=True
    )


@dp.message(Command("start"))
async def start(message: Message):
    db.execute(
        "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
        (message.from_user.id, message.from_user.username)
    )
    db.execute(
        "UPDATE users SET username=? WHERE user_id=?",
        (message.from_user.username, message.from_user.id)
    )
    db.commit()

    await message.answer(
        "💎 <b>Добро пожаловать в GOOD MILLOVIN!</b>\n\n"
        "Здесь доступны профиль, бонусы и заявки на вывод Stars.",
        reply_markup=menu()
    )


@dp.message(Command("id"))
async def show_id(message: Message):
    await message.answer(f"Твой Telegram ID: <code>{message.from_user.id}</code>")


@dp.message(F.text == "👤 Профиль")
async def profile(message: Message):
    row = db.execute(
        "SELECT balance FROM users WHERE user_id=?",
        (message.from_user.id,)
    ).fetchone()

    balance = row[0] if row else 0
    await message.answer(
        f"👤 <b>Твой профиль</b>\n\n"
        f"ID: <code>{message.from_user.id}</code>\n"
        f"Баланс: <b>{balance:.2f} ₽</b>"
    )


@dp.message(F.text == "🎁 Бонус")
async def bonus(message: Message):
    user_id = message.from_user.id
    now = datetime.now(timezone.utc)

    row = db.execute(
        "SELECT last_bonus FROM users WHERE user_id=?",
        (user_id,)
    ).fetchone()

    if not row:
        db.execute(
            "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
            (user_id, message.from_user.username)
        )
        last_bonus = None
    else:
        last_bonus = row[0]

    if last_bonus:
        previous = datetime.fromisoformat(last_bonus)
        remaining = timedelta(hours=24) - (now - previous)

        if remaining.total_seconds() > 0:
            hours = int(remaining.total_seconds() // 3600)
            minutes = int((remaining.total_seconds() % 3600) // 60)
            await message.answer(
                f"⏳ Следующий бонус будет доступен через "
                f"{hours} ч. {minutes} мин."
            )
            return

    db.execute(
        "UPDATE users SET balance=balance+5, last_bonus=? WHERE user_id=?",
        (now.isoformat(), user_id)
    )
    db.commit()

    await message.answer("🎉 Бонус 5 ₽ начислен! Возвращайся через 24 часа.")


@dp.message(F.text == "⭐ Вывести Stars")
async def withdraw_start(message: Message, state: FSMContext):
    await state.set_state(WithdrawState.amount)
    await message.answer(
        "⭐ Введи количество Telegram Stars для заявки.\n"
        "Минимальная сумма — 120 ⭐."
    )


@dp.message(WithdrawState.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = int(message.text.strip())
    except (ValueError, AttributeError):
        await message.answer("Введи целое число, например 120.")
        return

    if amount < 120:
        await message.answer("Минимальный вывод — 120 ⭐.")
        return

    if ADMIN_ID == 0:
        await message.answer(
            "Заявки пока не настроены. Владелец должен подключить "
            "свой Telegram ID в настройках сервера."
        )
        await state.clear()
        return

    user = message.from_user
    username = f"@{user.username}" if user.username else "без username"

    cursor = db.execute(
        """INSERT INTO withdrawals
        (user_id, username, amount, created_at)
        VALUES (?, ?, ?, ?)""",
        (
            user.id,
            username,
            amount,
            datetime.now(timezone.utc).isoformat()
        )
    )
    db.commit()
    request_id = cursor.lastrowid

    buttons = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Одобрить",
                callback_data=f"withdraw:approve:{request_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"withdraw:reject:{request_id}"
            )
        ]
    ])

    await bot.send_message(
        ADMIN_ID,
        f"⭐ <b>Новая заявка на вывод</b>\n\n"
        f"Заявка №{request_id}\n"
        f"Пользователь: {username}\n"
        f"Telegram ID: <code>{user.id}</code>\n"
        f"Сумма: <b>{amount} ⭐</b>",
        reply_markup=buttons
    )

    await message.answer(
        f"✅ Заявка №{request_id} отправлена владельцу на рассмотрение."
    )
    await state.clear()


@dp.callback_query(F.data.startswith("withdraw:"))
async def handle_withdrawal(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    _, action, request_id = callback.data.split(":")
    status = "approved" if action == "approve" else "rejected"

    row = db.execute(
        "SELECT user_id, amount, status FROM withdrawals WHERE id=?",
        (request_id,)
    ).fetchone()

    if not row or row[2] != "pending":
        await callback.answer("Заявка уже обработана.")
        return

    db.execute(
        "UPDATE withdrawals SET status=? WHERE id=?",
        (status, request_id)
    )
    db.commit()

    user_id, amount, _ = row
    if status == "approved":
        result = "✅ Заявка одобрена владельцем. Перевод Stars выполняется отдельно."
        admin_result = "Заявка одобрена."
    else:
        result = "❌ Заявка на вывод отклонена владельцем."
        admin_result = "Заявка отклонена."

    await bot.send_message(user_id, result)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer(admin_result)


@dp.message(F.text == "🎮 Игры")
async def games(message: Message):
    await message.answer(
        "🎮 Игры GOOD MILLOVIN:\n"
        "🚀 Rocket\n💣 Mines\n🃏 Blackjack\n🌪 Storm\n\n"
        "Игровой режим пока готовится."
    )


@dp.message(F.text == "🎁 Кейсы")
async def cases(message: Message):
    await message.answer(
        "🎁 Кейсы GOOD MILLOVIN:\n"
        "Standard • Premium • Legendary • VIP\n\n"
        "Раздел готовится к запуску."
    )


@dp.message(F.text == "ℹ️ Помощь")
async def help_message(message: Message):
    await message.answer(
        "По вопросам работы GOOD MILLOVIN обращайся к владельцу: @xsekee"
    )


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
