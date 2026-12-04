import html
import os
import sqlite3
import threading
from dotenv import load_dotenv
from flask import Flask
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "6054005253"))
DEFAULT_VIP_LINK = os.getenv("VIP_CHANNEL_URL", "https://t.me/+nQIMjGjxR6gzNDJl").strip()
LEAVE_DB = "left_records.db"

DEFAULT_LEAVE_MSG = (
    '<tg-emoji emoji-id="5427009714745517609">🚨</tg-emoji> <b>Bhai {name}, aapne VIP Group leave kar diya hai!</b>\n\n'
    "Lagta hai <b>galti se</b> leave ho gaya hai—VIP group mein sirf <b>SURESHOT</b> hi aa rahe hain 🔥✅\n\n"
    'Ek bhi signal miss mat karo! Turant wapas join karne ke liye neeche <b>VIP CHANNEL</b> button par click karo <tg-emoji emoji-id="5359785904535774575">👇</tg-emoji>💎'
)


def init_leave_db() -> None:
    conn = sqlite3.connect(LEAVE_DB)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS left_users (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT,
                username TEXT,
                chat_id INTEGER,
                left_count INTEGER DEFAULT 1
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS leave_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        cur.execute(
            "INSERT OR IGNORE INTO leave_settings (key, value) VALUES (?, ?)",
            ("custom_msg", DEFAULT_LEAVE_MSG),
        )
        cur.execute(
            "INSERT OR IGNORE INTO leave_settings (key, value) VALUES (?, ?)",
            ("vip_link", DEFAULT_VIP_LINK),
        )
        conn.commit()
    finally:
        conn.close()


def get_leave_setting(key: str, fallback: str) -> str:
    conn = sqlite3.connect(LEAVE_DB)
    try:
        cur = conn.cursor()
        cur.execute("SELECT value FROM leave_settings WHERE key = ?", (key,))
        row = cur.fetchone()
        return row[0] if row and row[0].strip() else fallback
    finally:
        conn.close()


def set_leave_setting(key: str, value: str) -> None:
    conn = sqlite3.connect(LEAVE_DB)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO leave_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


def get_vip_link() -> str:
    return get_leave_setting("vip_link", DEFAULT_VIP_LINK)


def set_vip_link(link: str) -> None:
    set_leave_setting("vip_link", link.strip())


def get_custom_leave_msg() -> str:
    return get_leave_setting("custom_msg", DEFAULT_LEAVE_MSG)


def set_custom_leave_msg(text: str) -> None:
    set_leave_setting("custom_msg", text.strip())


def save_left_member(user, chat_id: int) -> None:
    conn = sqlite3.connect(LEAVE_DB)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO left_users (user_id, first_name, username, chat_id, left_count)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(user_id) DO UPDATE SET
                first_name = excluded.first_name,
                username = excluded.username,
                chat_id = excluded.chat_id,
                left_count = left_users.left_count + 1
            """,
            (user.id, user.first_name or "Member", user.username or "", chat_id),
        )
        conn.commit()
    finally:
        conn.close()


def fetch_left_users() -> list[tuple]:
    conn = sqlite3.connect(LEAVE_DB)
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id, first_name, username, left_count FROM left_users")
        return cur.fetchall()
    finally:
        conn.close()


# --- Flask Health Server (Render + UptimeRobot) ---
web_app = Flask(__name__)


@web_app.route("/")
def health():
    return "OK", 200


def start_flask() -> None:
    port = int(os.environ.get("PORT", "10000"))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False)


# --- Keyboards ---
def vip_channel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("💎 VIP CHANNEL", url=get_vip_link())]]
    )


def left_manager_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("👀 View Left Users", callback_data="lv_view")],
            [InlineKeyboardButton("✏️ Customize Message", callback_data="lv_edit")],
            [InlineKeyboardButton("🔗 Update VIP Link", callback_data="lv_setlink")],
            [InlineKeyboardButton("👁 Preview Message", callback_data="lv_preview")],
            [InlineKeyboardButton("🚀 Send Now to All Left Users", callback_data="lv_send_now")],
        ]
    )


# --- Group / Channel Leave Handler ---
async def track_group_leave(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cm = update.chat_member
    if not cm:
        return

    old_st = cm.old_chat_member.status
    new_st = cm.new_chat_member.status
    user = cm.new_chat_member.user

    if user.is_bot:
        return

    if old_st in ("member", "administrator", "restricted") and new_st in ("left", "kicked"):
        save_left_member(user, cm.chat.id)
        safe_name = html.escape(user.first_name or "Member")
        msg = get_custom_leave_msg().replace("{name}", safe_name)
        try:
            await context.bot.send_message(
                chat_id=user.id,
                text=msg,
                parse_mode="HTML",
                reply_markup=vip_channel_keyboard(),
                disable_web_page_preview=True,
            )
        except Exception as exc:
            print(f"Leave DM failed for {user.id}: {exc}")


# --- Broadcast Helper ---
async def send_custom_to_all_left(
    context: ContextTypes.DEFAULT_TYPE,
    owner_chat_id: int,
) -> None:
    users = fetch_left_users()
    if not users:
        await context.bot.send_message(
            chat_id=owner_chat_id,
            text="Abhi tak koi left user record nahi hua hai.",
        )
        return

    template = get_custom_leave_msg()
    markup = vip_channel_keyboard()
    sent, failed = 0, 0

    for uid, fname, _, _ in users:
        safe_name = html.escape(fname or "Member")
        personalized = template.replace("{name}", safe_name)
        try:
            await context.bot.send_message(
                chat_id=uid,
                text=personalized,
                parse_mode="HTML",
                reply_markup=markup,
                disable_web_page_preview=True,
            )
            sent += 1
        except Exception:
            failed += 1

    await context.bot.send_message(
        chat_id=owner_chat_id,
        text=f"✅ <b>Broadcast Complete</b>\nSent: <b>{sent}</b> | Failed/Blocked: <b>{failed}</b>",
        parse_mode="HTML",
    )


# --- Commands & Callbacks ---
async def left_panel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    total = len(fetch_left_users())
    current_link = html.escape(get_vip_link())
    await update.message.reply_text(
        f"📋 <b>VIP Left Users Panel</b>\n"
        f"Recorded Left Users: <b>{total}</b>\n"
        f"Current VIP Link: <code>{current_link}</code>\n\n"
        "• Link update command: <code>/setviplink https://t.me/...</code>\n"
        "• Emoji ID nikalne ke liye custom emoji msg reply karke: <code>/get_emoji_id</code>",
        parse_mode="HTML",
        reply_markup=left_manager_keyboard(),
        disable_web_page_preview=True,
    )


async def set_vip_link_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    parts = update.message.text.split(" ", 1)
    if len(parts) < 2 or not parts[1].strip().startswith("https://"):
        await update.message.reply_text(
            "Use: <code>/setviplink https://t.me/+nQIMjGjxR6gzNDJl</code>",
            parse_mode="HTML",
        )
        return

    new_link = parts[1].strip()
    set_vip_link(new_link)
    await update.message.reply_text(
        f"✅ <b>VIP Channel Link Update Ho Gaya!</b>\nLink: <code>{html.escape(new_link)}</code>",
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


async def get_emoji_id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    reply = update.message.reply_to_message
    if not reply or not reply.entities:
        await update.message.reply_text(
            "Kisi custom emoji wale message ko reply karke /get_emoji_id bhejo."
        )
        return

    found = []
    for ent in reply.entities:
        if ent.type == MessageEntity.CUSTOM_EMOJI and ent.custom_emoji_id:
            ch = reply.text[ent.offset : ent.offset + ent.length] if reply.text else "✨"
            found.append(
                f'<code>&lt;tg-emoji emoji-id="{html.escape(ent.custom_emoji_id)}"&gt;'
                f"{html.escape(ch)}&lt;/tg-emoji&gt;</code>"
            )

    if not found:
        await update.message.reply_text("Is message mein koi custom emoji entity nahi mili.")
        return

    await update.message.reply_text("\n".join(found), parse_mode="HTML")


async def left_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.message:
        return
    await query.answer()

    if query.from_user.id != OWNER_ID:
        return

    data = query.data

    if data == "lv_view":
        users = fetch_left_users()
        if not users:
            await query.message.reply_text("Koi left user record nahi mila.")
            return

        lines = ["<b>📋 Recorded Left Users:</b>"]
        for idx, (uid, fname, uname, cnt) in enumerate(users[:40], start=1):
            esc_name = html.escape(fname or "Member")
            u_tag = f"@{html.escape(uname)}" if uname else "No username"
            lines.append(f"{idx}. <b>{esc_name}</b> ({u_tag}) — <code>{uid}</code> [x{cnt}]")

        if len(users) > 40:
            lines.append(f"...aur {len(users) - 40} users.")

        await query.message.reply_text("\n".join(lines), parse_mode="HTML")

    elif data == "lv_edit":
        context.user_data["awaiting_custom_leave_msg"] = True
        context.user_data["awaiting_vip_link"] = False
        await query.message.reply_text(
            "✏️ <b>Naya Leave Message Type Karo:</b>\n"
            "• <code>{name}</code> se user ka naam aayega.\n"
            '• Telegram custom emoji ke liye <code>&lt;tg-emoji emoji-id="ID"&gt;🔥&lt;/tg-emoji&gt;</code> use karo.',
            parse_mode="HTML",
        )

    elif data == "lv_setlink":
        context.user_data["awaiting_vip_link"] = True
        context.user_data["awaiting_custom_leave_msg"] = False
        await query.message.reply_text(
            "🔗 <b>Naya VIP Channel Link Bhejo:</b>\n"
            "Example: <code>https://t.me/+nQIMjGjxR6gzNDJl</code>",
            parse_mode="HTML",
        )

    elif data == "lv_preview":
        safe_name = html.escape(query.from_user.first_name or "Bhai")
        preview_text = get_custom_leave_msg().replace("{name}", safe_name)
        await query.message.reply_text(
            preview_text,
            parse_mode="HTML",
            reply_markup=vip_channel_keyboard(),
            disable_web_page_preview=True,
        )

    elif data == "lv_send_now":
        await send_custom_to_all_left(context, query.message.chat.id)


async def capture_left_panel_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    text = update.message.text.strip()

    if context.user_data.get("awaiting_vip_link"):
        context.user_data["awaiting_vip_link"] = False
        if not text.startswith("https://"):
            await update.message.reply_text(
                "❌ Link <code>https://</code> se shuru hona chahiye. Dobara <b>🔗 Update VIP Link</b> dabao.",
                parse_mode="HTML",
            )
            return
        set_vip_link(text)
        await update.message.reply_text(
            f"✅ <b>VIP Link Save Ho Gaya!</b>\n<code>{html.escape(text)}</code>",
            parse_mode="HTML",
            reply_markup=left_manager_keyboard(),
            disable_web_page_preview=True,
        )
        return

    if context.user_data.get("awaiting_custom_leave_msg"):
        context.user_data["awaiting_custom_leave_msg"] = False
        set_custom_leave_msg(text)
        await update.message.reply_text(
            "✅ <b>Leave Message Save Ho Gaya!</b>",
            parse_mode="HTML",
            reply_markup=left_manager_keyboard(),
        )


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing in .env or Render environment variables.")

    init_leave_db()
    threading.Thread(target=start_flask, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(ChatMemberHandler(track_group_leave, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CommandHandler("leftpanel", left_panel_cmd))
    app.add_handler(CommandHandler("setviplink", set_vip_link_cmd))
    app.add_handler(CommandHandler("get_emoji_id", get_emoji_id_cmd))
    app.add_handler(CallbackQueryHandler(left_callbacks, pattern="^lv_"))
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            capture_left_panel_text,
        ),
        group=1,
    )

    print("Bot is running...")
    app.run_polling(
        allowed_updates=["message", "callback_query", "chat_member"]
    )


if __name__ == "__main__":
    main()
