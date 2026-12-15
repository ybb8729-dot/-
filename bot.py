import logging
import os
from typing import Set

from telegram import Update
from telegram.ext import Application, ApplicationBuilder

from clubs import clubs_db, register_handlers as register_clubs_handlers
from clubs.bank_system import load_bank_state
from clubs.farm_system import register_farm_handlers, load_farm_state
from clubs.nations_system import register_nations_handlers, load_nations_state
from maintenance import register_handlers as register_maintenance_handlers, backup_loop
from permissions import developer_ids
from games import register_handlers as register_games_handlers
from competitions import register_handlers as register_competition_handlers
from games.extra import register_extra_games
from games.tafkik import register_handlers as register_tafkik_handlers, load_stats
from help_cmd import register_handlers as register_help_handlers
from info import register_handlers as register_info_handlers
from info.identity_cmds import register_identity_handlers
from mentions import mentions_db, register_handlers as register_mentions_handlers
from protection import protection_db, register_handlers as register_protection_handlers
from ranks import ranks_db, register_handlers as register_ranks_handlers
from tiktok import register_handlers as register_tiktok_handlers
from youtube import register_handlers as register_youtube_handlers

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("YAMATO")

DEVELOPER_USERNAME = "@" + os.getenv("PRIMARY_DEV_USERNAME", "rvvvrvvv").lstrip("@")
CHANNEL_URL = "https://t.me/jjjj_jv"


def _load_dev_ids() -> Set[int]:
    return developer_ids()


async def post_init(application: Application) -> None:
    """تهيئة الاتصالات بقاعدة البيانات PostgreSQL عند تشغيل البوت."""
    dev_ids = _load_dev_ids()
    if dev_ids:
        application.bot_data["dev_ids"] = dev_ids

    # الاقتصاد يعتمد على PostgreSQL؛ لا نبدأ بنظام رصيد وهمي أو مؤقت.
    await clubs_db.connect()
    await load_nations_state()
    await load_farm_state()
    await load_bank_state()
    await load_stats()
    application.bot_data["yamato_backup_task"] = application.create_task(backup_loop(application))
    # الأقسام الاختيارية تعيد المحاولة داخل connect عند توفر قاعدة البيانات.
    for name, database in (("ranks", ranks_db), ("protection", protection_db), ("mentions", mentions_db)):
        try:
            await database.connect()
        except Exception:
            logger.exception("تعذر تهيئة قاعدة بيانات %s؛ سيعاد الاتصال عند الحاجة", name)
    logger.info("تم تشغيل بوت YAMATO وتهيئة قواعد البيانات.")


async def _on_error(update: object, context: object) -> None:
    error = getattr(context, "error", None)
    logger.error("Unhandled YAMATO update error: %s", error, exc_info=error)


async def post_shutdown(application: Application) -> None:
    """إغلاق الاتصالات والمهام الخلفية عند إيقاف البوت."""
    backup_task = application.bot_data.get("yamato_backup_task")
    if backup_task:
        backup_task.cancel()
    await ranks_db.close()
    await protection_db.close()
    await mentions_db.close()
    await clubs_db.close()
    logger.info("تم إغلاق الاتصالات بقاعدة البيانات.")


def main() -> None:
    token = os.getenv("BOT_TOKEN", "9007630231:AAH1cy5znVrPUy6u8s1Cg0HxE8H87m9CZBA").strip()
    if not token:
        raise RuntimeError("متغير البيئة BOT_TOKEN غير مضبوط على Railway.")

    application = (
        ApplicationBuilder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    # تسجيل المزرعة والألعاب والأندية أولاً ثم الحماية والرتب وباقي الأقسام لتجنب أي حجب
    register_farm_handlers(application)
    register_games_handlers(application)
    register_competition_handlers(application)
    register_tafkik_handlers(application)
    register_extra_games(application)
    register_clubs_handlers(application)
    register_nations_handlers(application)
    register_maintenance_handlers(application)
    register_protection_handlers(application)
    register_ranks_handlers(application)
    register_info_handlers(application)
    register_identity_handlers(application)
    register_mentions_handlers(application)
    register_tiktok_handlers(application)
    register_youtube_handlers(application)
    register_help_handlers(application)

    application.add_error_handler(_on_error)
    logger.info("جاري بدء تشغيل YAMATO...")
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False,
        poll_interval=1.0,
        timeout=30,
        bootstrap_retries=5,
        read_timeout=40,
        write_timeout=30,
        connect_timeout=15,
        pool_timeout=30,
    )


if __name__ == "__main__":
    main()
