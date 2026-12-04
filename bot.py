import os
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
    return "Leave Tracker & Personal Queue Bot is running!", 200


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


def get_all_left_users(limit: int = 30):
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


def get_left_user_by_id(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "SELECT user_id, full_name, username FROM left_users WHERE user_id = ?",
        (user_id,),
    )
    row = cur.fetchone()
    conn.close()
    return row


def enqueue_personal_message(target_user_id: int, target_name: str):
    msg_text = get_setting("leave_message", DEFAULT_LEAVE_MSG)
    vip_link = get_setting("vip_link", DEFAULT_VIP_LINK)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO personal_queue (target_user_id, target_name, message_text, vip_link, status, created_at)
        VALUES (?, ?, ?, ?, 'pending', ?)
        """,
        (target_user_id, target_name, msg_text, vip_link, now),
    )
    cur.execute(
        "UPDATE left_users SET last_personal_status = 'Queued' WHERE user_id = ?",
        (target_user_id,),
    )
    conn.commit()
    conn.close()


def enqueue_all_left_users() -> int:
    users = get_all_left_users(limit=500)
    for uid, name, _, _, _, _ in users:
        enqueue_personal_message(uid, name or str(uid))
    return len(users)


def get_queue_counts():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT status, COUNT(*) FROM personal_queue GROUP BY status")
    counts = dict(cur.fetchall())
    conn.close()
    return (
        counts.get("pending", 0),
        counts.get("sent", 0),
        counts.get("failed", 0),
    )


def main_panel_keyboard() -> InlineKeyboardMarkup:
    pending_c, sent_c, failed_c = get_queue_counts()
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("👀 View Left Users", callback_data="view_left_users")],
            [
                InlineKeyboardButton("✏️ Customize Message", callback_data="edit_msg"),
                InlineKeyboardButton("🔗 Update VIP Link", callback_data="edit_link"),
            ],
            [InlineKeyboardButton("👁 Preview Message", callback_data="preview_msg")],
            [
                InlineKeyboardButton(
                    f"🚀 Send Now (All Left) | Queue: {pending_c}",
                    callback_data="send_all_personal",
                )
            ],
            [
                InlineKeyboardButton(
                    f"📊 Personal Queue ({pending_c}P / {sent_c}S / {failed_c}F)",
                    callback_data="queue_stats",
                )
            ],
        ]
    )


def back_to_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("⬅️ Back to Left Panel", callback_data="back_panel")]]
    )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    await update.message.reply_text(
        "👋 Namaste! Bot active hai.\n\n"
        "Owner panel ke liye: <code>/leftpanel</code>\n"
        "Custom emoji ID nikalne ke liye kisi custom emoji par reply karke: <code>/get_emoji_id</code>",
        parse_mode=ParseMode.HTML,
    )


async def left_panel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    logger.info("/leftpanel triggered by user_id=%s", update.effective_user.id)
    if update.effective_user.id != OWNER_ID:
        return

    context.user_data.pop("awaiting", None)
    pending_c, sent_c, failed_c = get_queue_counts()
    vip_link = get_setting("vip_link", DEFAULT_VIP_LINK)

    text = (
        "🎛 <b>LEFT TRACKER & PERSONAL SENDER PANEL</b>\n\n"
        "📌 <i>Note: Is panel se <b>Send Now</b> dabane par message "
        "<b>tumhare personal account</b> queue mein jayega (bot DM se nahi).</i>\n\n"
        f"🔗 <b>VIP Link:</b> <code>{vip_link}</code>\n"
        f"📥 <b>Personal Queue:</b> Pending: <b>{pending_c}</b> | Sent: <b>{sent_c}</b> | Failed: <b>{failed_c}</b>"
    )
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=main_panel_keyboard(),
    )


async def set_vip_link_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: <code>/setviplink https://t.me/...</code>", parse_mode=ParseMode.HTML)
        return
    new_link = context.args[0].strip()
    set_setting("vip_link", new_link)
    await update.message.reply_text(f"✅ VIP Link updated:\n<code>{new_link}</code>", parse_mode=ParseMode.HTML)


async def get_emoji_id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.reply_to_message:
        await update.message.reply_text(
            "Kisi custom emoji wale message par <b>Reply</b> karke <code>/get_emoji_id</code> bhejo.",
            parse_mode=ParseMode.HTML,
        )
        return

    target = update.message.reply_to_message
    entities = target.entities or []
    found = []
    for ent in entities:
        if ent.type == "custom_emoji" and ent.custom_emoji_id:
            char = target.text[ent.offset : ent.offset + ent.length] if target.text else "⭐"
            found.append((ent.custom_emoji_id, char))

    if not found:
        await update.message.reply_text("❌ Is message mein koi custom emoji ID nahi mili.")
        return

    lines = ["✨ <b>Found Custom Emoji IDs:</b>\n"]
    for eid, ch in found:
        lines.append(f"ID: <code>{eid}</code>\nTag: <code>&lt;tg-emoji emoji-id=\"{eid}\"&gt;{ch}&lt;/tg-emoji&gt;</code>\n")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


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
        logger.info("Recorded left user: %s (%s) from %s", full_name, user.id, chat_title)


async def send_left_users_list(query, context: ContextTypes.DEFAULT_TYPE):
    users = get_all_left_users(limit=20)
    if not users:
        await query.edit_message_text(
            "📭 Abhi tak koi left user record nahi hua hai.",
            reply_markup=back_to_panel_keyboard(),
        )
        return

    await query.edit_message_text(
        f"👀 <b>Left Users ({len(users)} recent)</b>\n"
        "Har user ke saamne <b>📤 Send Now Message</b> dabane par saved message personal account queue mein jayega:\n\n"
        "👇 Neeche users ki list aur <b>Send Now</b> buttons hain:",
        parse_mode=ParseMode.HTML,
        reply_markup=back_to_panel_keyboard(),
    )

    for uid, full_name, username, left_count, last_left_at, p_status in users:
        safe_name = (full_name or "User").replace("<", "&lt;").replace(">", "&gt;")
        card_text = (
            f"👤 <b>{safe_name}</b>\n"
            f"🆔 ID: <code>{uid}</code> | {username}\n"
            f"🚪 Left: <b>{left_count}x</b> | 🕒 {last_left_at}\n"
            f"📤 Personal Status: <b>{p_status or 'Not Sent'}</b>"
        )
        btn = InlineKeyboardMarkup(
            [[InlineKeyboardButton("📤 Send Now Message", callback_data=f"send_one:{uid}")]]
        )
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=card_text,
            parse_mode=ParseMode.HTML,
            reply_markup=btn,
        )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not query.from_user:
        return
    if query.from_user.id != OWNER_ID:
        await query.answer("Owner only.", show_alert=True)
        return

    data = query.data or ""
    await query.answer()

    if data == "back_panel":
        context.user_data.pop("awaiting", None)
        pending_c, sent_c, failed_c = get_queue_counts()
        vip_link = get_setting("vip_link", DEFAULT_VIP_LINK)
        await query.edit_message_text(
            "🎛 <b>LEFT TRACKER & PERSONAL SENDER PANEL</b>\n\n"
            f"🔗 <b>VIP Link:</b> <code>{vip_link}</code>\n"
            f"📥 <b>Personal Queue:</b> Pending: <b>{pending_c}</b> | Sent: <b>{sent_c}</b> | Failed: <b>{failed_c}</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_panel_keyboard(),
        )

    elif data == "view_left_users":
        await send_left_users_list(query, context)

    elif data == "edit_msg":
        context.user_data["awaiting"] = "leave_message"
        await query.edit_message_text(
            "✏️ <b>Customize Saved Leave Message</b>\n\n"
            "Apna naya message bhejo (HTML &amp; <code>&lt;tg-emoji&gt;</code> supported hai).\n"
            "Yehi message <b>Send Now</b> dabane par personal account se bheja jayega:",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_panel_keyboard(),
        )

    elif data == "edit_link":
        context.user_data["awaiting"] = "vip_link"
        await query.edit_message_text(
            "🔗 <b>Update VIP Link</b>\n\n"
            "Apna naya VIP channel/group link bhejo (<code>https://...</code>):",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_panel_keyboard(),
        )

    elif data == "preview_msg":
        msg_text = get_setting("leave_message", DEFAULT_LEAVE_MSG)
        vip_link = get_setting("vip_link", DEFAULT_VIP_LINK)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("💎 VIP CHANNEL", url=vip_link)]])
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=msg_text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )

    elif data.startswith("send_one:"):
        try:
            target_uid = int(data.split(":", 1)[1])
        except ValueError:
            return
        row = get_left_user_by_id(target_uid)
        target_name = row[1] if row and row[1] else str(target_uid)
        enqueue_personal_message(target_uid, target_name)
        await query.edit_message_text(
            f"✅ <b>Send Now Queued!</b>\n\n"
            f"👤 User: <b>{target_name}</b> (<code>{target_uid}</code>)\n"
            f"📤 Message ab <b>tumhare personal account</b> (<code>personal_sender.py</code>) se queue mein send hoga.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_panel_keyboard(),
        )

    elif data == "send_all_personal":
        total = enqueue_all_left_users()
        await query.edit_message_text(
            f"🚀 <b>Send Now (All Left Users) Queued!</b>\n\n"
            f"Total users queued: <b>{total}</b>\n"
            f"📤 Saved message tumhare personal account queue mein daal diya gaya hai.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_panel_keyboard(),
        )

    elif data == "queue_stats":
        pending_c, sent_c, failed_c = get_queue_counts()
        await query.edit_message_text(
            "📊 <b>Personal Account Queue Status</b>\n\n"
            f"⏳ Pending: <b>{pending_c}</b>\n"
            f"✅ Sent: <b>{sent_c}</b>\n"
            f"❌ Failed: <b>{failed_c}</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_panel_keyboard(),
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
        await update.message.reply_text(
            "✅ <b>Saved Leave Message Update Ho Gaya!</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_panel_keyboard(),
        )
    elif awaiting == "vip_link":
        clean_link = text.strip()
        set_setting("vip_link", clean_link)
        context.user_data.pop("awaiting", None)
        await update.message.reply_text(
            f"✅ <b>VIP Link Update Ho Gaya!</b>\n<code>{clean_link}</code>",
            parse_mode=ParseMode.HTML,
            reply_markup=main_panel_keyboard(),
        )


def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN environment variable missing hai!")

    init_db()
    Thread(target=run_flask, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("leftpanel", left_panel_cmd))
    app.add_handler(CommandHandler("setviplink", set_vip_link_cmd))
    app.add_handler(CommandHandler("get_emoji_id", get_emoji_id_cmd))
    app.add_handler(ChatMemberHandler(track_group_leave, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_input_handler))

    logger.info("Bot is running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
