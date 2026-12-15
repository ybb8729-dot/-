"""أمر /start و /help."""
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

HELP_TEXT = """أهلاً بك في YAMATO 👋

💰 البنك: انشاء حساب بنك • فلوسي • حسابي • تحويل • راتب • بخشيش • قرض • سداد ديوني
📈 الربح: استثمار • مضاربه • حظ • العجله • سعر الاسهم • شراء اسهم • بيع اسهم
🏠 الممتلكات: ممتلكاتي • شراء • بيع • اهداء
🌾 المزرعة: مزرعتي • تحويل محاصيل
🌍 الدول: اختيار الدولة • دولتي • غزو • التحالفات
⚽ النادي: انشاء نادي • نادي • شراء لاعبين • تدريب • ضربة جزاء
🎮 الألعاب: الالعاب • xo • تفكيك • كت • تحدي يومي • ترتيب المسابقات
🎵 التحميل: يوتيوب <اسم> • فيديو <رابط> • تيك <رابط>
ℹ️ معلومات: ايدي • معلوماتي • رتبتي"""


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(HELP_TEXT)


def register_handlers(application: Application) -> None:
    application.add_handler(CommandHandler(["start", "help"], cmd_help))
