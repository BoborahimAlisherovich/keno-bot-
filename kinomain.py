import asyncio
import logging
from datetime import datetime
from typing import List, Optional, Tuple, Callable, Dict, Any, Awaitable

from aiogram import Bot, Dispatcher, Router, F, BaseMiddleware
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove, ChatMemberUpdated, TelegramObject, User as TgUser
)

# ======== DB (SQLAlchemy) ========
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text, create_engine, desc
from sqlalchemy.orm import declarative_base, sessionmaker, Session

# ------------- CONFIG -------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("movie-bot")

BOT_TOKEN = "8290091731:AAHhyiSZWrQE9sNK4jD5E5SJtb98KpcGUSU"
SUPER_ADMIN_ID = 6687713690
DATABASE_URL = "sqlite:///movie_bot.db"

ADMIN_USERNAME = "@faxri7"
ADMIN_PHONE = "++998(50) 702 24 08"
VIDEO_TUTORIAL_FILE_ID: Optional[str] = None
ABOUT_TEXT = (
    "ℹ️ Bu bot orqali kino fayllarini kod yoki nom bilan qidirishingiz mumkin.\n"
    "• Kino kodini yoki nomini yuboring yoki menyudan tanlang.\n"
    "• Top-10 bo'limida eng ko'p ko'rilgan kinolar ro'yxati ko'rsatiladi."
)

Base = declarative_base()
engine = create_engine(DATABASE_URL, echo=False, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

# ---------- MODELLAR ----------
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(255), nullable=True)
    first_name = Column(String(255), nullable=True)
    last_name = Column(String(255), nullable=True)
    is_admin = Column(Boolean, default=False)
    is_subscribed = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class Movie(Base):
    __tablename__ = "movies"
    id = Column(Integer, primary_key=True)
    code = Column(String(128), unique=True, index=True, nullable=False)
    file_id = Column(String(512), nullable=False)
    title = Column(String(255), nullable=True)
    info = Column(Text, nullable=True)
    views = Column(Integer, default=0)
    added_by = Column(Integer, nullable=True)
    added_at = Column(DateTime, default=datetime.utcnow)

class Channel(Base):
    __tablename__ = "channels"
    id = Column(Integer, primary_key=True)
    channel_id = Column(String(128), nullable=False)
    name = Column(String(255), nullable=True)
    username = Column(String(255), nullable=True)
    is_private = Column(Boolean, default=False)
    invite_link = Column(String(512), nullable=True)
    added_at = Column(DateTime, default=datetime.utcnow)

class Broadcast(Base):
    __tablename__ = "broadcasts"
    id = Column(Integer, primary_key=True)
    sender_id = Column(Integer, nullable=False)
    sent = Column(Integer, default=0)
    failed = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

def create_tables():
    Base.metadata.create_all(bind=engine)

# ---------- DB helpers ----------
def get_or_create_user(db: Session, user: TgUser):
    u = db.get(User, user.id)
    if not u:
        u = User(
            id=user.id,
            username=user.username,
            first_name=user.first_name,
            last_name=user.last_name,
            is_admin=True if user.id == SUPER_ADMIN_ID else False,
            is_subscribed=False,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
    return u

def is_admin(db: Session, user_id: int) -> bool:
    u = db.get(User, user_id)
    return bool(u and u.is_admin) or (user_id == SUPER_ADMIN_ID)

async def make_admin(db: Session, user_id: int):
    u = db.get(User, user_id)
    if not u:
        try:
            chat = await bot.get_chat(user_id)
            u = User(
                id=user_id,
                username=getattr(chat, "username", None),
                first_name=getattr(chat, "first_name", None),
                last_name=getattr(chat, "last_name", None),
                is_admin=True,
            )
        except Exception as e:
            logger.warning(f"Failed to get user info for {user_id}: {e}")
            u = User(id=user_id, is_admin=True)
        db.add(u)
    else:
        u.is_admin = True
    db.commit()

def remove_admin(db: Session, user_id: int) -> bool:
    if user_id == SUPER_ADMIN_ID:
        return False
    u = db.get(User, user_id)
    if not u:
        return False
    u.is_admin = False
    db.commit()
    return True

def add_channel(db: Session, channel_id: str, name: Optional[str], username: Optional[str], is_private: bool, invite_link: Optional[str]):
    ch = Channel(channel_id=channel_id, name=name, username=username, is_private=is_private, invite_link=invite_link)
    db.add(ch)
    db.commit()

def remove_channel(db: Session, channel_id: str) -> bool:
    ch = db.query(Channel).filter(Channel.channel_id == channel_id).first()
    if not ch:
        return False
    db.delete(ch)
    db.commit()
    return True

def get_channels(db: Session) -> List[Channel]:
    return db.query(Channel).order_by(Channel.added_at.asc(), Channel.id.asc()).all()

def get_movie_by_code(db: Session, code: str) -> Optional[Movie]:
    return db.query(Movie).filter(Movie.code == code).first()

def get_movies_by_title(db: Session, title: str) -> List[Movie]:
    return db.query(Movie).filter(Movie.title.ilike(f"%{title}%")).order_by(Movie.added_at.desc()).all()

def add_movie(db: Session, code: str, file_id: str, title: Optional[str], info: Optional[str], added_by: int) -> Movie:
    m = Movie(code=code, file_id=file_id, title=title, info=info, added_by=added_by)
    db.add(m)
    db.commit()
    return m

def delete_movie(db: Session, code: str) -> bool:
    m = get_movie_by_code(db, code)
    if not m:
        return False
    db.delete(m)
    db.commit()
    return True

def list_movies(db: Session) -> List[Movie]:
    return db.query(Movie).order_by(Movie.added_at.desc()).all()

def top_movies(db: Session, limit: int = 10) -> List[Movie]:
    return db.query(Movie).order_by(desc(Movie.views), desc(Movie.added_at)).limit(limit).all()

# ========== BOT SETUP ==========
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
router = Router()

# ---------- DB middleware ----------
class DbSessionMiddleware(BaseMiddleware):
    def __init__(self, sessionmaker):
        super().__init__()
        self.sessionmaker = sessionmaker

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        session = self.sessionmaker()
        try:
            data["db"] = session
            return await handler(event, data)
        finally:
            session.close()

# ---------- STATES ----------
class AdminStates(StatesGroup):
    add_code = State()
    add_title = State()
    add_file = State()
    add_info = State()
    del_code = State()
    broadcast_wait = State()
    add_admin_id = State()
    remove_admin_id = State()
    add_channel_id = State()
    remove_channel_id = State()

class UserStates(StatesGroup):
    search_code = State()
    search_title = State()

# ---------- KEYBOARDS ----------
def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        resize_keyboard=True,
        keyboard=[
            [KeyboardButton(text="🎬 Kino kod bilan qidirish"), KeyboardButton(text="🔍 Kino nomi bilan qidirish")],
            [KeyboardButton(text="🔝 Top 10 kinolar")],
            [KeyboardButton(text="📞 Admin bilan bog‘lanish"), KeyboardButton(text="📹 Video qo‘llanma")],
            [KeyboardButton(text="ℹ️ Bot haqida")],
        ],
    )

def admin_panel_kb(is_super: bool = False) -> ReplyKeyboardMarkup:
    keyboard = [
        [KeyboardButton(text="➕ Kino qo‘shish"), KeyboardButton(text="❌ Kino o‘chirish")],
        [KeyboardButton(text="📂 Kinolarni ko‘rish"), KeyboardButton(text="📢 Reklama yuborish")],
    ]
    if is_super:
        keyboard.append([KeyboardButton(text="👤 Adminlar"), KeyboardButton(text="📺 Kanallar")])
    keyboard.append([KeyboardButton(text="🚪 Admin paneldan chiqish")])
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=keyboard)

def admins_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Admin qo‘shish", callback_data="add_admin")],
            [InlineKeyboardButton(text="❌ Adminni o‘chirish", callback_data="remove_admin")],
            [InlineKeyboardButton(text="📋 Adminlar ro‘yxati", callback_data="view_admins")],
            [InlineKeyboardButton(text="🔙 Orqaga", callback_data="back_admin_root")],
        ]
    )

def channels_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Kanal qo‘shish", callback_data="add_channel")],
            [InlineKeyboardButton(text="❌ Kanalni o‘chirish", callback_data="remove_channel")],
            [InlineKeyboardButton(text="📋 Kanallar ro‘yxati", callback_data="view_channels")],
            [InlineKeyboardButton(text="🔙 Orqaga", callback_data="back_admin_root")],
        ]
    )

# Birinchi yopiq kanal ma'lumotlari
FIRST_CHANNEL = {
    "channel_id": "-1002167558527",
    "name": "Yopiq kanal",
    "is_private": True,
    "invite_link": "https://t.me/+fjW_y2--o3k3ZjUy"
}

# --------- YOPIQ+OCHIQ kanallar bo'yicha UI ---------
async def subscription_kb(db: Session, only_unsubscribed: Optional[List[int]] = None) -> InlineKeyboardMarkup:
    rows = []
    rows.append([
        InlineKeyboardButton(
            text="1. Yopiq kanal",
            url=FIRST_CHANNEL["invite_link"]
        )
    ])

    channels = get_channels(db)
    for idx, ch in enumerate(channels, start=2):
        if only_unsubscribed and idx not in only_unsubscribed:
            continue
        button_text = f"{idx}. {ch.name or ch.channel_id}"
        if ch.username:
            rows.append([
                InlineKeyboardButton(
                    text=button_text,
                    url=f"https://t.me/{ch.username}"
                )
            ])
        elif ch.invite_link:
            rows.append([
                InlineKeyboardButton(
                    text=button_text,
                    url=ch.invite_link
                )
            ])
        else:
            rows.append([
                InlineKeyboardButton(
                    text=button_text,
                    callback_data=f"no_link_{ch.channel_id}"
                )
            ])
    rows.append([InlineKeyboardButton(text="✅ Tasdiqlash", callback_data="check_subs")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

async def check_user_subscription(user_id: int, db: Session) -> Tuple[bool, List[int]]:
    not_ok_indexes: List[int] = []
    channels = get_channels(db)
    for idx, ch in enumerate(channels, start=2):
        try:
            member = await bot.get_chat_member(ch.channel_id, user_id)
            if member.status not in {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}:
                not_ok_indexes.append(idx)
        except (TelegramForbiddenError, TelegramBadRequest):
            not_ok_indexes.append(idx)
        except Exception as e:
            logger.warning(f"check_user_subscription error for channel {ch.channel_id}: {e}")
            not_ok_indexes.append(idx)
    return len(not_ok_indexes) == 0, not_ok_indexes

async def subscription_summary_text(db: Session) -> str:
    lines = ["📢 Botdan foydalanish uchun quyidagi kanallarga obuna bo‘ling:"]
    lines.append(f"1. {FIRST_CHANNEL['name']} (ixtiyoriy, yopiq)")
    channels = get_channels(db)
    for idx, ch in enumerate(channels, start=2):
        display = ch.name or ch.channel_id
        lines.append(f"{idx}. {display} ({'yopiq' if ch.is_private else 'ochiq'})")
    lines.append("\nObuna bo‘lgach «✅ Tasdiqlash» tugmasini bosing.")
    return "\n".join(lines)

# ---------- HANDLERS ==========
@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext, db: Session):
    if message.chat.type != ChatType.PRIVATE:
        return

    u = get_or_create_user(db, message.from_user)

    is_ok, not_ok = await check_user_subscription(message.from_user.id, db)
    if is_ok or message.from_user.id == SUPER_ADMIN_ID:
        u.is_subscribed = True
        db.commit()
        await message.answer(
            "🎬 Xush kelibsiz!\nKino kodini yoki nomini yuboring yoki menyudan tanlang.",
            reply_markup=main_menu_kb(),
        )
    else:
        text = await subscription_summary_text(db)
        await message.answer(text, reply_markup=await subscription_kb(db, only_unsubscribed=not_ok))

@router.callback_query(F.data == "check_subs")
async def cb_check_subs(callback: CallbackQuery, db: Session):
    if callback.message.chat.type != ChatType.PRIVATE:
        return
    ok, not_ok = await check_user_subscription(callback.from_user.id, db)
    if ok:
        u = db.get(User, callback.from_user.id)
        if u:
            u.is_subscribed = True
            db.commit()
        try:
            await callback.message.edit_text("✅ Obuna tasdiqlandi! Endi botdan bemalol foydalanishingiz mumkin.")
        except Exception:
            pass
        await callback.message.answer("Menyudan tanlang yoki kino kodini/nomini yuboring:", reply_markup=main_menu_kb())
    else:
        await callback.answer("Hali barcha majburiy kanallarga obuna emassiz!", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=await subscription_kb(db, only_unsubscribed=not_ok))
        except Exception:
            pass

@router.callback_query(F.data.startswith("no_link_"))
async def cb_no_link(callback: CallbackQuery):
    channel_id = callback.data.replace("no_link_", "")
    await callback.answer(
        f"Kanal havolasi yo‘q. Iltimos, {channel_id} ni Telegramda qidiring va qo‘shiling.",
        show_alert=True,
    )

@router.message(Command("help"))
async def cmd_help(message: Message, db: Session):
    if message.chat.type != ChatType.PRIVATE:
        return
    await message.answer(
        "🆘 Yordam:\n"
        "• Kino kodini yoki nomini yuboring va bot sizga faylni yuboradi.\n"
        "• /start — botni qayta ishga tushirish.\n"
        "• /admin — admin panel (adminlar uchun)."
    )

@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, db: Session):
    if message.chat.type != ChatType.PRIVATE:
        return
    if not is_admin(db, message.from_user.id):
        await message.answer("❌ Admin ruxsati talab qilinadi.")
        return
    await state.clear()
    is_super = message.from_user.id == SUPER_ADMIN_ID
    await message.answer("👤 Admin panel:", reply_markup=admin_panel_kb(is_super))

# --------- Kino CRUD ---------
@router.message(F.text == "➕ Kino qo‘shish")
async def admin_add_movie(message: Message, state: FSMContext, db: Session):
    if not is_admin(db, message.from_user.id):
        await message.answer("❌ Admin ruxsati talab qilinadi.")
        return
    await state.set_state(AdminStates.add_code)
    await message.answer("📝 Kino kodi? (ixtiyoriy — /skip deb yuborsangiz bo‘ladi)")

@router.message(StateFilter(AdminStates.add_code))
async def st_add_code(message: Message, state: FSMContext, db: Session):
    code = None if message.text.strip().lower() == "/skip" else message.text.strip()
    await state.update_data(code=code)
    await state.set_state(AdminStates.add_title)
    await message.answer("📝 Kino nomi (qisqacha)?")

@router.message(StateFilter(AdminStates.add_title))
async def st_add_title(message: Message, state: FSMContext, db: Session):
    await state.update_data(title=message.text.strip())
    await state.set_state(AdminStates.add_file)
    await message.answer("🎬 Kino faylini yuboring (video yoki document).")

@router.message(StateFilter(AdminStates.add_file), F.video | F.document)
async def st_add_file(message: Message, state: FSMContext, db: Session):
    file_id = message.video.file_id if message.video else message.document.file_id
    await state.update_data(file_id=file_id)
    await state.set_state(AdminStates.add_info)
    await message.answer("📋 Kino haqida to‘liq ma’lumot? (ixtiyoriy — /skip)")

@router.message(StateFilter(AdminStates.add_info))
async def st_add_info(message: Message, state: FSMContext, db: Session):
    info = None if message.text.strip().lower() == "/skip" else message.text.strip()
    data = await state.get_data()

    code = data.get("code") or f"M{int(datetime.utcnow().timestamp())}"
    if get_movie_by_code(db, code):
        await message.answer("❌ Bu kod bilan kino mavjud. /admin ga qayting va boshqatdan kiriting.")
        await state.clear()
        return

    m = add_movie(
        db=db,
        code=code,
        file_id=data["file_id"],
        title=data.get("title"),
        info=info,
        added_by=message.from_user.id,
    )
    await state.clear()
    is_super = message.from_user.id == SUPER_ADMIN_ID
    await message.answer(
        f"✅ Kino bazaga qo‘shildi!\n🎬 Nomi: {m.title or '—'}\n📝 Kodi: {m.code}\n📋 Ma’lumot: {m.info or '—'}",
        reply_markup=admin_panel_kb(is_super),
    )

@router.message(StateFilter(AdminStates.add_file))
async def st_add_file_invalid(message: Message, state: FSMContext, db: Session):
    await message.answer("❌ Iltimos video yoki document yuboring.")

@router.message(F.text == "❌ Kino o‘chirish")
async def admin_delete_movie(message: Message, state: FSMContext, db: Session):
    if not is_admin(db, message.from_user.id):
        await message.answer("❌ Admin ruxsati talab qilinadi.")
        return
    await state.set_state(AdminStates.del_code)
    await message.answer("🗑 O‘chirish uchun kino kodini yuboring:")

@router.message(StateFilter(AdminStates.del_code))
async def st_del_code(message: Message, state: FSMContext, db: Session):
    ok = delete_movie(db, message.text.strip())
    await state.clear()
    is_super = message.from_user.id == SUPER_ADMIN_ID
    if ok:
        await message.answer("✅ Kino o‘chirildi.", reply_markup=admin_panel_kb(is_super))
    else:
        await message.answer("❌ Bunday kod topilmadi.", reply_markup=admin_panel_kb(is_super))

@router.message(F.text == "📂 Kinolarni ko‘rish")
async def admin_list_movies(message: Message, db: Session):
    if not is_admin(db, message.from_user.id):
        await message.answer("❌ Admin ruxsati talab qilinadi.")
        return
    movies = list_movies(db)
    is_super = message.from_user.id == SUPER_ADMIN_ID
    if not movies:
        await message.answer("📂 Bazada kino yo‘q.", reply_markup=admin_panel_kb(is_super))
        return
    chunk = "📂 Kinolar ro‘yxati:\n\n"
    for m in movies:
        line = f"• {m.title or '—'} | kod: {m.code} | 👁 {m.views}\n"
        if len(chunk) + len(line) > 3500:
            await message.answer(chunk)
            chunk = ""
        chunk += line
    if chunk:
        await message.answer(chunk, reply_markup=admin_panel_kb(is_super))

# --------- Broadcast ---------
@router.message(F.text == "📢 Reklama yuborish")
async def admin_broadcast(message: Message, state: FSMContext, db: Session):
    if not is_admin(db, message.from_user.id):
        await message.answer("❌ Admin ruxsati talab qilinadi.")
        return
    await state.set_state(AdminStates.broadcast_wait)
    await message.answer("📢 Endi reklama xabarini yuboring (matn/rasm/video/fayl — qanday bo‘lsa ham).")

@router.message(StateFilter(AdminStates.broadcast_wait))
async def st_broadcast(message: Message, state: FSMContext, db: Session):
    users = db.query(User).all()
    sent, failed = 0, 0

    status = await message.answer("⏳ Yuborilmoqda...")

    for u in users:
        try:
            await bot.copy_message(chat_id=u.id, from_chat_id=message.chat.id, message_id=message.message_id)
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1
        if (sent + failed) % 20 == 0:
            try:
                await status.edit_text(f"📢 Yuborilmoqda...\n✅ {sent}\n❌ {failed}")
            except Exception:
                pass

    br = Broadcast(sender_id=message.from_user.id, sent=sent, failed=failed)
    db.add(br)
    db.commit()

    await status.edit_text(f"✅ Yuborildi: {sent}\n❌ Xato: {failed}\n👥 Jami: {len(users)}")
    await state.clear()
    is_super = message.from_user.id == SUPER_ADMIN_ID
    await message.answer("👤 Admin panel:", reply_markup=admin_panel_kb(is_super))

# --------- Adminlar bo‘limi ---------
@router.message(F.text == "👤 Adminlar")
async def admin_admins(message: Message, state: FSMContext, db: Session):
    if message.from_user.id != SUPER_ADMIN_ID:
        await message.answer("❌ Faqat super admin uchun.")
        return
    await state.clear()
    await message.answer("👤 Adminlarni boshqarish:", reply_markup=ReplyKeyboardRemove())
    await message.answer("Tanlang:", reply_markup=admins_inline_kb())

@router.callback_query(F.data == "add_admin")
async def cb_add_admin(callback: CallbackQuery, state: FSMContext, db: Session):
    if callback.from_user.id != SUPER_ADMIN_ID:
        await callback.answer("Faqat super-admin ruxsatiga ega.", show_alert=True)
        return
    await state.set_state(AdminStates.add_admin_id)
    await callback.message.answer("🆔 Admin qilish uchun user ID yuboring:")

@router.message(StateFilter(AdminStates.add_admin_id))
async def st_add_admin_id(message: Message, state: FSMContext, db: Session):
    try:
        uid = int(message.text.strip())
    except ValueError:
        await message.answer("❌ Raqamli user ID yuboring.")
        return
    await make_admin(db, uid)
    await state.clear()
    await message.answer(f"✅ {uid} admin qilindi.", reply_markup=admin_panel_kb(True))

@router.callback_query(F.data == "remove_admin")
async def cb_remove_admin(callback: CallbackQuery, state: FSMContext, db: Session):
    if callback.from_user.id != SUPER_ADMIN_ID:
        await callback.answer("Faqat super-admin ruxsati.", show_alert=True)
        return
    await state.set_state(AdminStates.remove_admin_id)
    await callback.message.answer("🆔 Adminlikni bekor qilish uchun user ID yuboring:")

@router.message(StateFilter(AdminStates.remove_admin_id))
async def st_remove_admin_id(message: Message, state: FSMContext, db: Session):
    try:
        uid = int(message.text.strip())
    except ValueError:
        await message.answer("❌ Raqamli user ID yuboring.")
        return
    ok = remove_admin(db, uid)
    await state.clear()
    if ok:
        await message.answer(f"✅ {uid} adminlikdan olindi.", reply_markup=admin_panel_kb(True))
    else:
        await message.answer("❌ Topilmadi yoki super-adminni o‘chira olmaysiz.", reply_markup=admin_panel_kb(True))

@router.callback_query(F.data == "view_admins")
async def cb_view_admins(callback: CallbackQuery, state: FSMContext, db: Session):
    if callback.from_user.id != SUPER_ADMIN_ID:
        await callback.answer("Ruxsat yo‘q.", show_alert=True)
        return
    await state.clear()
    admins = db.query(User).filter(User.is_admin == True).all()
    text = f"👤 Adminlar:\n• Super Admin: {SUPER_ADMIN_ID}\n\n"
    for a in admins:
        full_name = f"{a.first_name or ''} {a.last_name or ''}".strip() or "Unknown"
        text += f"ID: {a.id} | @{a.username or '-'} | {full_name}\n"
    await callback.message.answer(text, reply_markup=admins_inline_kb())

@router.callback_query(F.data == "back_admin_root")
async def cb_back_admin_root(callback: CallbackQuery, state: FSMContext, db: Session):
    await state.clear()
    await callback.message.answer("👤 Admin panel:", reply_markup=admin_panel_kb(True))

# --------- Kanallar bo‘limi ---------
@router.message(F.text == "📺 Kanallar")
async def admin_channels(message: Message, state: FSMContext, db: Session):
    if message.from_user.id != SUPER_ADMIN_ID:
        await message.answer("❌ Faqat super admin uchun.")
        return
    await state.clear()
    await message.answer("📺 Kanallarni boshqarish:", reply_markup=ReplyKeyboardRemove())
    await message.answer("Tanlang:", reply_markup=channels_inline_kb())

@router.callback_query(F.data == "add_channel")
async def cb_add_channel(callback: CallbackQuery, state: FSMContext, db: Session):
    if callback.from_user.id != SUPER_ADMIN_ID:
        await callback.answer("Ruxsat yo‘q.", show_alert=True)
        return
    await state.set_state(AdminStates.add_channel_id)
    await callback.message.answer("📺 Kanal ID yuboring (masalan: @username yoki -100123456789):")

@router.message(StateFilter(AdminStates.add_channel_id))
async def st_add_channel_id(message: Message, state: FSMContext, db: Session):
    channel_id = message.text.strip()
    # Normalize: allow username without @ as well
    if not channel_id.startswith("@") and channel_id.startswith("t.me/"):
        # convert t.me/username to @username
        try:
            username = channel_id.split("/")[-1]
            channel_id = f"@{username}"
        except Exception:
            pass

    try:
        # Try to fetch chat info. This works for open channels or if bot is a member of the channel.
        chat = await bot.get_chat(channel_id)
        username = getattr(chat, "username", None)
        title = getattr(chat, "title", None) or getattr(chat, "first_name", None) or channel_id
        is_private = False if username else True
        invite_link = None
        if is_private:
            try:
                invite_link = await bot.export_chat_invite_link(channel_id)
            except Exception as e:
                logger.warning(f"Failed to export invite link for {channel_id}: {e}")
        add_channel(
            db,
            channel_id=channel_id,
            name=title,
            username=username,
            is_private=is_private,
            invite_link=invite_link
        )
        display_name = f"@{username}" if username else title
        await message.answer(f"✅ Kanal qo‘shildi: {display_name}", reply_markup=admin_panel_kb(True))
    except (TelegramForbiddenError, TelegramBadRequest) as e:
        # Bot cannot access chat details (probably not a member / private). Still save the ID if it looks valid.
        if channel_id.startswith("-100") or channel_id.startswith("@"):
            add_channel(db, channel_id=channel_id, name=None, username=None, is_private=True, invite_link=None)
            await message.answer(
                f"⚠️ Kanal ma'lumotini olishning iloji bo'lmadi, lekin ID saqlandi: {channel_id}\n"
                f"Iltimos, botni kanalga admin qilib qo'ying yoki @username formatida yuboring.",
                reply_markup=admin_panel_kb(True)
            )
        else:
            await message.answer(f"❌ Kanalni olishda xato: {e}")
    except Exception as e:
        await message.answer(f"❌ Kanalni olishda xato: {e}")
    await state.clear()

@router.callback_query(F.data == "remove_channel")
async def cb_remove_channel(callback: CallbackQuery, state: FSMContext, db: Session):
    if callback.from_user.id != SUPER_ADMIN_ID:
        await callback.answer("Ruxsat yo‘q.", show_alert=True)
        return
    await state.set_state(AdminStates.remove_channel_id)
    await callback.message.answer("🗑 O‘chirish uchun kanal ID yuboring (@kanal yoki -100...):")

@router.message(StateFilter(AdminStates.remove_channel_id))
async def st_remove_channel_id(message: Message, state: FSMContext, db: Session):
    ok = remove_channel(db, message.text.strip())
    await state.clear()
    await message.answer("✅ O‘chirildi." if ok else "❌ Topilmadi.", reply_markup=admin_panel_kb(True))

@router.callback_query(F.data == "view_channels")
async def cb_view_channels(callback: CallbackQuery, state: FSMContext, db: Session):
    if callback.from_user.id != SUPER_ADMIN_ID:
        await callback.answer("Ruxsat yo‘q.", show_alert=True)
        return
    await state.clear()
    chs = get_channels(db)
    if not chs:
        await callback.message.answer("📺 Majburiy kanal yo‘q.", reply_markup=channels_inline_kb())
        return
    text = "📺 Majburiy ochiq kanallar (2-dan boshlab):\n\n"
    for idx, ch in enumerate(chs, start=2):
        text += f"{idx}. {ch.name or ch.channel_id} | ID: {ch.channel_id} | {'yopiq' if ch.is_private else 'ochiq'}\n"
    await callback.message.answer(text, reply_markup=channels_inline_kb())

# --------- Foydalanuvchi oqimi ---------
@router.message(F.text == "🎬 Kino kod bilan qidirish")
async def user_search_by_code(message: Message, state: FSMContext, db: Session):
    await state.set_state(UserStates.search_code)
    await message.answer("🔎 Kino kodini yuboring:")

@router.message(StateFilter(UserStates.search_code))
async def st_user_search_code(message: Message, state: FSMContext, db: Session):
    await state.clear()
    await handle_movie_code(message, db)

@router.message(F.text == "🔍 Kino nomi bilan qidirish")
async def user_search_by_title(message: Message, state: FSMContext, db: Session):
    await state.set_state(UserStates.search_title)
    await message.answer("🔎 Kino nomini yuboring:")

@router.message(StateFilter(UserStates.search_title))
async def st_user_search_title(message: Message, state: FSMContext, db: Session):
    await state.clear()
    user = get_or_create_user(db, message.from_user)

    if message.from_user.id != SUPER_ADMIN_ID:
        ok, not_ok = await check_user_subscription(message.from_user.id, db)
        if not ok:
            text = await subscription_summary_text(db)
            await message.answer(text, reply_markup=await subscription_kb(db, only_unsubscribed=not_ok))
            return
        if not user.is_subscribed:
            user.is_subscribed = True
            db.commit()

    title_query = message.text.strip()
    movies = get_movies_by_title(db, title_query)
    if not movies:
        await message.answer(
            "❌ Bunday nomdagi kino topilmadi. Nomni tekshirib qayta yuboring.",
            reply_markup=main_menu_kb(),
        )
        return

    # Send short list first
    response = "🔍 Topilgan kinolar:\n\n"
    for i, movie in enumerate(movies, start=1):
        response += f"{i}. {movie.title or '—'} | Kod: {movie.code} | 👁 {movie.views}\n"
    await message.answer(response, reply_markup=main_menu_kb())

    # Then send the actual media (video/document) for each matched movie
    for movie in movies:
        caption = f"🎬 <b>{movie.title or 'Kino'}</b>\n\n"
        if movie.info:
            caption += f"{movie.info}\n\n"
        caption += f"📝 Kod: <code>{movie.code}</code>  👁 {movie.views}"

        try:
            await bot.send_video(message.chat.id, movie.file_id, caption=caption, parse_mode="HTML")
            movie.views += 1
        except TelegramBadRequest:
            # fallback to document if it's not a video
            try:
                await bot.send_document(message.chat.id, movie.file_id, caption=caption, parse_mode="HTML")
                movie.views += 1
            except Exception as e:
                logger.warning(f"Failed to send media for {movie.code}: {e}")
                await message.answer(f"❌ {movie.title or movie.code} yuborilmadi: {e}")
        except Exception as e:
            logger.warning(f"Failed to send video for {movie.code}: {e}")
            await message.answer(f"❌ {movie.title or movie.code} yuborilmadi: {e}")

    db.commit()

@router.message(F.text == "🔝 Top 10 kinolar")
async def user_top10(message: Message, state: FSMContext, db: Session):
    await state.clear()
    movies = top_movies(db, limit=10)
    if not movies:
        await message.answer("🔝 Hozircha statistika yo‘q.", reply_markup=main_menu_kb())
        return
    lines = ["🔝 Top 10 kinolar:"]
    for i, m in enumerate(movies, start=1):
        lines.append(f"{i}. {m.title or '—'} — {m.code}  👁 {m.views}")
    await message.answer("\n".join(lines), reply_markup=main_menu_kb())

@router.message(F.text == "📞 Admin bilan bog‘lanish")
async def user_contact_admin(message: Message, state: FSMContext, db: Session):
    await state.clear()
    u = ADMIN_USERNAME or "—"
    await message.answer(
        f"📞 Admin aloqa:\n• Username: {u}\n• Telefon: {ADMIN_PHONE or '—'}",
        reply_markup=main_menu_kb(),
    )

@router.message(F.text == "📹 Video qo‘llanma")
async def user_tutorial(message: Message, state: FSMContext, db: Session):
    await state.clear()
    if VIDEO_TUTORIAL_FILE_ID:
        await bot.send_video(
            message.chat.id,
            VIDEO_TUTORIAL_FILE_ID,
            caption="📹 Botdan foydalanish bo‘yicha qo‘llanma",
            reply_markup=main_menu_kb(),
        )
    else:
        await message.answer(
            f"📹 Video qo‘llanma fayl ID o‘rnatilmagan. Admin bilan bog‘laning: {ADMIN_USERNAME}",
            reply_markup=main_menu_kb(),
        )

@router.message(F.text == "ℹ️ Bot haqida")
async def user_about(message: Message, state: FSMContext, db: Session):
    await state.clear()
    await message.answer(ABOUT_TEXT, reply_markup=main_menu_kb())

@router.message(F.text == "🚪 Admin paneldan chiqish")
async def admin_exit(message: Message, state: FSMContext, db: Session):
    if not is_admin(db, message.from_user.id):
        return
    await state.clear()
    await message.answer("👋 Admin panel yopildi.", reply_markup=main_menu_kb())

async def handle_movie_code(message: Message, db: Session):
    user = get_or_create_user(db, message.from_user)

    if message.from_user.id != SUPER_ADMIN_ID:
        ok, not_ok = await check_user_subscription(message.from_user.id, db)
        if not ok:
            text = await subscription_summary_text(db)
            await message.answer(text, reply_markup=await subscription_kb(db, only_unsubscribed=not_ok))
            return
        if not user.is_subscribed:
            user.is_subscribed = True
            db.commit()

    code = message.text.strip()
    movie = get_movie_by_code(db, code)
    if not movie:
        await message.answer(
            "❌ Bunday koddagi kino topilmadi. Kodni tekshirib qayta yuboring.",
            reply_markup=main_menu_kb(),
        )
        return

    caption = f"🎬 <b>{movie.title or 'Kino'}</b>\n\n"
    if movie.info:
        caption += f"{movie.info}\n\n"
    caption += f"📝 Kod: <code>{movie.code}</code>"

    try:
        await bot.send_video(message.chat.id, movie.file_id, caption=caption, parse_mode="HTML")
    except TelegramBadRequest:
        await bot.send_document(message.chat.id, movie.file_id, caption=caption, parse_mode="HTML")
    except Exception as e:
        await message.answer(f"❌ Yuborishda xato: {e}", reply_markup=main_menu_kb())
        return

    movie.views += 1
    db.commit()

@router.message(F.text)
async def any_text_handler(message: Message, state: FSMContext, db: Session):
    blocked = {
        "➕ Kino qo‘shish", "❌ Kino o‘chirish", "📂 Kinolarni ko‘rish",
        "📢 Reklama yuborish", "👤 Adminlar", "📺 Kanallar",
        "🚪 Admin paneldan chiqish", "🎬 Kino kod bilan qidirish", "🔍 Kino nomi bilan qidirish",
        "🔝 Top 10 kinolar", "📞 Admin bilan bog‘lanish", "📹 Video qo‘llanma", "ℹ️ Bot haqida",
    }
    if message.text in blocked or message.text.startswith("/"):
        await state.clear()
        return
    await handle_movie_code(message, db)

@router.chat_member()
async def chat_member_updates(event: ChatMemberUpdated, db: Session):
    try:
        user_id = event.from_user.id
        event_chat_id = str(event.chat.id)
        event_username = f"@{event.chat.username}" if getattr(event.chat, 'username', None) else None

        target_ids = {event_chat_id}
        if event_username:
            target_ids.add(event_username)

        ch_ids = {c.channel_id for c in get_channels(db)}
        if ch_ids.intersection(target_ids):
            status = event.new_chat_member.status
            # status can be Enum or string; compare string values to be safe
            status_value = status.value if hasattr(status, "value") else str(status)
            if status_value in {"left", "kicked"}:
                u = db.get(User, user_id)
                if u and u.is_subscribed:
                    u.is_subscribed = False
                    db.commit()
                    try:
                        await bot.send_message(
                            user_id,
                            "⚠️ Majburiy kanallardan birini tark etdingiz. Botdan foydalanish uchun qayta obuna bo‘ling.",
                            reply_markup=main_menu_kb(),
                        )
                    except Exception:
                        pass
    except Exception as e:
        logger.warning(f"chat_member_updates error: {e}")

# ---------- INIT & RUN ----------
async def init_db_and_seed():
    create_tables()
    with SessionLocal() as db:
        su = db.get(User, SUPER_ADMIN_ID)
        if not su:
            su = User(
                id=SUPER_ADMIN_ID,
                username="SuperAdmin",
                first_name="Super",
                last_name="Admin",
                is_admin=True,
                is_subscribed=True,
            )
            db.add(su)
            db.commit()

async def main():
    if not BOT_TOKEN or BOT_TOKEN == "PASTE_YOUR_BOT_TOKEN_HERE":
        print("❌ BOT_TOKEN ni to‘ldiring!")
        return
    if SUPER_ADMIN_ID in (0, 123456789):
        print("❌ SUPER_ADMIN_ID ni to‘g‘ri ID ga almashtiring!")
        return

    await init_db_and_seed()

    dp.include_router(router)
    dp.update.middleware(DbSessionMiddleware(SessionLocal))

    allowed_updates = ["message", "callback_query", "chat_member"]

    print("🤖 Bot ishga tushmoqda...")
    try:
        await dp.start_polling(bot, allowed_updates=allowed_updates)
    finally:
        await bot.session.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("🛑 To‘xtatildi")