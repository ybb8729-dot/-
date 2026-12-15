"""نظام مسابقات YAMATO: أسئلة مجموعات، جوائز وترتيب دائم."""
from __future__ import annotations
import html, json, logging, random
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters
from clubs.database import clubs_db
from permissions import is_developer

log = logging.getLogger("YAMATO.Competitions")
QUESTIONS = [
    ("كم عدد أيام الأسبوع؟", ["5", "6", "7", "8"], 2),
    ("ما عاصمة العراق؟", ["البصرة", "بغداد", "أربيل", "الموصل"], 1),
    ("كم ضلعاً للمثلث؟", ["2", "3", "4", "5"], 1),
    ("ما ناتج 9 × 7؟", ["56", "63", "72", "79"], 1),
    ("ما الكوكب المعروف بالكوكب الأحمر؟", ["الزهرة", "المريخ", "زحل", "عطارد"], 1),
]

async def _db():
    pool = await clubs_db.ensure_connected()
    async with pool.acquire() as c:
        await c.execute("""
        CREATE TABLE IF NOT EXISTS yamato_competitions(
          id BIGSERIAL PRIMARY KEY, chat_id BIGINT NOT NULL, creator_id BIGINT NOT NULL,
          question TEXT NOT NULL, options JSONB NOT NULL, correct_index INT NOT NULL,
          prize BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
          winner_id BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          finished_at TIMESTAMPTZ
        );
        CREATE TABLE IF NOT EXISTS yamato_competition_scores(
          user_id BIGINT PRIMARY KEY, display_name TEXT NOT NULL,
          wins INT NOT NULL DEFAULT 0, points BIGINT NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS yamato_comp_chat_active_idx
          ON yamato_competitions(chat_id,status);
        CREATE TABLE IF NOT EXISTS yamato_xo_scores(
          user_id BIGINT NOT NULL, chat_id BIGINT NOT NULL, display_name TEXT NOT NULL,
          wins INT NOT NULL DEFAULT 0, points BIGINT NOT NULL DEFAULT 0,
          PRIMARY KEY(user_id,chat_id)
        );
        """)
    return pool

async def _is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if is_developer(update.effective_user):
        return True
    chat, user = update.effective_chat, update.effective_user
    if not chat or not user:
        return False
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("administrator", "creator")
    except TelegramError:
        return False

async def cmd_create(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not msg or not chat or not user:
        return
    if not await _is_admin(update, context):
        await msg.reply_text("⛔ إنشاء المسابقات للمشرفين فقط.")
        return
    raw = msg.text.partition(" ")[2].strip()
    try:
        prize_s, question, *rest = [x.strip() for x in raw.split("|")]
        prize = int(prize_s.replace(",", "").replace("_", ""))
        options = rest[:4]
        answer = int(rest[4]) - 1
        if prize <= 0 or len(options) != 4 or answer not in range(4) or not question:
            raise ValueError
    except Exception:
        await msg.reply_text(
            "طريقة الاستخدام:\n<code>مسابقة 10000 | عاصمة العراق؟ | بغداد | الموصل | البصرة | أربيل | 1</code>\n"
            "رقم الإجابة الصحيحة من 1 إلى 4.", parse_mode=ParseMode.HTML)
        return
    try:
        pool = await _db()
        async with pool.acquire() as conn:
            comp_id = await conn.fetchval(
                "INSERT INTO yamato_competitions(chat_id,creator_id,question,options,correct_index,prize) "
                "VALUES($1,$2,$3,$4::jsonb,$5,$6) RETURNING id",
                chat.id, user.id, question, json.dumps(options, ensure_ascii=False), answer, prize)
    except Exception:
        log.exception("create competition failed")
        await msg.reply_text("❌ تعذر إنشاء المسابقة بسبب مشكلة في قاعدة البيانات.")
        return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"{i+1}. {o}", callback_data=f"comp:{comp_id}:{i}")] for i,o in enumerate(options)])
    await msg.reply_text(
        f"🏆 <b>مسابقة YAMATO #{comp_id}</b>\n\n❓ {html.escape(question)}\n\n💰 الجائزة: <code>{prize:,}</code>\n\nأول إجابة صحيحة تفوز!",
        parse_mode=ParseMode.HTML, reply_markup=kb)

async def cb_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data or not q.from_user or not q.message:
        return
    try:
        _, sid, sidx = q.data.split(":")
        comp_id, idx = int(sid), int(sidx)
        pool = await _db()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT * FROM yamato_competitions WHERE id=$1 FOR UPDATE", comp_id)
                if not row or row["status"] != "active":
                    await q.answer("المسابقة انتهت.", show_alert=True); return
                if int(row["chat_id"]) != int(q.message.chat_id):
                    await q.answer("هذه المسابقة ليست في هذه المجموعة.", show_alert=True); return
                if idx != int(row["correct_index"]):
                    await q.answer("إجابة غير صحيحة، حاول مرة ثانية!", show_alert=True); return
                prize = int(row["prize"])
                # تسجيل الفوز وإيداع الجائزة في نفس المعاملة لمنع فوزين أو جائزة بلا رصيد.
                wallet = await conn.fetchrow(
                    """INSERT INTO user_wallets(user_id,balance) VALUES($1,1000000+$2)
                       ON CONFLICT(user_id) DO UPDATE SET balance=user_wallets.balance+$2
                       RETURNING balance""", q.from_user.id, prize)
                await conn.execute(
                    "INSERT INTO wallet_ledger(user_id,amount,balance_after,operation) VALUES($1,$2,$3,'competition_prize')",
                    q.from_user.id, prize, int(wallet["balance"]))
                await conn.execute("UPDATE yamato_competitions SET status='finished',winner_id=$2,finished_at=NOW() WHERE id=$1", comp_id, q.from_user.id)
                await conn.execute("""
                  INSERT INTO yamato_competition_scores(user_id,display_name,wins,points)
                  VALUES($1,$2,1,$3)
                  ON CONFLICT(user_id) DO UPDATE SET display_name=EXCLUDED.display_name,
                    wins=yamato_competition_scores.wins+1, points=yamato_competition_scores.points+EXCLUDED.points
                """, q.from_user.id, q.from_user.full_name, prize)
        await q.answer("إجابة صحيحة! فزت بالجائزة 🎉", show_alert=True)
        try:
            await q.message.edit_reply_markup(reply_markup=None)
        except TelegramError:
            pass
        await q.message.reply_text(f"🏆 مبروك {html.escape(q.from_user.full_name)}! فزت بمسابقة #{comp_id} وحصلت على <code>{prize:,}</code>.", parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("competition callback failed")
        await q.answer("حدث خطأ أثناء تسجيل الإجابة. لم يتم تأكيد الجائزة.", show_alert=True)

async def cmd_daily(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q, opts, answer = random.choice(QUESTIONS)
    context.chat_data["yamato_daily"] = {"q": q, "opts": opts, "answer": answer}
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"{i+1}. {o}", callback_data=f"daily:{i}")] for i,o in enumerate(opts)])
    await update.effective_message.reply_text(f"🌟 <b>تحدي ياماتو اليومي</b>\n{html.escape(q)}", parse_mode=ParseMode.HTML, reply_markup=kb)

async def cb_daily(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    data = context.chat_data.get("yamato_daily") or {}
    try: idx = int(q.data.split(":")[1])
    except Exception: idx = -1
    if idx == data.get("answer"):
        await q.answer("إجابة صحيحة! ⭐", show_alert=True)
    else:
        await q.answer("مو صحيح، حاول بالتحدي القادم.", show_alert=True)

async def cmd_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    try:
        pool = await _db()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT display_name,wins,points FROM yamato_competition_scores ORDER BY wins DESC,points DESC LIMIT 10")
        if not rows:
            await msg.reply_text("لا توجد نتائج مسابقات بعد."); return
        lines = ["🏆 <b>أفضل متسابقي YAMATO</b>"]
        for i,r in enumerate(rows,1):
            lines.append(f"{i}. {html.escape(r['display_name'])} — {r['wins']} فوز | {int(r['points']):,} نقطة")
        await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("leaderboard failed"); await msg.reply_text("تعذر تحميل الترتيب حالياً.")

async def record_xo_win(user_id: int, chat_id: int, display_name: str) -> None:
    pool = await _db()
    async with pool.acquire() as conn:
        await conn.execute("""
          INSERT INTO yamato_xo_scores(user_id,chat_id,display_name,wins,points)
          VALUES($1,$2,$3,1,10)
          ON CONFLICT(user_id,chat_id) DO UPDATE SET display_name=EXCLUDED.display_name,
            wins=yamato_xo_scores.wins+1, points=yamato_xo_scores.points+10
        """, user_id, chat_id, display_name)

async def cmd_xo_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    try:
        pool = await _db()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT display_name,SUM(wins) AS wins,SUM(points) AS points FROM yamato_xo_scores GROUP BY user_id,display_name ORDER BY wins DESC,points DESC LIMIT 10")
        if not rows:
            await msg.reply_text("لا توجد انتصارات XO مسجلة بعد."); return
        lines = ["🎮 <b>ترتيب أبطال XO</b>"]
        lines += [f"{i}. {html.escape(r['display_name'])} — {r['wins']} فوز" for i,r in enumerate(rows,1)]
        await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("XO leaderboard failed"); await msg.reply_text("تعذر تحميل ترتيب XO.")

async def cmd_group_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    try:
        pool = await _db()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT chat_id,SUM(wins) AS wins,SUM(points) AS points FROM yamato_xo_scores GROUP BY chat_id ORDER BY wins DESC,points DESC LIMIT 10")
        if not rows:
            await msg.reply_text("لا توجد نتائج مجموعات بعد."); return
        lines = ["🏅 <b>ترتيب المجموعات في XO</b>"]
        for i,r in enumerate(rows,1):
            try:
                chat = await context.bot.get_chat(int(r['chat_id']))
                title = chat.title or str(r['chat_id'])
            except Exception:
                title = str(r['chat_id'])
            lines.append(f"{i}. {html.escape(title)} — {r['wins']} فوز")
        await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("group leaderboard failed"); await msg.reply_text("تعذر تحميل ترتيب المجموعات.")


def register_handlers(application: Application) -> None:
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*مسابقة(?:\s+.*)?$"), cmd_create), group=1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*تحدي يومي\s*$"), cmd_daily), group=1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*ترتيب المسابقات\s*$"), cmd_leaderboard), group=1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*ترتيب XO\s*$"), cmd_xo_leaderboard), group=1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*ترتيب المجموعات\s*$"), cmd_group_leaderboard), group=1)
    application.add_handler(CallbackQueryHandler(cb_answer, pattern=r"^comp:\d+:\d+$"), group=1)
    application.add_handler(CallbackQueryHandler(cb_daily, pattern=r"^daily:\d+$"), group=1)
