"""نسخ احتياطي دوري ومراقبة أساسية لأقسام YAMATO."""
from __future__ import annotations
import asyncio, json, logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters
from clubs.database import clubs_db
from permissions import is_developer

log = logging.getLogger("YAMATO.Maintenance")
BACKUP_TABLES = ("user_wallets", "bank_accounts", "wallet_ledger", "user_clubs", "chat_ranks", "yamato_nations_state", "yamato_farm_state", "yamato_bank_state", "yamato_competitions", "yamato_competition_scores", "yamato_xo_scores", "yamato_tafkik_state", "yamato_group_locks", "yamato_group_toggles", "yamato_custom_replies", "yamato_deleted_default_replies")
RESTORE_COLUMNS = {
    "user_wallets": ("user_id", "balance"),
    "bank_accounts": ("user_id", "bank_code", "bank_name", "account_number", "bank_balance"),
    "wallet_ledger": ("user_id", "amount", "balance_after", "operation", "reference"),
    "user_clubs": ("user_id", "league_name", "club_name", "club_price", "lineup_json"),
    "chat_ranks": ("chat_id", "user_id", "rank_key", "updated_by"),
    "yamato_nations_state": ("state_id", "payload"),
    "yamato_farm_state": ("state_id", "payload"),
    "yamato_bank_state": ("state_id", "payload"),
    "yamato_tafkik_state": ("state_id", "payload"),
    "yamato_group_locks": ("chat_id", "lock_key", "is_locked", "updated_by"),
    "yamato_group_toggles": ("chat_id", "toggle_key", "is_enabled", "updated_by"),
    "yamato_custom_replies": ("chat_id", "reply_text", "added_by"),
    "yamato_deleted_default_replies": ("chat_id", "reply_text"),
    "yamato_competitions": ("id", "chat_id", "creator_id", "question", "options", "correct_index", "prize", "status", "winner_id"),
    "yamato_competition_scores": ("user_id", "display_name", "wins", "points"),
    "yamato_xo_scores": ("user_id", "chat_id", "display_name", "wins", "points"),
}

async def ensure_maintenance_tables() -> None:
    pool = await clubs_db.ensure_connected()
    async with pool.acquire() as conn:
        await conn.execute("""CREATE TABLE IF NOT EXISTS yamato_backups(
          id BIGSERIAL PRIMARY KEY, payload JSONB NOT NULL,
          created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), created_by BIGINT
        )""")
        await conn.execute("CREATE INDEX IF NOT EXISTS yamato_backups_created_idx ON yamato_backups(created_at DESC)")

async def create_backup(created_by: int | None = None) -> int:
    await ensure_maintenance_tables()
    pool = await clubs_db.ensure_connected()
    snapshot = {}
    async with pool.acquire() as conn:
        for table in BACKUP_TABLES:
            # الجدول غير المنشأ يُترك خارج النسخة؛ وأي خطأ قراءة يُفشل النسخة كلها.
            if await conn.fetchval("SELECT to_regclass($1)", table) is None:
                continue
            rows = await conn.fetch(f"SELECT * FROM {table}")
            snapshot[table] = [dict(row) for row in rows]
        backup_id = await conn.fetchval(
            "INSERT INTO yamato_backups(payload,created_by) VALUES($1::jsonb,$2) RETURNING id",
            json.dumps(snapshot, ensure_ascii=False, default=lambda x: x.isoformat() if hasattr(x,"isoformat") else str(x)),
            created_by,
        )
        await conn.execute("DELETE FROM yamato_backups WHERE id NOT IN (SELECT id FROM yamato_backups ORDER BY created_at DESC LIMIT 14)")
    return int(backup_id)

async def _automatic_backup_due() -> bool:
    """نسخة تلقائية واحدة كل 24 ساعة حتى مع إعادة التشغيل المتكررة."""
    await ensure_maintenance_tables()
    pool = await clubs_db.ensure_connected()
    async with pool.acquire() as conn:
        recent = await conn.fetchval("SELECT 1 FROM yamato_backups WHERE created_by IS NULL AND created_at > NOW() - INTERVAL '24 hours' LIMIT 1")
    return not recent

async def backup_loop(application: Application) -> None:
    while True:
        try:
            if await _automatic_backup_due():
                backup_id = await create_backup(None)
                log.info("automatic backup completed: %s", backup_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("automatic backup failed")
        await asyncio.sleep(60 * 60)

async def cmd_backup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if not is_developer(user):
        await msg.reply_text("⛔ هذا الأمر للمطورين فقط."); return
    try:
        bid = await create_backup(user.id)
        await msg.reply_text(f"✅ تم إنشاء نسخة احتياطية رقم <code>{bid}</code>.", parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("manual backup failed"); await msg.reply_text("❌ فشل إنشاء النسخة الاحتياطية.")

async def cmd_restore_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if not is_developer(user):
        await msg.reply_text("⛔ هذا الأمر للمطورين فقط."); return
    pool = await clubs_db.ensure_connected()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT id,created_at FROM yamato_backups ORDER BY created_at DESC LIMIT 1")
    if not row:
        await msg.reply_text("لا توجد نسخة احتياطية بعد."); return
    context.user_data["restore_backup_id"] = int(row["id"])
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("تأكيد استعادة آخر نسخة", callback_data=f"restore:{row['id']}"), InlineKeyboardButton("إلغاء", callback_data="restore:cancel")]])
    await msg.reply_text(f"⚠️ استعادة النسخة رقم <code>{row['id']}</code> ستستبدل بيانات الاقتصاد والرتب والمسابقات والدول المحفوظة حالياً. هل تؤكد؟", parse_mode=ParseMode.HTML, reply_markup=kb)

async def cb_restore(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data: return
    if not is_developer(q.from_user):
        await q.answer("للمطورين فقط", show_alert=True); return
    if q.data == "restore:cancel":
        await q.answer("تم الإلغاء"); await q.edit_message_text("تم إلغاء الاستعادة."); return
    try:
        bid = int(q.data.split(":")[1])
        pool = await clubs_db.ensure_connected()
        async with pool.acquire() as conn:
            async with conn.transaction():
                payload = await conn.fetchval("SELECT payload FROM yamato_backups WHERE id=$1", bid)
                if not payload: raise ValueError("النسخة غير موجودة")
                data = json.loads(payload) if isinstance(payload,str) else dict(payload)
                # استعادة جداول الاقتصاد والدول مع المحافظة على بنية الجداول الحالية.
                for table, cols in RESTORE_COLUMNS.items():
                    # جدول غير موجود في النسخة لا نمسحه.
                    if table not in data:
                        continue
                    rows = data[table]
                    await conn.execute(f"DELETE FROM {table}")
                    for row in rows:
                        vals = [row.get(c) for c in cols]
                        col_sql = ",".join(cols)
                        placeholders = ",".join(f"${i}" for i in range(1, len(cols)+1))
                        if table in ("yamato_nations_state", "yamato_farm_state", "yamato_bank_state", "yamato_tafkik_state", "yamato_competitions"):
                            json_col = "options" if table == "yamato_competitions" else "payload"
                            json_idx = cols.index(json_col)
                            if isinstance(vals[json_idx], (dict, list)):
                                vals[json_idx] = json.dumps(vals[json_idx], ensure_ascii=False)
                            placeholders = ",".join("$%d::jsonb" % (i+1) if i == json_idx else "$%d" % (i+1) for i in range(len(cols)))
                        await conn.execute(f"INSERT INTO {table}({col_sql}) VALUES({placeholders})", *vals)
                # ضبط تسلسل أرقام المسابقات بعد استعادة المعرّفات.
                if data.get("yamato_competitions"):
                    await conn.execute("SELECT setval(pg_get_serial_sequence('yamato_competitions','id'), COALESCE((SELECT MAX(id) FROM yamato_competitions),1))")
        # تحديث الذاكرة حتى لا يكتب الحفظ التلقائي القديم فوق المستعاد.
        await reload_state()
        await q.answer("تمت الاستعادة", show_alert=True)
        await q.edit_message_text(f"✅ تمت استعادة النسخة الاحتياطية رقم {bid}.")
    except Exception:
        log.exception("restore failed"); await q.answer("فشلت الاستعادة؛ لم يتم تأكيد العملية.", show_alert=True)

async def reload_state() -> None:
    from clubs.bank_system import load_bank_state
    from clubs.farm_system import load_farm_state
    from clubs.nations_system import load_nations_state
    from games.tafkik import load_stats
    failed = None
    for loader in (load_bank_state, load_farm_state, load_nations_state, load_stats):
        try:
            await loader()
        except Exception as exc:
            failed = exc
    if failed:
        raise failed

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if not is_developer(user):
        await msg.reply_text("⛔ للمطورين فقط."); return
    try:
        pool = await clubs_db.ensure_connected()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
            users = await conn.fetchval("SELECT COUNT(*) FROM user_wallets")
        await msg.reply_text(f"🟢 <b>YAMATO يعمل</b>\nPostgreSQL: متصل\nالمحافظ المسجلة: <code>{users}</code>", parse_mode=ParseMode.HTML)
    except Exception:
        log.exception("status check failed"); await msg.reply_text("🔴 قاعدة البيانات غير متاحة حالياً.")

def register_handlers(application: Application) -> None:
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*نسخة احتياطية\s*$"), cmd_backup), group=2)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*استعادة آخر نسخة\s*$"), cmd_restore_prompt), group=2)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*حالة ياماتو\s*$"), cmd_status), group=2)
    application.add_handler(CallbackQueryHandler(cb_restore, pattern=r"^restore:(?:\d+|cancel)$"), group=2)
