import asyncio
import html
import hmac
import logging
import os
import time
from urllib.parse import urlparse

import asyncpg
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Message, Update
from aiohttp import web
from aiogram.utils.keyboard import InlineKeyboardBuilder

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("crayz-store")

BOT_TOKEN = os.environ["BOT_TOKEN"]
DATABASE_URL = os.environ["DATABASE_URL"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
CHANNEL_ID = os.getenv("CHANNEL_ID", "@CrXzySTOREnumberone")
WEBHOOK_BASE_URL = (os.getenv("RENDER_EXTERNAL_URL") or os.environ["WEBHOOK_BASE_URL"]).rstrip("/")
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]
CHANNEL_URL = "https://t.me/CrXzySTOREnumberone"
MAX_DESCRIPTION = 1800

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
pool: asyncpg.Pool | None = None
admin_sessions: dict[int, float] = {}
login_deadlines: dict[int, float] = {}
login_failures: dict[int, list[float]] = {}


class Submit(StatesGroup):
    game = State()
    title = State()
    description = State()
    link = State()
    key = State()


class AdminFlow(StatesGroup):
    password = State()
    broadcast = State()


def is_admin(uid: int) -> bool:
    return admin_sessions.get(uid, 0) > time.time()


def home_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ İçerik gönder", callback_data="user:submit")
    kb.button(text="📚 Kanalı aç", url=CHANNEL_URL)
    kb.button(text="ℹ️ Kurallar", callback_data="user:rules")
    kb.adjust(1)
    return kb.as_markup()


def admin_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🕒 Bekleyen gönderiler", callback_data="adm:pending")
    kb.button(text="📊 İstatistikler", callback_data="adm:stats")
    kb.button(text="📢 Duyuru gönder", callback_data="adm:broadcast")
    kb.button(text="🔒 Oturumu kapat", callback_data="adm:logout")
    kb.adjust(1)
    return kb.as_markup()


def review_keyboard(sid: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Onayla ve kanala yayınla", callback_data=f"review:approve:{sid}")
    kb.button(text="❌ Reddet", callback_data=f"review:reject:{sid}")
    kb.adjust(1)
    return kb.as_markup()


def safe_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        return parsed.scheme in {"https", "http"} and bool(parsed.hostname) and not parsed.username and not parsed.password
    except ValueError:
        return False


def format_post(row: asyncpg.Record) -> str:
    game = html.escape(row["game"])
    title = html.escape(row["title"])
    desc = html.escape(row["description"])
    link = html.escape(row["link"] or "")
    key = html.escape(row["access_key"] or "")
    text = (
        "<b>⚡ CRAYZ STORE | YENİ PAYLAŞIM</b>\n\n"
        f"🎮 <b>Oyun:</b> {game}\n"
        f"📦 <b>İçerik:</b> {title}\n\n"
        f"📝 <b>Açıklama:</b>\n{desc}\n\n"
    )
    if link:
        text += f"🔗 <b>Bağlantı:</b> {link}\n"
    if key:
        text += f"🔑 <b>Gerekli erişim anahtarı:</b> <code>{key}</code>\n"
    text += (
        "\n⚠️ <i>Yönetici incelemesinden geçmiştir. Harici dosyaları kullanmadan önce "
        "güvenilir bir güvenlik taramasından geçirin.</i>\n\n"
        f'📣 <a href="{CHANNEL_URL}">Crayz Store kanalına katıl</a>'
    )
    return text


async def init_db():
    global pool
    pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5, command_timeout=30)
    async with pool.acquire() as con:
        await con.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            is_banned BOOLEAN NOT NULL DEFAULT FALSE
        );
        CREATE TABLE IF NOT EXISTS submissions (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(user_id),
            game TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            link TEXT,
            access_key TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            channel_message_id BIGINT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            reviewed_at TIMESTAMPTZ
        );
        CREATE TABLE IF NOT EXISTS admin_audit (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL,
            action TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """)


async def save_user(user):
    async with pool.acquire() as con:
        await con.execute("""
        INSERT INTO users(user_id, username, first_name)
        VALUES($1,$2,$3)
        ON CONFLICT(user_id) DO UPDATE
        SET username=EXCLUDED.username, first_name=EXCLUDED.first_name
        """, user.id, user.username, user.first_name)


async def user_is_banned(uid: int) -> bool:
    async with pool.acquire() as con:
        return bool(await con.fetchval("SELECT is_banned FROM users WHERE user_id=$1", uid))


@dp.message(CommandStart())
async def start(message: Message):
    if not message.from_user:
        return
    await save_user(message.from_user)
    if await user_is_banned(message.from_user.id):
        return await message.answer("Bu botu kullanma erişimin kısıtlanmış.")
    await message.answer(
        "<b>⚡ CRAYZ STORE</b>\n\n"
        "Topluluğa oyun içerikleri ve araçları önerebilirsin. Her gönderi yayınlanmadan önce "
        "yönetici incelemesinden geçer.\n\nAşağıdan devam et:",
        reply_markup=home_keyboard()
    )


@dp.callback_query(F.data == "user:home")
async def user_home(call: CallbackQuery):
    await call.message.edit_text(
        "<b>⚡ CRAYZ STORE</b>\n\nBir işlem seç:",
        reply_markup=home_keyboard()
    )
    await call.answer()


@dp.callback_query(F.data == "user:rules")
async def rules(call: CallbackQuery):
    await call.message.edit_text(
        "<b>📌 Paylaşım kuralları</b>\n"
        "• Yalnızca paylaşma hakkına sahip olduğun içerikleri gönder.\n"
        "• Kişisel hesap şifresi, ödeme bilgisi veya özel veri paylaşma.\n"
        "• Zararlı yazılım, kimlik avı, hesap çalma veya güvenlik atlatma aracı gönderme.\n"
        "• Bağlantılar yönetici tarafından incelenir; onay garanti değildir.\n"
        "• Erişim anahtarı alanına yalnızca herkese açık paylaşım anahtarları yaz.\n"
        "• Harici dosyaları indirmeden önce güvenlik kontrolü yap.",
        reply_markup=InlineKeyboardBuilder().button(
            text="⬅️ Menü", callback_data="user:home"
        ).as_markup()
    )
    await call.answer()


@dp.callback_query(F.data == "user:submit")
async def submit_start(call: CallbackQuery, state: FSMContext):
    if await user_is_banned(call.from_user.id):
        return await call.answer("Erişimin kısıtlanmış.", show_alert=True)
    await state.set_state(Submit.game)
    await call.message.answer("🎮 Hangi oyun için? Oyun adını yaz.")
    await call.answer()


@dp.message(Submit.game)
async def submit_game(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value or len(value) > 80:
        return await message.answer("Oyun adı 1–80 karakter olmalı. Tekrar yaz.")
    await state.update_data(game=value)
    await state.set_state(Submit.title)
    await message.answer("📦 İçeriğin adı nedir?")


@dp.message(Submit.title)
async def submit_title(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value or len(value) > 100:
        return await message.answer("İçerik adı 1–100 karakter olmalı. Tekrar yaz.")
    await state.update_data(title=value)
    await state.set_state(Submit.description)
    await message.answer("📝 Açıklamayı yaz (en fazla 1800 karakter).")


@dp.message(Submit.description)
async def submit_description(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    if not value or len(value) > MAX_DESCRIPTION:
        return await message.answer("Açıklama 1–1800 karakter olmalı. Tekrar yaz.")
    await state.update_data(description=value)
    await state.set_state(Submit.link)
    await message.answer("🔗 İndirme veya tanıtım bağlantısını gönder. Bağlantı yoksa <code>yok</code> yaz.")


@dp.message(Submit.link)
async def submit_link(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    if value.lower() == "yok":
        value = ""
    elif not safe_url(value):
        return await message.answer("Geçerli bir http/https bağlantısı yaz veya <code>yok</code> yaz.")
    await state.update_data(link=value)
    await state.set_state(Submit.key)
    await message.answer(
        "🔑 Herkese açık erişim anahtarı varsa yaz. Yoksa <code>yok</code> yaz. "
        "Kişisel şifreni veya özel hesap bilgilerini gönderme."
    )


@dp.message(Submit.key)
async def submit_key(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    if value.lower() == "yok":
        value = ""
    if len(value) > 120:
        return await message.answer("Anahtar en fazla 120 karakter olabilir.")
    data = await state.get_data()
    user = message.from_user
    await save_user(user)
    if await user_is_banned(user.id):
        await state.clear()
        return await message.answer("Bu botu kullanma erişimin kısıtlanmış.")
    async with pool.acquire() as con:
        row = await con.fetchrow("""
            INSERT INTO submissions(user_id,game,title,description,link,access_key)
            VALUES($1,$2,$3,$4,$5,$6) RETURNING id
        """, user.id, data["game"], data["title"], data["description"], data.get("link", ""), value)
    await state.clear()
    await message.answer(
        f"✅ Gönderin #{row['id']} inceleme kuyruğuna alındı. "
        "Onaylanırsa kanalda yayınlanacak."
    )


@dp.message(Command("adminpanel"))
async def admin_panel(message: Message, state: FSMContext):
    if message.chat.type != "private":
        return await message.reply("Güvenlik için /adminpanel komutunu botun özel sohbetinde kullan.")
    uid = message.from_user.id
    if is_admin(uid):
        return await message.answer("<b>🔐 CRAYZ STORE YÖNETİM PANELİ</b>", reply_markup=admin_keyboard())
    now = time.time()
    attempts = [t for t in login_failures.get(uid, []) if now - t < 3600]
    login_failures[uid] = attempts
    if len(attempts) >= 5:
        return await message.answer("Çok fazla hatalı deneme. Bir saat sonra tekrar dene.")
    login_deadlines[uid] = now + 60
    await state.set_state(AdminFlow.password)
    await message.answer("🔑 Yönetici şifresini gönder. İstek 60 saniye içinde geçersiz olur.")


@dp.message(AdminFlow.password)
async def admin_password(message: Message, state: FSMContext):
    uid = message.from_user.id
    if login_deadlines.get(uid, 0) < time.time():
        await state.clear()
        return await message.answer("Süre doldu. Yeniden /adminpanel yaz.")
    supplied = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass
    if hmac.compare_digest(supplied.encode(), ADMIN_PASSWORD.encode()):
        admin_sessions[uid] = time.time() + 4 * 3600
        login_failures.pop(uid, None)
        login_deadlines.pop(uid, None)
        await state.clear()
        async with pool.acquire() as con:
            await con.execute("INSERT INTO admin_audit(user_id,action) VALUES($1,'login')", uid)
        return await bot.send_message(
            uid, "<b>🔓 Yönetici girişi başarılı.</b>", reply_markup=admin_keyboard()
        )
    login_failures.setdefault(uid, []).append(time.time())
    await state.clear()
    await bot.send_message(uid, "❌ Şifre yanlış. Tekrar denemek için /adminpanel yaz.")


@dp.callback_query(F.data.startswith("adm:"))
async def admin_actions(call: CallbackQuery, state: FSMContext):
    if call.message.chat.type != "private" or not is_admin(call.from_user.id):
        return await call.answer("Yönetici oturumu gerekli.", show_alert=True)
    action = call.data.split(":", 1)[1]
    if action == "stats":
        async with pool.acquire() as con:
            users = await con.fetchval("SELECT COUNT(*) FROM users")
            total = await con.fetchval("SELECT COUNT(*) FROM submissions")
            pending = await con.fetchval("SELECT COUNT(*) FROM submissions WHERE status='pending'")
            approved = await con.fetchval("SELECT COUNT(*) FROM submissions WHERE status='approved'")
        await call.message.answer(
            f"📊 <b>İstatistikler</b>\nKullanıcı: {users}\nGönderi: {total}\n"
            f"Bekleyen: {pending}\nYayınlanan: {approved}"
        )
    elif action == "pending":
        async with pool.acquire() as con:
            rows = await con.fetch(
                "SELECT * FROM submissions WHERE status='pending' ORDER BY created_at ASC LIMIT 10"
            )
        if not rows:
            await call.message.answer("Bekleyen gönderi yok.")
        for row in rows:
            await call.message.answer(
                f"<b>İnceleme #{row['id']}</b>\nGönderen: <code>{row['user_id']}</code>\n\n"
                + format_post(row),
                reply_markup=review_keyboard(row["id"])
            )
    elif action == "broadcast":
        await state.set_state(AdminFlow.broadcast)
        await call.message.answer("📢 Duyuru metnini gönder. İptal için /cancel yaz.")
    elif action == "logout":
        admin_sessions.pop(call.from_user.id, None)
        await call.message.answer("Yönetici oturumu kapatıldı.")
    await call.answer()


@dp.callback_query(F.data.startswith("review:"))
async def review(call: CallbackQuery):
    if call.message.chat.type != "private" or not is_admin(call.from_user.id):
        return await call.answer("Yönetici oturumu gerekli.", show_alert=True)
    _, action, raw_id = call.data.split(":")
    sid = int(raw_id)
    async with pool.acquire() as con:
        row = await con.fetchrow("SELECT * FROM submissions WHERE id=$1", sid)
        if not row or row["status"] != "pending":
            return await call.answer("Bu gönderi artık beklemede değil.", show_alert=True)
        if action == "approve":
            try:
                posted = await bot.send_message(
                    CHANNEL_ID, format_post(row), disable_web_page_preview=True
                )
            except Exception:
                log.exception("Channel publish failed")
                return await call.answer(
                    "Kanala gönderilemedi. Botun kanal yöneticisi olduğunu kontrol et.",
                    show_alert=True
                )
            await con.execute(
                "UPDATE submissions SET status='approved', channel_message_id=$2, reviewed_at=NOW() WHERE id=$1",
                sid, posted.message_id
            )
            await con.execute(
                "INSERT INTO admin_audit(user_id,action) VALUES($1,$2)",
                call.from_user.id, f"approve:{sid}"
            )
            try:
                await bot.send_message(row["user_id"], f"✅ Gönderin #{sid} onaylandı ve kanalda yayınlandı.")
            except Exception:
                pass
            await call.message.edit_reply_markup(reply_markup=None)
            await call.answer("Onaylandı ve kanalda yayınlandı.")
        elif action == "reject":
            await con.execute(
                "UPDATE submissions SET status='rejected', reviewed_at=NOW() WHERE id=$1", sid
            )
            await con.execute(
                "INSERT INTO admin_audit(user_id,action) VALUES($1,$2)",
                call.from_user.id, f"reject:{sid}"
            )
            try:
                await bot.send_message(row["user_id"], f"❌ Gönderin #{sid} yayın için onaylanmadı.")
            except Exception:
                pass
            await call.message.edit_reply_markup(reply_markup=None)
            await call.answer("Gönderi reddedildi.")


@dp.message(AdminFlow.broadcast)
async def broadcast(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return await message.answer("Yönetici oturumu gerekli.")
    text = (message.text or "").strip()
    if text == "/cancel":
        await state.clear()
        return await message.answer("Duyuru iptal edildi.")
    if not text or len(text) > 3500:
        return await message.answer("Duyuru 1–3500 karakter olmalı.")
    await state.clear()
    async with pool.acquire() as con:
        ids = await con.fetch("SELECT user_id FROM users WHERE is_banned=FALSE")
    sent = 0
    for item in ids:
        try:
            await bot.send_message(
                item["user_id"], f"📢 <b>CRAYZ STORE DUYURUSU</b>\n\n{html.escape(text)}"
            )
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            continue
    await message.answer(f"✅ Duyuru tamamlandı. Gönderilen: {sent}/{len(ids)}")


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("İşlem iptal edildi.")


async def health(request: web.Request):
    return web.Response(text="Crayz Store is running", status=200)


async def telegram_webhook(request: web.Request):
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        raise web.HTTPUnauthorized()
    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        log.exception("Webhook update failed")
        raise web.HTTPBadRequest()
    return web.Response(text="ok")


async def main():
    await init_db()
    me = await bot.get_me()
    app = web.Application(client_max_size=1024 * 1024)
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    app.router.add_post("/telegram", telegram_webhook)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000")))
    await site.start()
    webhook_url = f"{WEBHOOK_BASE_URL}/telegram"
    await bot.set_webhook(
        webhook_url,
        secret_token=WEBHOOK_SECRET,
        allowed_updates=dp.resolve_used_update_types(),
        drop_pending_updates=False
    )
    log.info("Crayz Store webhook active as @%s at %s", me.username, webhook_url)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        if pool:
            await pool.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
