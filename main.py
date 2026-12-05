
import os
import logging
import secrets
import string
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

from db import init_db, db_conn


# =========================
# الإعدادات
# =========================

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=os.getenv("LOG_LEVEL", "INFO"),
)

log = logging.getLogger("rizqi")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

ADMIN_ID_TEXT = os.getenv("ADMIN_ID", "").strip()
ADMIN_ID = int(ADMIN_ID_TEXT) if ADMIN_ID_TEXT.isdigit() else None

PERMANENT_EXPIRY = "9999-12-31T23:59:59+00:00"

SHOP_NAME, SHOP_DESC = range(2)

PROD_NAME, PROD_PRICE, PROD_DESC, PROD_PHOTO, PROD_STOCK = range(2, 7)

CHECKOUT_NAME, CHECKOUT_PHONE, CHECKOUT_ADDRESS = range(7, 10)


# =========================
# أدوات عامة
# =========================

def now_utc():
    return datetime.now(timezone.utc)


def iso_utc(value):
    return value.astimezone(timezone.utc).isoformat()


def parse_expiry(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def money(value):
    return f"{Decimal(str(value)):,.0f} د.ع"


def is_admin(user_id):
    return ADMIN_ID is not None and user_id == ADMIN_ID


def admin_required(update):
    return is_admin(update.effective_user.id)


def has_active_subscription(user_id):
    with db_conn() as con:
        row = con.execute(
            """
            SELECT expires_at
            FROM merchant_subscriptions
            WHERE owner_id=? AND status='active'
            ORDER BY id DESC
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()

    if not row:
        return False

    expiry = parse_expiry(row["expires_at"])

    if not expiry:
        return False

    return expiry > now_utc()


def subscription_info(user_id):
    with db_conn() as con:
        return con.execute(
            """
            SELECT *
            FROM merchant_subscriptions
            WHERE owner_id=? AND status='active'
            ORDER BY id DESC
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()


def is_authorized_merchant(user_id):
    return has_active_subscription(user_id)


def get_shop(shop_id):
    with db_conn() as con:
        return con.execute(
            "SELECT * FROM shops WHERE id=? AND active=1",
            (shop_id,),
        ).fetchone()


def merchant_shop(user_id):
    with db_conn() as con:
        return con.execute(
            """
            SELECT *
            FROM shops
            WHERE owner_id=? AND active=1
            ORDER BY id
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()


def is_owner(shop, user_id):
    return bool(shop and shop["owner_id"] == user_id)


async def subscription_required(update):
    if has_active_subscription(update.effective_user.id):
        return True

    await update.effective_message.reply_text(
        "اشتراكك غير فعال أو انتهت مدته.\n"
        "يرجى التواصل مع إدارة رزقي لتجديد الاشتراك."
    )
    return False


# =========================
# أمر معرفة رقم الحساب
# =========================

async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"رقم حسابك على تيليجرام:\n{update.effective_user.id}"
    )


# =========================
# نظام أكواد الاشتراك
# =========================

def generate_code():
    alphabet = string.ascii_uppercase + string.digits
    return "RIZQI-" + "".join(
        secrets.choice(alphabet) for _ in range(12)
    )


async def newcode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_required(update):
        await update.message.reply_text("هذا الأمر مخصص لإدارة رزقي فقط.")
        return

    keyboard = [
        [
            InlineKeyboardButton(
                "30 يوماً",
                callback_data="admin:duration:30",
            ),
            InlineKeyboardButton(
                "60 يوماً",
                callback_data="admin:duration:60",
            ),
        ],
        [
            InlineKeyboardButton(
                "اشتراك دائم",
                callback_data="admin:duration:permanent",
            ),
        ],
    ]

    await update.message.reply_text(
        "اختر مدة الاشتراك الذي تريد إصدار كوده:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def create_subscription_code(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    q = update.callback_query
    await q.answer()

    if not is_admin(q.from_user.id):
        await q.message.reply_text("غير مصرح لك بهذا الإجراء.")
        return

    duration = q.data.split(":")[-1]

    if duration not in ("30", "60", "permanent"):
        await q.message.reply_text("مدة الاشتراك غير صحيحة.")
        return

    code = generate_code()

    with db_conn() as con:
        con.execute(
            """
            INSERT INTO subscription_codes(code)
            VALUES(?)
            """,
            (code,),
        )

    if duration == "permanent":
        duration_text = "دائم"
    else:
        duration_text = f"{duration} يوماً"

    await q.message.reply_text(
        "تم إصدار كود اشتراك جديد بنجاح ✅\n\n"
        f"الكود:\n`{code}`\n\n"
        f"المدة المختارة: {duration_text}\n\n"
        "أرسل هذا الكود للتاجر ليستخدمه في تفعيل اشتراكه.\n"
        "الكود صالح للاستخدام مرة واحدة فقط.",
        parse_mode="Markdown",
    )


async def activate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not context.args:
        await update.message.reply_text(
            "لتفعيل اشتراكك أرسل الأمر بهذا الشكل:\n"
            "/activate RIZQI-XXXXXXXXXXXX"
        )
        return

    code = context.args[0].strip().upper()

    if not has_active_subscription(user_id):
        pass
    else:
        await update.message.reply_text(
            "لديك اشتراك فعال بالفعل.\n"
            "لا يمكن استخدام كود آخر قبل انتهاء اشتراكك الحالي."
        )
        return

    with db_conn() as con:
        code_row = con.execute(
            """
            SELECT code, used_by
            FROM subscription_codes
            WHERE code=?
            """,
            (code,),
        ).fetchone()

        if not code_row:
            await update.message.reply_text(
                "الكود غير صحيح. تحقق منه وحاول مرة أخرى."
            )
            return

        if code_row["used_by"] is not None:
            await update.message.reply_text(
                "هذا الكود مستخدم مسبقاً ولا يمكن استخدامه مرة أخرى."
            )
            return

        # تحديد مدة الاشتراك من بيانات الكود التي يحفظها المدير
        # يتم تحديد المدة من خلال جدول إضافي عند إصدار الكود.
        duration_row = con.execute(
            """
            SELECT duration_days
            FROM subscription_codes
            WHERE code=?
            """,
            (code,),
        ).fetchone()

        if not duration_row or duration_row["duration_days"] is None:
            await update.message.reply_text(
                "تعذر تحديد مدة هذا الكود. يرجى التواصل مع الإدارة."
            )
            return

        days = duration_row["duration_days"]

        if days == 0:
            expiry_text = PERMANENT_EXPIRY
        else:
            expiry_text = iso_utc(now_utc() + timedelta(days=days))

        # التحديث المشروط يمنع استخدام الكود أكثر من مرة.
        cur = con.execute(
            """
            UPDATE subscription_codes
            SET used_by=?, used_at=CURRENT_TIMESTAMP
            WHERE code=? AND used_by IS NULL
            """,
            (user_id, code),
        )

        if cur.rowcount != 1:
            await update.message.reply_text(
                "تعذر استخدام الكود؛ ربما تم تفعيله من حساب آخر."
            )
            return

        con.execute(
            """
            INSERT INTO merchant_subscriptions
            (owner_id, code, expires_at, status)
            VALUES(?,?,?,'active')
            """,
            (user_id, code, expiry_text),
        )

    if days == 0:
        message = "تم تفعيل اشتراكك الدائم بنجاح ✅"
    else:
        message = (
            f"تم تفعيل اشتراكك لمدة {days} يوماً بنجاح ✅\n"
            f"تاريخ الانتهاء: {expiry_text}"
        )

    await update.message.reply_text(
        message
        + "\n\nيمكنك الآن إنشاء متجرك باستخدام الأمر /register."
    )


async def codes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_required(update):
        await update.message.reply_text("هذا الأمر مخصص لإدارة رزقي فقط.")
        return

    with db_conn() as con:
        rows = con.execute(
            """
            SELECT code, used_by, used_at
            FROM subscription_codes
            ORDER BY created_at DESC
            LIMIT 50
            """
        ).fetchall()

    if not rows:
        await update.message.reply_text("لا توجد أكواد حتى الآن.")
        return

    lines = ["📋 أكواد الاشتراك:\n"]

    for row in rows:
        if row["used_by"] is None:
            status = "غير مستخدم"
        else:
            status = f"مستخدم بواسطة: {row['used_by']}"

        lines.append(f"{row['code']} — {status}")

    await update.message.reply_text("\n".join(lines))


async def merchants(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_required(update):
        await update.message.reply_text("هذا الأمر مخصص لإدارة رزقي فقط.")
        return

    with db_conn() as con:
        rows = con.execute(
            """
            SELECT
                s.owner_id,
                s.name,
                s.id AS shop_id,
                ms.expires_at,
                ms.status
            FROM shops s
            LEFT JOIN merchant_subscriptions ms
                ON ms.id = (
                    SELECT MAX(id)
                    FROM merchant_subscriptions
                    WHERE owner_id=s.owner_id
                )
            ORDER BY s.id DESC
        """
        ).fetchall()

    if not rows:
        await update.message.reply_text("لا يوجد تجار مسجلون حتى الآن.")
        return

    lines = ["👥 التجار المسجلون:\n"]

    for row in rows:
        active = has_active_subscription(row["owner_id"])

        if active:
            expiry = row["expires_at"] or "غير معروف"
            status = f"فعال — ينتهي: {expiry}"
        else:
            status = "منتهي أو ملغى"

        lines.append(
            f"المتجر: {row['name']}\n"
            f"رقم المتجر: {row['shop_id']}\n"
            f"رقم التاجر: {row['owner_id']}\n"
            f"الاشتراك: {status}\n"
        )

    await update.message.reply_text("\n".join(lines))


async def revoke(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_required(update):
        await update.message.reply_text("هذا الأمر مخصص لإدارة رزقي فقط.")
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "طريقة الاستخدام:\n/revoke TELEGRAM_ID"
        )
        return

    owner_id = int(context.args[0])

    with db_conn() as con:
        cur = con.execute(
            """
            UPDATE merchant_subscriptions
            SET status='revoked'
            WHERE owner_id=? AND status='active'
            """,
            (owner_id,),
        )

    if cur.rowcount:
        await update.message.reply_text(
            f"تم إلغاء اشتراك الحساب {owner_id} بنجاح.\n"
            "المتجر وبياناته لم يتم حذفها."
        )

        try:
            await context.bot.send_message(
                owner_id,
                "تم إلغاء اشتراك متجرك من إدارة رزقي.\n"
                "سيبقى متجرك ظاهراً للزبائن، لكن لن تتمكن من إدارته "
                "حتى تجديد الاشتراك."
            )
        except Exception:
            log.exception("Could not notify revoked merchant")
    else:
        await update.message.reply_text(
            "لم يتم العثور على اشتراك فعال لهذا الحساب."
        )


# =========================
# المتاجر
# =========================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    payload = context.args[0] if context.args else ""

    if payload.startswith("shop_") and payload[5:].isdigit():
        return await show_shop(update, int(payload[5:]))

    text = (
        "أهلاً بك في رزقي 🛍️\n\n"
        "منصة لإدارة المتاجر والطلبات عبر تيليجرام.\n\n"
        "إنشاء المتاجر متاح عبر أكواد الاشتراك من إدارة رزقي.\n"
        "إذا كنت زبوناً، افتح رابط المتجر الذي أرسله لك صاحبه."
    )

    await update.message.reply_text(text)


async def register(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    existing = merchant_shop(update.effective_user.id)

    if existing:
        await update.message.reply_text(
            f"لديك متجر مسجل بالفعل: {existing['name']}\n"
            "استخدم /panel لإدارته."
        )
        return ConversationHandler.END

    await update.message.reply_text(
        "لننشئ متجرك في رزقي.\nأرسل اسم المتجر:"
    )

    return SHOP_NAME


async def shop_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    name = update.message.text.strip()[:80]

    if len(name) < 2:
        await update.message.reply_text(
            "الاسم قصير. أرسل اسم المتجر مرة أخرى:"
        )
        return SHOP_NAME

    context.user_data["new_shop_name"] = name

    await update.message.reply_text(
        "أرسل وصفاً مختصراً للمتجر (أو اكتب - لتخطي الوصف):"
    )

    return SHOP_DESC


async def shop_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        context.user_data.pop("new_shop_name", None)
        return ConversationHandler.END

    desc = (
        ""
        if update.message.text.strip() == "-"
        else update.message.text.strip()[:500]
    )

    shop_name = context.user_data.pop("new_shop_name", None)

    if not shop_name:
        await update.message.reply_text(
            "انتهت جلسة التسجيل. ابدأ من جديد."
        )
        return ConversationHandler.END

    with db_conn() as con:
        existing = con.execute(
            "SELECT id FROM shops WHERE owner_id=?",
            (update.effective_user.id,),
        ).fetchone()

        if existing:
            await update.message.reply_text(
                "لديك متجر مسجل بالفعل."
            )
            return ConversationHandler.END

        cur = con.execute(
            """
            INSERT INTO shops(owner_id,name,description)
            VALUES(?,?,?)
            """,
            (update.effective_user.id, shop_name, desc),
        )

        shop_id = cur.lastrowid

    await update.message.reply_text(
        f"تم إنشاء متجرك بنجاح ✅\n"
        f"رقم المتجر: {shop_id}\n"
        f"رابط المتجر:\n"
        f"https://t.me/{context.bot.username}?start=shop_{shop_id}\n\n"
        "استخدم /panel لإدارة المنتجات والطلبات."
    )

    return ConversationHandler.END


# =========================
# لوحة التاجر
# =========================

async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return

    shop = merchant_shop(update.effective_user.id)

    if not shop:
        await update.message.reply_text(
            "ليس لديك متجر مرتبط بهذا الحساب.\n"
            "استخدم /register لإنشاء متجرك."
        )
        return

    keyboard = [
        [
            InlineKeyboardButton(
                "➕ إضافة منتج",
                callback_data="p:add",
            )
        ],
        [
            InlineKeyboardButton(
                "📦 منتجاتي",
                callback_data="p:products",
            ),
            InlineKeyboardButton(
                "🧾 الطلبات",
                callback_data="p:orders",
            ),
        ],
        [
            InlineKeyboardButton(
                "🔗 رابط متجري",
                callback_data="p:link",
            )
        ],
    ]

    await update.message.reply_text(
        f"لوحة تحكم {shop['name']}\nاختر العملية:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def panel_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    if not has_active_subscription(q.from_user.id):
        await q.message.reply_text(
            "اشتراكك غير فعال.\n"
            "المتجر يبقى ظاهراً للزبائن، لكن إدارة المتجر متوقفة "
            "حتى تجديد الاشتراك."
        )
        return ConversationHandler.END

    shop = merchant_shop(q.from_user.id)

    if not shop:
        await q.message.reply_text("لا يوجد متجر مرتبط بحسابك.")
        return ConversationHandler.END

    action = q.data.split(":")[1]

    if action == "add":
        context.user_data["shop_id"] = shop["id"]

        await q.message.reply_text("أرسل اسم المنتج:")

        return PROD_NAME

    if action == "products":
        with db_conn() as con:
            rows = con.execute(
                """
                SELECT id,name,price,stock,active
                FROM products
                WHERE shop_id=?
                ORDER BY id DESC
                """,
                (shop["id"],),
            ).fetchall()

        if not rows:
            await q.message.reply_text("لا توجد منتجات بعد.")
        else:
            lines = [
                f"#{r['id']} — {r['name']} | "
                f"{money(r['price'])} | "
                f"المخزون: {r['stock']} | "
                f"{'متاح' if r['active'] else 'مخفي'}"
                for r in rows
            ]

            await q.message.reply_text("\n".join(lines))

        return ConversationHandler.END

    if action == "orders":
        with db_conn() as con:
            rows = con.execute(
                """
                SELECT id,customer_name,phone,total,status,created_at
                FROM orders
                WHERE shop_id=?
                ORDER BY id DESC
                LIMIT 20
                """,
                (shop["id"],),
            ).fetchall()

        if not rows:
            await q.message.reply_text("لا توجد طلبات حتى الآن.")
        else:
            for r in rows:
                kb = InlineKeyboardMarkup(
                    [[
                        InlineKeyboardButton(
                            "قبول",
                            callback_data=f"o:accepted:{r['id']}",
                        ),
                        InlineKeyboardButton(
                            "إكمال",
                            callback_data=f"o:completed:{r['id']}",
                        ),
                        InlineKeyboardButton(
                            "رفض",
                            callback_data=f"o:rejected:{r['id']}",
                        ),
                    ]]
                )

                await q.message.reply_text(
                    f"طلب #{r['id']}\n"
                    f"{r['customer_name']} — {r['phone']}\n"
                    f"الإجمالي: {money(r['total'])}\n"
                    f"الحالة: {r['status']}\n"
                    f"{r['created_at']}",
                    reply_markup=kb,
                )

        return ConversationHandler.END

    if action == "link":
        await q.message.reply_text(
            f"https://t.me/{context.bot.username}?start=shop_{shop['id']}"
        )
        return ConversationHandler.END

    return ConversationHandler.END


# =========================
# إضافة المنتجات
# =========================

async def product_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    context.user_data["prod_name"] = update.message.text.strip()[:100]

    await update.message.reply_text(
        "أرسل سعر المنتج بالأرقام فقط (مثال: 15000):"
    )

    return PROD_PRICE


async def product_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    try:
        price = Decimal(update.message.text.replace(",", "").strip())

        if price <= 0 or price > Decimal("1000000000"):
            raise InvalidOperation

    except (InvalidOperation, ValueError):
        await update.message.reply_text(
            "السعر غير صحيح. أرسل رقماً موجباً مثل 15000:"
        )
        return PROD_PRICE

    context.user_data["prod_price"] = str(price)

    await update.message.reply_text(
        "أرسل وصف المنتج أو اكتب - لتخطيه:"
    )

    return PROD_DESC


async def product_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    context.user_data["prod_desc"] = (
        ""
        if update.message.text.strip() == "-"
        else update.message.text.strip()[:500]
    )

    await update.message.reply_text(
        "أرسل صورة المنتج الآن، أو اكتب - بدون صورة:"
    )

    return PROD_PHOTO


async def product_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    photo_id = (
        update.message.photo[-1].file_id
        if update.message.photo
        else None
    )

    if not photo_id and update.message.text.strip() != "-":
        await update.message.reply_text(
            "أرسل صورة أو اكتب - لتخطي الصورة:"
        )
        return PROD_PHOTO

    context.user_data["prod_photo"] = photo_id

    await update.message.reply_text(
        "كمية المخزون؟ أرسل رقماً صحيحاً (0 إذا غير محدد):"
    )

    return PROD_STOCK


async def product_stock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    try:
        stock = int(update.message.text.strip())

        if stock < 0:
            raise ValueError

    except ValueError:
        await update.message.reply_text(
            "أرسل كمية صحيحة، مثل 10:"
        )
        return PROD_STOCK

    d = context.user_data

    if not merchant_shop(update.effective_user.id):
        await update.message.reply_text("لا يوجد متجر مرتبط بحسابك.")
        return ConversationHandler.END

    with db_conn() as con:
        con.execute(
            """
            INSERT INTO products
            (shop_id,name,description,price,photo_file_id,stock)
            VALUES(?,?,?,?,?,?)
            """,
            (
                d["shop_id"],
                d["prod_name"],
                d["prod_desc"],
                d["prod_price"],
                d["prod_photo"],
                stock,
            ),
        )

    for key in [
        "shop_id",
        "prod_name",
        "prod_desc",
        "prod_price",
        "prod_photo",
    ]:
        d.pop(key, None)

    await update.message.reply_text(
        "تمت إضافة المنتج بنجاح ✅\n"
        "استخدم /panel للعودة إلى لوحة التحكم."
    )

    return ConversationHandler.END


# =========================
# عرض المتجر للزبائن
# =========================

async def show_shop(update: Update, shop_id: int):
    shop = get_shop(shop_id)
    message = update.effective_message

    if not shop:
        await message.reply_text(
            "عذراً، هذا المتجر غير متاح حالياً."
        )
        return

    with db_conn() as con:
        products = con.execute(
            """
            SELECT id,name,description,price,photo_file_id,stock
            FROM products
            WHERE shop_id=? AND active=1
            ORDER BY id DESC
            """,
            (shop_id,),
        ).fetchall()

    await message.reply_text(
        f"🛍️ {shop['name']}\n"
        f"{shop['description'] or 'مرحباً بكم في متجرنا'}"
    )

    if not products:
        await message.reply_text(
            "لا توجد منتجات معروضة حالياً."
        )
        return

    for p in products:
        stock_text = (
            f"المتوفر: {p['stock']}"
            if p["stock"] > 0
            else "متوفر حسب تأكيد المتجر"
        )

        caption = (
            f"{p['name']}\n"
            f"{p['description']}\n"
            f"السعر: {money(p['price'])}\n"
            f"{stock_text}"
        )

        kb = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton(
                    "🛒 اطلب هذا المنتج",
                    callback_data=f"buy:{p['id']}",
                )
            ]]
        )

        if p["photo_file_id"]:
            await message.reply_photo(
                p["photo_file_id"],
                caption=caption[:1024],
                reply_markup=kb,
            )
        else:
            await message.reply_text(
                caption,
                reply_markup=kb,
            )


# =========================
# طلبات الزبائن
# =========================

async def buy_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    product_id = int(q.data.split(":")[1])

    with db_conn() as con:
        p = con.execute(
            """
            SELECT p.*,s.name AS shop_name
            FROM products p
            JOIN shops s ON s.id=p.shop_id
            WHERE p.id=? AND p.active=1 AND s.active=1
            """,
            (product_id,),
        ).fetchone()

    if not p:
        await q.message.reply_text(
            "هذا المنتج لم يعد متاحاً."
        )
        return ConversationHandler.END

    context.user_data["buy"] = {
        "product_id": p["id"],
        "shop_id": p["shop_id"],
        "price": str(p["price"]),
        "name": p["name"],
    }

    await q.message.reply_text(
        f"طلب: {p['name']}\n"
        f"السعر: {money(p['price'])}\n"
        "أرسل الكمية:"
    )

    return CHECKOUT_NAME


async def checkout_quantity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        qty = int(update.message.text.strip())

        if qty < 1 or qty > 100:
            raise ValueError

    except ValueError:
        await update.message.reply_text(
            "أرسل كمية من 1 إلى 100:"
        )
        return CHECKOUT_NAME

    context.user_data["buy"]["qty"] = qty

    await update.message.reply_text(
        "أرسل اسمك الكامل:"
    )

    return CHECKOUT_PHONE


async def checkout_customer_name(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    context.user_data["buy"]["customer_name"] = (
        update.message.text.strip()[:100]
    )

    await update.message.reply_text(
        "أرسل رقم هاتف للتواصل:"
    )

    return CHECKOUT_ADDRESS


async def checkout_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["buy"]["phone"] = (
        update.message.text.strip()[:40]
    )

    await update.message.reply_text(
        "أرسل عنوان التوصيل أو اكتب (استلام من المتجر):"
    )

    return CHECKOUT_ADDRESS + 1


async def checkout_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    d = context.user_data.pop("buy", None)

    if not d:
        await update.message.reply_text(
            "انتهت جلسة الطلب. حاول مرة أخرى."
        )
        return ConversationHandler.END

    address = update.message.text.strip()[:300]
    total = Decimal(d["price"]) * d["qty"]

    with db_conn() as con:
        cur = con.execute(
            """
            INSERT INTO orders
            (
                shop_id,
                product_id,
                customer_id,
                customer_name,
                phone,
                address,
                quantity,
                unit_price,
                total,
                status
            )
            VALUES(?,?,?,?,?,?,?,?,?,'new')
            """,
            (
                d["shop_id"],
                d["product_id"],
                update.effective_user.id,
                d["customer_name"],
                d["phone"],
                address,
                d["qty"],
                d["price"],
                str(total),
            ),
        )

        order_id = cur.lastrowid

        owner = con.execute(
            "SELECT owner_id FROM shops WHERE id=?",
            (d["shop_id"],),
        ).fetchone()

    await update.message.reply_text(
        f"تم إرسال طلبك بنجاح ✅\n"
        f"رقم الطلب: #{order_id}\n"
        f"الإجمالي: {money(total)}\n"
        "سيتواصل معك المتجر لتأكيد الطلب."
    )

    if owner:
        try:
            await context.bot.send_message(
                owner["owner_id"],
                f"🔔 طلب جديد #{order_id}\n"
                f"المنتج: {d['name']}\n"
                f"الكمية: {d['qty']}\n"
                f"الزبون: {d['customer_name']}\n"
                f"الهاتف: {d['phone']}\n"
                f"العنوان: {address}\n"
                f"الإجمالي: {money(total)}",
            )
        except Exception:
            log.exception("Could not notify shop owner")

    return ConversationHandler.END


# =========================
# تحديث حالة الطلب
# =========================

async def order_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    if not has_active_subscription(q.from_user.id):
        await q.message.reply_text(
            "اشتراكك غير فعال. لا يمكنك إدارة الطلبات حالياً."
        )
        return

    _, status, order_id_s = q.data.split(":")
    order_id = int(order_id_s)

    shop = merchant_shop(q.from_user.id)

    if not shop:
        await q.message.reply_text("غير مصرح.")
        return

    with db_conn() as con:
        cur = con.execute(
            """
            UPDATE orders
            SET status=?
            WHERE id=? AND shop_id=?
            """,
            (status, order_id, shop["id"]),
        )

        order = con.execute(
            """
            SELECT customer_id
            FROM orders
            WHERE id=? AND shop_id=?
            """,
            (order_id, shop["id"]),
        ).fetchone()

    if cur.rowcount and order:
        await q.message.reply_text(
            f"تم تحديث حالة الطلب #{order_id} إلى: {status}"
        )

        try:
            await context.bot.send_message(
                order["customer_id"],
                f"تحديث طلبك #{order_id}: {status}",
            )
        except Exception:
            pass

    else:
        await q.message.reply_text(
            "لم يتم العثور على الطلب."
        )


# =========================
# الإلغاء والمساعدة
# =========================

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()

    await update.message.reply_text(
        "تم إلغاء العملية."
    )

    return ConversationHandler.END


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أوامر رزقي:\n\n"
        "/start — البداية أو فتح متجر\n"
        "/activate CODE — تفعيل كود الاشتراك\n"
        "/register — إنشاء متجر\n"
        "/panel — لوحة التاجر\n"
        "/myid — معرفة رقم حسابك\n"
        "/help — المساعدة\n"
        "/cancel — إلغاء العملية\n\n"
        "أوامر إدارة رزقي:\n"
        "/newcode — إصدار كود اشتراك\n"
        "/codes — عرض الأكواد\n"
        "/merchants — عرض التجار\n"
        "/revoke ID — إلغاء اشتراك تاجر"
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception(
        "Unhandled exception",
        exc_info=context.error,
    )


# =========================
# تشغيل البوت
# =========================

def main():
    if not TOKEN:
        raise RuntimeError(
            "ضع TELEGRAM_BOT_TOKEN في متغيرات البيئة."
        )

    if ADMIN_ID is None:
        log.warning(
            "ADMIN_ID غير مضبوط. أوامر إدارة رزقي لن تعمل."
        )

    init_db()

    app = Application.builder().token(TOKEN).build()

    register_conv = ConversationHandler(
        entry_points=[
            CommandHandler("register", register),
        ],
        states={
            SHOP_NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    shop_name,
                )
            ],
            SHOP_DESC: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    shop_desc,
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
        ],
        allow_reentry=True,
    )

    product_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(
                panel_action,
                pattern=r"^p:add$",
            )
        ],
        states={
            PROD_NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    product_name,
                )
            ],
            PROD_PRICE: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    product_price,
                )
            ],
            PROD_DESC: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    product_desc,
                )
            ],
            PROD_PHOTO: [
                MessageHandler(
                    (filters.PHOTO | filters.TEXT) & ~filters.COMMAND,
                    product_photo,
                )
            ],
            PROD_STOCK: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    product_stock,
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
        ],
        allow_reentry=True,
    )

    checkout_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(
                buy_product,
                pattern=r"^buy:\d+$",
            )
        ],
        states={
            CHECKOUT_NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    checkout_quantity,
                )
            ],
            CHECKOUT_PHONE: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    checkout_customer_name,
                )
            ],
            CHECKOUT_ADDRESS: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    checkout_phone,
                )
            ],
            CHECKOUT_ADDRESS + 1: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    checkout_address,
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
        ],
        allow_reentry=True,
    )

    # أوامر المستخدمين
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("myid", myid))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("activate", activate))
    app.add_handler(CommandHandler("panel", panel))

    # أوامر الإدارة
    app.add_handler(CommandHandler("newcode", newcode))
    app.add_handler(CommandHandler("codes", codes))
    app.add_handler(CommandHandler("merchants", merchants))
    app.add_handler(CommandHandler("revoke", revoke))

    # أزرار إنشاء الأكواد
    app.add_handler(
        CallbackQueryHandler(
            create_subscription_code,
            pattern=r"^admin:duration:(30|60|permanent)$",
        )
    )

    # المحادثات
    app.add_handler(register_conv)
    app.add_handler(product_conv)
    app.add_handler(checkout_conv)

    # أزرار لوحة التحكم والطلبات
    app.add_handler(
        CallbackQueryHandler(
            panel_action,
            pattern=r"^p:(products|orders|link)$",
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            order_status,
            pattern=r"^o:(accepted|completed|rejected):\d+$",
        )
    )

    app.add_error_handler(error_handler)

    log.info("RIZQI bot is starting")

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
