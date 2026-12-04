import os
import re
import time
import sqlite3
import logging
from datetime import datetime
from threading import Thread
from flask import Flask
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

try:
    from telethon.sync import TelegramClient
    from telethon.sessions import StringSession
    from telethon.errors import FloodWaitError, UserPrivacyRestrictedError, PeerIdInvalidError
    TELETHON_AVAILABLE = True
except Exception:
    TELETHON_AVAILABLE = False

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "6054005253"))
DB_PATH = os.getenv("DB_PATH", "left_records.db")
PORT = int(os.getenv("PORT", "10000"))

TG_API_ID = int(os.getenv("TG_API_ID", "0"))
TG_API_HASH = os.getenv("TG_API_HASH", "").strip()
TG_SESSION_STRING = os.getenv("TG_SESSION_STRING", "").strip()
PERSONAL_SEND_DELAY = float(os.getenv("PERSONAL_SEND_DELAY", "2"))

DEFAULT_LEAVE_MSG = (
    '<tg-emoji emoji-id="6240152061598504832">👑</tg-emoji> '
    "<b>Bhai, aapne VIP Group leave kar diya hai!</b> "
    '<tg-emoji emoji-id="6237566212113439399">🚨</tg-emoji>\n\n'
    "Lagta hai <b>galti se</b> leave ho gaya hai—VIP group mein sirf "
    "<b>SURESHOT</b> hi aa rahe hain "
    '<tg-emoji emoji-id="6239780774560668275">🔥</tg-emoji>\n\n'
    "Ek bhi signal miss mat karo! Turant wapas join karne ke liye neeche "
    "<b>VIP CHANNEL</b> button par click karo "
    '<tg-emoji emoji-id="6222198028854367391">👇</tg-emoji>'
    '<tg-emoji emoji-id="6323399149249109357">💎</tg-emoji>'
    '<tg-emoji emoji-id="6323267435487041753">🚀</tg-emoji>'
)

DEFAULT_VIP_LINK = "https://t.me/+nQIMjGjxR6gzNDJl"

web_app = Flask(__name__)


@web_app.route("/")
def home():
    return "Bot is running!", 200


def run_flask():
    web_app.run(host="0.0.0.0", port=PORT, use_reloader=False)


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS left_users (
            user_id INTEGER PRIMARY KEY,
            full_name TEXT,
            username TEXT,
            chat_id INTEGER,
            chat_title TEXT,
            left_count INTEGER DEFAULT 1,
            last_left_at TEXT,
            last_personal_status TEXT DEFAULT 'Not Sent'
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS bot_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS personal_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_user_id INTEGER NOT NULL,
            target_name TEXT,
            message_text TEXT NOT NULL,
            vip_link TEXT,
            status TEXT DEFAULT 'pending',
            error_info TEXT,
            created_at TEXT,
            sent_at TEXT
        )
        """
    )
    cur.execute(
        "INSERT OR IGNORE INTO bot_settings (key, value) VALUES (?, ?)",
        ("leave_message", DEFAULT_LEAVE_MSG),
    )
    cur.execute(
        "INSERT OR IGNORE INTO bot_settings (key, value) VALUES (?, ?)",
        ("vip_link", DEFAULT_VIP_LINK),
    )
    conn.commit()
    conn.close()


def get_setting(key: str, default: str = "") -> str:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row and row[0] else default


def set_setting(key: str, value: str) -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO bot_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()
    conn.close()


def upsert_left_user(user_id: int, full_name: str, username: str, chat_id: int, chat_title: str):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO left_users (user_id, full_name, username, chat_id, chat_title, left_count, last_left_at)
        VALUES (?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            full_name = excluded.full_name,
            username = excluded.username,
            chat_id = excluded.chat_id,
            chat_title = excluded.chat_title,
            left_count = left_users.left_count + 1,
            last_left_at = excluded.last_left_at
        """,
        (user_id, full_name, username, chat_id, chat_title, now),
    )
    conn.commit()
    conn.close()


def get_all_left_users(limit: int = 500):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT user_id, full_name, username, left_count, last_left_at, last_personal_status
        FROM left_users
        ORDER BY last_left_at DESC
        LIMIT ?
        """,
        (limit,),
    )
    rows = cur.fetchall()
    conn.close()
    return rows


def enqueue_all_left_users() -> int:
    users = get_all_left_users(limit=500)
    msg_text = get_setting("leave_message", DEFAULT_LEAVE_MSG)
    vip_link = get_setting("vip_link", DEFAULT_VIP_LINK)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    for uid, name, _, _, _, _ in users:
        cur.execute(
            """
            INSERT INTO personal_queue (target_user_id, target_name, message_text, vip_link, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
            """,
            (uid, name or str(uid), msg_text, vip_link, now),
        )
        cur.execute(
            "UPDATE left_users SET last_personal_status = 'Queued' WHERE user_id = ?",
            (uid,),
        )
    conn.commit()
    conn.close()
    return len(users)


def html_to_plain_text(html_str: str) -> str:
    text = re.sub(r"<tg-emoji[^>]*>(.*?)</tg-emoji>", r"\1", html_str, flags=re.DOTALL)
    text = re.sub(r"</?(b|strong|i|em|u|code|pre)>", "", text)
    return text.strip()


def fetch_pending_queue():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, target_user_id, message_text, vip_link FROM personal_queue WHERE status = 'pending' ORDER BY id ASC LIMIT 50"
    )
    rows = cur.fetchall()
    conn.close()
    return rows


def mark_queue_status(queue_id: int, target_user_id: int, status: str, err: str = ""):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "UPDATE personal_queue SET status = ?, error_info = ?, sent_at = ? WHERE id = ?",
        (status, err[:300], now, queue_id),
    )
    label = "Sent (Personal)" if status == "sent" else f"Failed ({err[:40]})"
    cur.execute(
        "UPDATE left_users SET last_personal_status = ? WHERE user_id = ?",
        (label, target_user_id),
    )
    conn.commit()
    conn.close()


def personal_sender_worker():
    if not TELETHON_AVAILABLE or not TG_API_ID or not TG_API_HASH or not TG_SESSION_STRING:
        logger.warning("Personal sender worker idle: Telethon credentials not fully configured.")
        return

    try:
        client = TelegramClient(StringSession(TG_SESSION_STRING), TG_API_ID, TG_API_HASH)
        client.connect()
        if not client.is_user_authorized():
            logger.error("Personal Telegram session is not authorized.")
            return
        logger.info("Personal account sender worker started.")
    except Exception as exc:
        logger.error("Failed to start personal sender worker: %s", exc)
        return

    while True:
        try:
            rows = fetch_pending_queue()
            if not rows:
                time.sleep(2)
                continue

            for q_id, target_uid, msg_html, vip_link in rows:
                body = html_to_plain_text(msg_html)
                if vip_link:
                    body = f"{body}\n\n💎 VIP CHANNEL: {vip_link}"

                try:
                    client.send_message(target_uid, body)
                    mark_queue_status(q_id, target_uid, "sent", "")
                    time.sleep(PERSONAL_SEND_DELAY)
                except FloodWaitError as fw:
                    mark_queue_status(q_id, target_uid, "failed", f"FloodWait {fw.seconds}s")
                    time.sleep(min(fw.seconds, 15))
                except UserPrivacyRestrictedError:
                    mark_queue_status(q_id, target_uid, "failed", "Privacy restricted")
                except PeerIdInvalidError:
                    mark_queue_status(q_id, target_uid, "failed", "Peer invalid")
                except Exception as exc:
                    mark_queue_status(q_id, target_uid, "failed", str(exc))
        except Exception as exc:
            logger.error("Personal queue loop error: %s", exc)
            time.sleep(3)


def left_list_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📤 Send Message to All Members", callback_data="send_msg_all_members")],
            [InlineKeyboardButton("✏️ Edit Message", callback_data="edit_msg"), InlineKeyboardButton("🔗 Edit VIP Link", callback_data="edit_link")],
        ]
    )


async def left_list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    context.user_data.pop("awaiting", None)
    users = get_all_left_users(limit=100)

    if not users:
        await update.message.reply_text(
            "📭 Abhi koi left member record nahi hai.",
            reply_markup=left_list_keyboard(),
        )
        return

    lines = [f"📋 <b>Left Members List ({len(users)})</b>\n"]
    for idx, (uid, name, username, count, left_at, p_status) in enumerate(users, start=1):
        safe_name = (name or "User").replace("<", "&lt;").replace(">", "&gt;")
        lines.append(
            f"{idx}. <b>{safe_name}</b> | <code>{uid}</code> | {username} | Left: <b>{count}x</b> | {p_status or 'Not Sent'}"
        )

    full_text = "\n".join(lines)
    if len(full_text) > 3900:
        full_text = full_text[:3900] + "\n...aur bhi members list mein hain."

    await update.message.reply_text(
        full_text,
        parse_mode=ParseMode.HTML,
        reply_markup=left_list_keyboard(),
    )


async def track_group_leave(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cm = update.chat_member
    if not cm or not cm.old_chat_member or not cm.new_chat_member:
        return

    old_status = cm.old_chat_member.status
    new_status = cm.new_chat_member.status
    user = cm.new_chat_member.user

    if not user or user.is_bot:
        return

    was_member = old_status in ("member", "administrator", "creator", "restricted")
    left_now = new_status in ("left", "banned")

    if was_member and left_now:
        full_name = user.full_name or str(user.id)
        username = f"@{user.username}" if user.username else "No Username"
        chat_title = cm.chat.title or str(cm.chat.id)
        upsert_left_user(user.id, full_name, username, cm.chat.id, chat_title)


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not query.from_user:
        return
    if query.from_user.id != OWNER_ID:
        await query.answer("Owner only.", show_alert=True)
        return

    data = query.data or ""
    await query.answer()

    if data == "send_msg_all_members":
        total = enqueue_all_left_users()
        await query.edit_message_text(
            f"✅ <b>Send Message to All Members</b> trigger ho gaya!\n\n"
            f"Total members queued: <b>{total}</b>\n"
            f"Message tumhare personal account se send ho raha hai.",
            parse_mode=ParseMode.HTML,
            reply_markup=left_list_keyboard(),
        )

    elif data == "edit_msg":
        context.user_data["awaiting"] = "leave_message"
        await query.edit_message_text(
            "✏️ Naya message bhejo jo sabhi left members ko personal account se jayega:",
            parse_mode=ParseMode.HTML,
        )

    elif data == "edit_link":
        context.user_data["awaiting"] = "vip_link"
        await query.edit_message_text(
            "🔗 Naya VIP link bhejo (<code>https://...</code>):",
            parse_mode=ParseMode.HTML,
        )


async def text_input_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    awaiting = context.user_data.get("awaiting")
    if not awaiting:
        return

    text = update.message.text or ""
    if awaiting == "leave_message":
        set_setting("leave_message", text)
        context.user_data.pop("awaiting", None)
        await update.message.reply_text("✅ Message save ho gaya!", reply_markup=left_list_keyboard())
    elif awaiting == "vip_link":
        set_setting("vip_link", text.strip())
        context.user_data.pop("awaiting", None)
        await update.message.reply_text("✅ VIP link save ho gaya!", reply_markup=left_list_keyboard())


def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN missing hai!")

    init_db()
    Thread(target=run_flask, daemon=True).start()
    Thread(target=personal_sender_worker, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("leftlist", left_list_cmd))
    app.add_handler(CommandHandler("leftpanel", left_list_cmd))
    app.add_handler(ChatMemberHandler(track_group_leave, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_input_handler))

    logger.info("Bot is running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
        
