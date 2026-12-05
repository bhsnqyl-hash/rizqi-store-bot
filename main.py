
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


# ==========================================
# الإعدادات
# ==========================================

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
CHECKOUT_QUANTITY, CHECKOUT_CUSTOMER, CHECKOUT_PHONE, CHECKOUT_ADDRESS = range(7, 11)


# ==========================================
# الأدوات العامة
# ==========================================

def now_utc():
    return datetime.now(timezone.utc)


def iso_utc(value):
    return value.astimezone(timezone.utc).isoformat()


def money(value):
    return f"{Decimal(str(value)):,.0f} د.ع"


def is_admin(user_id):
    return ADMIN_ID is not None and user_id == ADMIN_ID


def has_active_subscription(user_id):
    current_time = iso_utc(now_utc())

    with db_conn() as con:
        row = con.execute(
            """
            SELECT id
            FROM merchant_subscriptions
            WHERE owner_id=?
              AND status='active'
              AND expires_at > ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (user_id, current_time),
        ).fetchone()

    return row is not None


def merchant_shop(user_id):
    with db_conn() as con:
        return con.execute(
            """
            SELECT *
            FROM shops
            WHERE owner_id=? AND active=1
            ORDER BY id DESC
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()


def get_shop(shop_id):
    with db_conn() as con:
        return con.execute(
            "SELECT * FROM shops WHERE id=? AND active=1",
            (shop_id,),
        ).fetchone()


async def subscription_required(update):
    if has_active_subscription(update.effective_user.id):
        return True

    await update.effective_message.reply_text(
        "اشتراكك غير فعال أو انتهت مدته.\n"
        "متجرك يبقى ظاهراً للزبائن، لكن إدارة المتجر متوقفة.\n"
        "يرجى التواصل مع إدارة رزقي لتجديد الاشتراك."
    )
    return False


# ==========================================
# رقم حساب تيليجرام
# ==========================================

async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"رقم حسابك على تيليجرام:\n{update.effective_user.id}"
    )


# ==========================================
# نظام الاشتراكات والأكواد
# ==========================================

def generate_code():
    alphabet = string.ascii_uppercase + string.digits
    return "RIZQI-" + "".join(
        secrets.choice(alphabet) for _ in range(12)
    )


async def newcode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text(
            "هذا الأمر مخصص لإدارة رزقي فقط."
        )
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

    duration_map = {
        "30": 30,
        "60": 60,
        "permanent": 0,
    }

    if duration not in duration_map:
        await q.message.reply_text("مدة الاشتراك غير صحيحة.")
        return

    duration_days = duration_map[duration]
    code = generate_code()

    with db_conn() as con:
        con.execute(
            """
            INSERT INTO subscription_codes
            (code, duration_days)
            VALUES (?, ?)
            """,
            (code, duration_days),
        )

    duration_text = (
        "دائم"
        if duration_days == 0
        else f"{duration_days} يوماً"
    )

    await q.message.reply_text(
        "تم إصدار كود اشتراك جديد بنجاح ✅\n\n"
        f"الكود:\n`{code}`\n\n"
        f"المدة: {duration_text}\n\n"
        "الكود صالح للاستخدام مرة واحدة فقط.",
        parse_mode="Markdown",
    )


async def activate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not context.args:
        await update.message.reply_text(
            "طريقة التفعيل:\n"
            "/activate RIZQI-XXXXXXXXXXXX"
        )
        return

    code = context.args[0].strip().upper()
    current_time = iso_utc(now_utc())

    with db_conn() as con:
        # منع وجود اشتراك فعال آخر
        existing = con.execute(
            """
            SELECT id
            FROM merchant_subscriptions
            WHERE owner_id=?
              AND status='active'
              AND expires_at > ?
            LIMIT 1
            """,
            (user_id, current_time),
        ).fetchone()

        if existing:
            await update.message.reply_text(
                "لديك اشتراك فعال بالفعل.\n"
                "لا يمكن تفعيل كود آخر قبل انتهاء اشتراكك الحالي."
            )
            return

        code_row = con.execute(
            """
            SELECT code, used_by, duration_days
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
                "هذا الكود مستخدم مسبقاً."
            )
            return

        days = code_row["duration_days"]

        if days is None:
            await update.message.reply_text(
                "تعذر تحديد مدة الكود. تواصل مع الإدارة."
            )
            return

        if days == 0:
            expiry_text = PERMANENT_EXPIRY
        else:
            expiry_text = iso_utc(
                now_utc() + timedelta(days=days)
            )

        # تحديث مشروط حتى لا يستخدم الكود أكثر من حساب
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
            VALUES (?, ?, ?, 'active')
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
        message + "\n\nيمكنك الآن إنشاء متجرك باستخدام /register."
    )


async def codes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("غير مصرح لك.")
        return

    with db_conn() as con:
        rows = con.execute(
            """
            SELECT code, duration_days, used_by, created_at
            FROM subscription_codes
            ORDER BY created_at DESC
            LIMIT 50
            """
        ).fetchall()

    if not rows:
        await update.message.reply_text("لا توجد أكواد حتى الآن.")
        return

    lines = ["📋 آخر 50 كود اشتراك:\n"]

    for row in rows:
        duration = (
            "دائم"
            if row["duration_days"] == 0
            else f"{row['duration_days']} يوم"
        )

        status = (
            "غير مستخدم"
            if row["used_by"] is None
            else f"مستخدم بواسطة {row['used_by']}"
        )

        lines.append(
            f"الكود: {row['code']}\n"
            f"المدة: {duration}\n"
            f"الحالة: {status}\n"
        )

    await update.message.reply_text("\n".join(lines))


async def merchants(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("غير مصرح لك.")
        return

    with db_conn() as con:
        rows = con.execute(
            """
            SELECT
                ms.owner_id,
                ms.expires_at,
                ms.status,
                s.name AS shop_name,
                s.id AS shop_id
            FROM merchant_subscriptions ms
            LEFT JOIN shops s ON s.owner_id=ms.owner_id
            WHERE ms.id = (
                SELECT MAX(m2.id)
                FROM merchant_subscriptions m2
                WHERE m2.owner_id=ms.owner_id
            )
            ORDER BY ms.id DESC
            LIMIT 100
            """
        ).fetchall()

    if not rows:
        await update.message.reply_text("لا توجد اشتراكات حتى الآن.")
        return

    lines = ["👥 التجار والاشتراكات:\n"]

    for row in rows:
        active = (
            row["status"] == "active"
            and row["expires_at"] > iso_utc(now_utc())
        )

        status = "فعال" if active else "منتهي أو ملغى"
        shop_name = row["shop_name"] or "لم ينشئ متجراً"

        lines.append(
            f"التاجر: {row['owner_id']}\n"
            f"المتجر: {shop_name}\n"
            f"رقم المتجر: {row['shop_id'] or '-'}\n"
            f"الحالة: {status}\n"
            f"الانتهاء: {row['expires_at']}\n"
        )

    await update.message.reply_text("\n".join(lines))


async def revoke(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("غير مصرح لك.")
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
            f"تم إلغاء اشتراك الحساب {owner_id}.\n"
            "لم يتم حذف المتجر أو المنتجات أو الطلبات."
        )

        try:
            await context.bot.send_message(
                owner_id,
                "تم إلغاء اشتراك متجرك من إدارة رزقي.\n"
                "سيبقى المتجر ظاهراً للزبائن، لكن إدارة المتجر متوقفة."
            )
        except Exception:
            log.exception("Could not notify merchant")

    else:
        await update.message.reply_text(
            "لا يوجد اشتراك فعال لهذا الحساب."
        )


# ==========================================
# بداية البوت وعرض المتاجر
# ==========================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    payload = context.args[0] if context.args else ""

    if payload.startswith("shop_") and payload[5:].isdigit():
        await show_shop(update, int(payload[5:]))
        return

    await update.message.reply_text(
        "أهلاً بك في رزقي 🛍️\n\n"
        "منصة لإدارة المتاجر والطلبات عبر تيليجرام.\n\n"
        "إذا كنت زبوناً، افتح رابط المتجر الذي أرسله لك صاحبه.\n"
        "إذا كنت تاجراً، فعّل اشتراكك باستخدام /activate."
    )


async def show_shop(update: Update, shop_id: int):
    shop = get_shop(shop_id)
    message = update.effective_message

    if not shop:
        await message.reply_text("هذا المتجر غير متاح حالياً.")
        return

    with db_conn() as con:
        products = con.execute(
            """
            SELECT id, name, description, price,
                   photo_file_id, stock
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
        await message.reply_text("لا توجد منتجات معروضة حالياً.")
        return

    for p in products:
        stock_text = (
            f"المخزون: {p['stock']}"
            if p["stock"] > 0
            else "المتوفر حسب تأكيد المتجر"
        )

        caption = (
            f"{p['name']}\n"
            f"{p['description'] or ''}\n"
            f"السعر: {money(p['price'])}\n"
            f"{stock_text}"
        )

        keyboard = InlineKeyboardMarkup(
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
                reply_markup=keyboard,
            )
        else:
            await message.reply_text(
                caption,
                reply_markup=keyboard,
            )


# ==========================================
# إنشاء المتجر
# ==========================================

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

    await update.message.reply_text("أرسل اسم المتجر:")
    return SHOP_NAME


async def shop_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    name = update.message.text.strip()[:80]

    if len(name) < 2:
        await update.message.reply_text("الاسم قصير. أرسل اسماً آخر:")
        return SHOP_NAME

    context.user_data["new_shop_name"] = name

    await update.message.reply_text(
        "أرسل وصف المتجر أو اكتب - لتخطي الوصف:"
    )

    return SHOP_DESC


async def shop_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        context.user_data.pop("new_shop_name", None)
        return ConversationHandler.END

    description = (
        ""
        if update.message.text.strip() == "-"
        else update.message.text.strip()[:500]
    )

    name = context.user_data.pop("new_shop_name", None)

    if not name:
        await update.message.reply_text(
            "انتهت جلسة التسجيل. ابدأ من جديد باستخدام /register."
        )
        return ConversationHandler.END

    with db_conn() as con:
        existing = con.execute(
            "SELECT id FROM shops WHERE owner_id=?",
            (update.effective_user.id,),
        ).fetchone()

        if existing:
            await update.message.reply_text("لديك متجر مسجل بالفعل.")
            return ConversationHandler.END

        cur = con.execute(
            """
            INSERT INTO shops(owner_id, name, description)
            VALUES (?, ?, ?)
            """,
            (update.effective_user.id, name, description),
        )

        shop_id = cur.lastrowid

    await update.message.reply_text(
        "تم إنشاء متجرك بنجاح ✅\n\n"
        f"رقم المتجر: {shop_id}\n"
        f"رابط المتجر:\n"
        f"https://t.me/{context.bot.username}?start=shop_{shop_id}\n\n"
        "استخدم /panel لإدارة المتجر."
    )

    return ConversationHandler.END


# ==========================================
# لوحة تحكم التاجر
# ==========================================

async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return

    shop = merchant_shop(update.effective_user.id)

    if not shop:
        await update.message.reply_text(
            "ليس لديك متجر بعد.\nاستخدم /register لإنشائه."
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
            "المتجر يبقى ظاهراً للزبائن، لكن إدارته متوقفة."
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
                SELECT id, name, price, stock, active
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
                SELECT id, customer_name, phone,
                       total, status, created_at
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
                keyboard = InlineKeyboardMarkup(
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
                    f"الزبون: {r['customer_name']}\n"
                    f"الهاتف: {r['phone']}\n"
                    f"الإجمالي: {money(r['total'])}\n"
                    f"الحالة: {r['status']}\n"
                    f"{r['created_at']}",
                    reply_markup=keyboard,
                )

        return ConversationHandler.END

    if action == "link":
        await q.message.reply_text(
            f"https://t.me/{context.bot.username}?start=shop_{shop['id']}"
        )
        return ConversationHandler.END

    return ConversationHandler.END


# ==========================================
# إضافة المنتجات
# ==========================================

async def product_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    shop = merchant_shop(update.effective_user.id)

    if not shop or shop["id"] != context.user_data.get("shop_id"):
        await update.message.reply_text("تعذر تحديد متجرك. أعد فتح لوحة التحكم.")
        return ConversationHandler.END

    name = update.message.text.strip()[:100]

    if len(name) < 2:
        await update.message.reply_text("اسم المنتج قصير. أرسل اسماً آخر:")
        return PROD_NAME

    context.user_data["prod_name"] = name

    await update.message.reply_text(
        "أرسل سعر المنتج بالأرقام فقط، مثال: 15000"
    )

    return PROD_PRICE


async def product_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_required(update):
        return ConversationHandler.END

    try:
        price = Decimal(update.message.text.replace(",", "").strip())

        if not price.is_finite() or price <= 0 or price > Decimal("1000000000"):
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
        "أرسل صورة المنتج أو اكتب - بدون صورة:"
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
        "كمية المخزون؟ أرسل رقماً صحيحاً. اكتب 0 إذا غير محدد:"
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
            "أرسل كمية صحيحة مثل 10:"
        )
        return PROD_STOCK

    data = context.user_data
    shop = merchant_shop(update.effective_user.id)

    # التأكد من أن المتجر يخص المستخدم نفسه
    if not shop or shop["id"] != data.get("shop_id"):
        await update.message.reply_text(
            "تعذر تحديد ملكية المتجر. أعد فتح لوحة التحكم."
        )
        return ConversationHandler.END

    with db_conn() as con:
        con.execute(
            """
            INSERT INTO products
            (shop_id, name, description, price, photo_file_id, stock)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                shop["id"],
                data["prod_name"],
                data["prod_desc"],
                data["prod_price"],
                data["prod_photo"],
                stock,
            ),
        )

    for key in (
        "shop_id",
        "prod_name",
        "prod_desc",
        "prod_price",
        "prod_photo",
    ):
        data.pop(key, None)

    await update.message.reply_text(
        "تمت إضافة المنتج بنجاح ✅\n"
        "استخدم /panel للعودة إلى لوحة التحكم."
    )

    return ConversationHandler.END


# ==========================================
# شراء المنتجات وطلبات الزبائن
# ==========================================

async def buy_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    product_id = int(q.data.split(":")[1])

    with db_conn() as con:
        product = con.execute(
            """
            SELECT p.*, s.name AS shop_name
            FROM products p
            JOIN shops s ON s.id=p.shop_id
            WHERE p.id=? AND p.active=1 AND s.active=1
            """,
            (product_id,),
        ).fetchone()

    if not product:
        await q.message.reply_text("هذا المنتج لم يعد متاحاً.")
        return ConversationHandler.END

    context.user_data["buy"] = {
        "product_id": product["id"],
        "shop_id": product["shop_id"],
        "price": str(product["price"]),
        "name": product["name"],
    }

    await q.message.reply_text(
        f"المنتج: {product['name']}\n"
        f"السعر: {money(product['price'])}\n\n"
        "أرسل الكمية المطلوبة:"
    )

    return CHECKOUT_QUANTITY


async def checkout_quantity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        quantity = int(update.message.text.strip())

        if quantity < 1 or quantity > 100:
            raise ValueError

    except ValueError:
        await update.message.reply_text("أرسل كمية من 1 إلى 100:")
        return CHECKOUT_QUANTITY

    context.user_data["buy"]["qty"] = quantity

    await update.message.reply_text("أرسل اسمك الكامل:")
    return CHECKOUT_CUSTOMER


async def checkout_customer_name(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    name = update.message.text.strip()[:100]

    if len(name) < 2:
        await update.message.reply_text("أرسل الاسم بشكل صحيح:")
        return CHECKOUT_CUSTOMER

    context.user_data["buy"]["customer_name"] = name

    await update.message.reply_text("أرسل رقم هاتف للتواصل:")
    return CHECKOUT_PHONE


async def checkout_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = update.message.text.strip()[:40]

    if len(phone) < 5:
        await update.message.reply_text("رقم الهاتف غير واضح. أعد إرساله:")
        return CHECKOUT_PHONE

    context.user_data["buy"]["phone"] = phone

    await update.message.reply_text(
        "أرسل عنوان التوصيل أو اكتب: استلام من المتجر"
    )

    return CHECKOUT_ADDRESS


async def checkout_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = context.user_data.pop("buy", None)

    if not data:
        await update.message.reply_text(
            "انتهت جلسة الطلب. حاول مرة أخرى."
        )
        return ConversationHandler.END

    address = update.message.text.strip()[:300]
    total = Decimal(data["price"]) * data["qty"]

    with db_conn() as con:
        # التأكد من أن المنتج والمتجر ما زالا متاحين
        product = con.execute(
            """
            SELECT p.id, p.active, s.owner_id
            FROM products p
            JOIN shops s ON s.id=p.shop_id
            WHERE p.id=? AND p.shop_id=?
              AND p.active=1 AND s.active=1
            """,
            (data["product_id"], data["shop_id"]),
        ).fetchone()

        if not product:
            await update.message.reply_text(
                "عذراً، المنتج لم يعد متاحاً."
            )
            return ConversationHandler.END

        cur = con.execute(
            """
            INSERT INTO orders
            (
                shop_id, product_id, customer_id,
                customer_name, phone, address,
                quantity, unit_price, total, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')
            """,
            (
                data["shop_id"],
                data["product_id"],
                update.effective_user.id,
                data["customer_name"],
                data["phone"],
                address,
                data["qty"],
                data["price"],
                str(total),
            ),
        )

        order_id = cur.lastrowid
        owner_id = product["owner_id"]

    await update.message.reply_text(
        "تم إرسال طلبك بنجاح ✅\n\n"
        f"رقم الطلب: #{order_id}\n"
        f"الإجمالي: {money(total)}\n"
        "سيتواصل معك المتجر لتأكيد الطلب."
    )

    try:
        await context.bot.send_message(
            owner_id,
            f"🔔 طلب جديد #{order_id}\n"
            f"المنتج: {data['name']}\n"
            f"الكمية: {data['qty']}\n"
            f"الزبون: {data['customer_name']}\n"
            f"الهاتف: {data['phone']}\n"
            f"العنوان: {address}\n"
            f"الإجمالي: {money(total)}",
        )
    except Exception:
        log.exception("Could not notify shop owner")

    return ConversationHandler.END


# ==========================================
# تحديث حالة الطلب
# ==========================================

async def order_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    if not has_active_subscription(q.from_user.id):
        await q.message.reply_text(
            "اشتراكك غير فعال. لا يمكنك إدارة الطلبات حالياً."
        )
        return

    _, status, order_id_text = q.data.split(":")
    order_id = int(order_id_text)

    shop = merchant_shop(q.from_user.id)

    if not shop:
        await q.message.reply_text("لا يوجد متجر مرتبط بحسابك.")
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
            log.exception("Could not notify customer")
    else:
        await q.message.reply_text("لم يتم العثور على الطلب.")


# ==========================================
# الإلغاء والمساعدة
# ==========================================

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    for key in (
        "new_shop_name",
        "shop_id",
        "prod_name",
        "prod_desc",
        "prod_price",
        "prod_photo",
        "buy",
    ):
        context.user_data.pop(key, None)

    await update.message.reply_text("تم إلغاء العملية.")
    return ConversationHandler.END


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أوامر رزقي:\n\n"
        "/start — البداية وفتح متجر\n"
        "/activate CODE — تفعيل الاشتراك\n"
        "/register — إنشاء متجر\n"
        "/panel — لوحة التاجر\n"
        "/myid — معرفة رقم حسابك\n"
        "/help — المساعدة\n"
        "/cancel — إلغاء العملية\n\n"
        "أوامر الإدارة:\n"
        "/newcode — إصدار كود\n"
        "/codes — عرض الأكواد\n"
        "/merchants — عرض التجار\n"
        "/revoke ID — إلغاء اشتراك تاجر"
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.error(
        "Unhandled exception while processing update",
        exc_info=context.error,
    )


# ==========================================
# تشغيل البوت
# ==========================================

def main():
    if not TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN غير مضبوط في متغيرات البيئة."
        )

    if ADMIN_ID is None:
        log.warning(
            "ADMIN_ID غير مضبوط. أوامر الإدارة لن تعمل."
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
            CHECKOUT_QUANTITY: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    checkout_quantity,
                )
            ],
            CHECKOUT_CUSTOMER: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    checkout_customer_name,
                )
            ],
            CHECKOUT_PHONE: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    checkout_phone,
                )
            ],
            CHECKOUT_ADDRESS: [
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

    # اختيار مدة الكود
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

    # أزرار لوحة التحكم
    app.add_handler(
        CallbackQueryHandler(
            panel_action,
            pattern=r"^p:(products|orders|link)$",
        )
    )

    # أزرار الطلبات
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
