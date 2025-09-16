import asyncio
import datetime
from datetime import datetime
import json
import logging
import os
import sys, os
import io
import subprocess, sys
import traceback
import shutil
import zipfile
from uuid import uuid4
from io import BytesIO
import requests
import g4f
from g4f.client import Client
from g4f.errors import MissingRequirementsError
import re
import html
from concurrent.futures import ThreadPoolExecutor
from g4f.client import AsyncClient
from g4f.Provider import HuggingFaceMedia
from aiogram.types import InputFile
import speech_recognition as sr
from aiogram.utils.exceptions import MessageNotModified
from aiogram.dispatcher.middlewares import BaseMiddleware
from aiogram.dispatcher.handler import CancelHandler
from pyppeteer import chromium_downloader
from pyppeteer.chromium_downloader import chromium_executable
from datetime import datetime, timedelta
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram import Bot, Dispatcher, types
from aiogram.types import InputFile, ParseMode, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher import FSMContext
from aiogram.contrib.middlewares.logging import LoggingMiddleware
from aiogram.utils import executor
import config
from config import BOT_TOKEN, STICKER_LOADING, STICKER_WELCOME,STICKER_ERROR,STICKER_PROFILE,STICKER_VOICE,STICKER_IMAGE
from pers import bot_personality, bot_image, bot_voice

# ----------------- Константы и настройки -----------------
LOG_DIR = 'Log/'
GENERATE_DIR = 'generated_media'
CHANNEL_USERNAME = "Shmygza"
RESTART_DATA_FILE = "restart_info.json"
INDEX_FILE = "users_index.json"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
demo_script = os.path.join(BASE_DIR, "MakeItTalk", "MakeItTalk-main", "main_end2end.py")
avatar_image = os.path.join(BASE_DIR, "ava.jpg")
checking_tasks = {}
EDITABLE_FILES = [
    "main.py",
    "users.json",
    "pers.py",
    "requirements.txt",
    "config.py",
    "SETTINGS.py"
]

os.makedirs(LOG_DIR, exist_ok=True)
os.environ["CHROME_EXECUTABLE_PATH"] = "/home/container/.local/share/pyppeteer/local-chromium/575458/chrome-linux/chrome"
logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)
bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(bot, storage=storage)
dp.middleware.setup(LoggingMiddleware())
# Файл для хранения данных пользователей и статистики
USERS_FILE    = "users.json"
SITE_PROCESS = None
SETTINGS_FILE = "SETTINGS.json"
text_histories  = {}  # user_id → {'prompt': str, 'responses': [str], 'index': int}
image_histories = {}  # user_id → {'prompt': str, 'urls': [str],      'index': int}
support_requests = {}          # uid → {'text': str, 'time': datetime}
support_admin_context = {}     # uid → admin_id (кто отвечает)
users = {}
async def schedule_reboot():
    """
    Каждую ночь в 23:54 рассылает всем пользователям предупреждение
    о перезагрузке (с 23:55 до 00:05), а в 00:00 выполняет os.execv для перезапуска процесса.
    """
    while True:
        now = datetime.now()
        # целевое время сегодня в 23:54
        target = now.replace(hour=23, minute=54, second=0, microsecond=0)
        if now >= target:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())

        # рассылка в 23:54
        warning = ("⚠️ Бот будет перезагружуен в 00:00 и будет недоступен с 23:55 до 00:05.")
        for uid in users.keys():
            try:
                print("warning")
            except Exception:
                continue

        # ждём до 00:00
        await asyncio.sleep((target.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - target).total_seconds())

        # перезапуск процесса
        os.execv(sys.executable, [sys.executable] + sys.argv)

def load_settings():
    defaults = {
        "text_model": "o3-mini",
        "image_model": "midjourney",
        "video_api_key": "",
        "maintenance": False,
        "sticker_loading":   STICKER_LOADING,
        "sticker_error":     STICKER_ERROR,
        "sticker_welcome":   STICKER_WELCOME,
        "sticker_profile":   STICKER_PROFILE,
        "sticker_voice":     STICKER_VOICE,
        "sticker_image":     STICKER_IMAGE
    }

    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
            except json.JSONDecodeError:
                # Если файл повреждён — сбрасываем на дефолты
                data = {}
    else:
        data = {}

    # Обеспечиваем наличие всех ключей из defaults
    for key, default in defaults.items():
        data.setdefault(key, default)

    return data
    
def load_users():
    global users
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r", encoding="utf-8") as f:
                users = json.load(f)
            # Проходим по всем пользователям и добавляем нужные ключи, если они отсутствуют
            for uid, data in users.items():
                if "admin" not in data:
                    data["admin"] = False
                if "banned" not in data:
                    data["banned"] = False
        except Exception as e:
            logger.error(f"Ошибка загрузки пользователей: {e}")
    else:
        users = {}
    return users
def nav_kb(kind: str):
    return InlineKeyboardMarkup().add(
        InlineKeyboardButton("⬅️", callback_data=f"nav_{kind}_prev"),
        InlineKeyboardButton("➡️", callback_data=f"nav_{kind}_next"),
    )
def build_chats_kb(uid: str, include_delete: bool = False) -> InlineKeyboardMarkup:
    """
    Построить InlineKeyboard для списка чатов пользователя.
    Если include_delete=True — кнопки будут иметь callback_data для удаления.
    """
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("Создать чат", callback_data="create_chat"))
    kb.add(InlineKeyboardButton("Удалить чат", callback_data="delete_chat"))
    if include_delete:
        # Добавляем отдельную кнопку отмены в начало списка удаления
        kb.add(InlineKeyboardButton("❌ Отмена", callback_data="open_chats"))

    user_chats = users.get(uid, {}).get("chats", {})
    if user_chats:
        for chat_id, data in user_chats.items():
            name = data.get("name", "Без имени")
            if include_delete:
                kb.add(InlineKeyboardButton(f"🗑️ Удалить «{name}»", callback_data=f"confirm_delete_chat:{chat_id}"))
            else:
                kb.add(InlineKeyboardButton(name, callback_data=f"open_chat:{chat_id}"))
    else:
        kb.add(InlineKeyboardButton("— Чатов нет —", callback_data="noop"))

    kb.add(InlineKeyboardButton("🔙 Назад", callback_data="back_to_profile"))
    return kb
def save_settings(settings: dict):
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)
def format_timedelta(delta: timedelta) -> str:
    total = int(delta.total_seconds())
    y, rem = divmod(total, 31536000)
    m, rem = divmod(rem, 2592000)
    d, rem = divmod(rem, 86400)
    h, rem = divmod(rem, 3600)
    mi, s = divmod(rem, 60)
    parts = []
    if y: parts.append(f"{y}г")
    if m: parts.append(f"{m}м")
    if d: parts.append(f"{d}д")
    parts.append(f"{h:02d}:{mi:02d}:{s:02d}")
    return " ".join(parts)

async def send_prompt(chat_id: int, text: str, **kwargs):
    """
    Отправляет сообщение с указанным текстом, автоматически добавляя к переданной (или новой) клавиатуре кнопку "❌ Отменить".
    Если уже передан параметр reply_markup, то к нему добавляется кнопка отмены.
    """
    if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
        keyboard = kwargs["reply_markup"]
    else:
        keyboard = InlineKeyboardMarkup()
    keyboard.add(InlineKeyboardButton("❌ Отменить", callback_data="cancel_edit"))
    kwargs["reply_markup"] = keyboard
    return await bot.send_message(chat_id, text, **kwargs)
    
def apply_custom_tags(text: str) -> str:
    # 1. Удаляем <!doctype>
    text = re.sub(r'<!doctype[^>]*>', '', text, flags=re.IGNORECASE)

    # 2. <think>…</think> → <blockquote>
    def think_replacer(m):
        inner = re.sub(r'<[^>]+>', '', m.group(1)).strip()
        return f'<blockquote expandable>💭 Размышление:\n{html.escape(inner)}</blockquote>'
    text = re.sub(r'<think\b[^>]*>(.*?)</think>',
                  think_replacer,
                  text, flags=re.IGNORECASE | re.DOTALL)

    # 3. Преобразуем reasoning/thinking блоки в <pre>
    def block_replacer(m):
        clean = re.sub(r'<[^>]+>', '', m.group(0)).strip()
        return f'<pre>{html.escape(clean)}</pre>'
    text = re.sub(r'(Started (?:reasoning|thinking)\.\.\..*?Done in \d+s\.)',
                  block_replacer,
                  text, flags=re.IGNORECASE | re.DOTALL)

    # 4. Удаление цитат-ссылок вида > [i] [text](url)
    text = re.sub(r'(?m)^>\s*\[\d+\]\s*\[[^\]]+?\]\([^\)]+?\)', '', text)
    text = re.sub(r'(?m)^>\s*$', '', text)

    # 5. Собираем все URL
    url_pattern = r'(https?://[^\s)]+)'
    found = re.findall(url_pattern, text)
    unique_urls = sorted(set(found))

    # 6. Markdown-ссылки [text](url) → text
    text = re.sub(r'\[([^\]]+?)\]\((https?://[^\s)]+?)\)', r'\1', text)

    # 7. Удаление «голых» URL
    text = re.sub(url_pattern, '', text)

    # 8. Преобразование code-блоков и inline-кода
    text = re.sub(r'```([\s\S]+?)```',
                  lambda m: f'<pre>{html.escape(m.group(1).strip())}</pre>',
                  text)
    text = re.sub(r'(?<!`)`([^`\n]+?)`(?!`)',
                  lambda m: f'<code>{html.escape(m.group(1))}</code>',
                  text)

    # 9. Преобразование прочего Markdown в HTML
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'(?<!\*)\*(?!\*)(.+?)\*(?!\*)', r'<i>\1</i>', text)
    text = re.sub(r'(?<!_)_(?!_)(.+?)_(?!_)', r'<i>\1</i>', text)
    text = re.sub(r'~~(.+?)~~', r'<s>\1</s>', text)
    text = re.sub(r'(?m)^#{1,6}\s*(.+)$', r'<b>\1</b>', text)
    text = re.sub(r'(?m)^\s*[-*]\s+', '• ', text)
    text = re.sub(r'(?m)^(\d+)\.\s+', r'\1. ', text)

    # 10. Удаляем лишние пустые строки
    text = re.sub(r'\n{3,}', '\n\n', text)

    # 11. Удаляем все <span> теги
    text = re.sub(r'</?span[^>]*>', '', text)

    # 12. Добавляем блок источников, если есть ссылки
    if unique_urls:
        srcs = '\n'.join(f'[{i+1}] {html.escape(u)}' for i, u in enumerate(unique_urls))
        text += f'\n\n<pre>ℹ️ Источники информации:\n{srcs}</pre>'

    # 13. Навигация
    text += '\n\nИспользуйте кнопки ⬅️ и ➡️, чтобы листать варианты'

    return text.strip()

def save_users(users_data):
    try:
        with open(USERS_FILE, "w", encoding="utf-8") as f:
            json.dump(users_data, f, ensure_ascii=False, indent=4)
    except Exception as e:
        logger.error(f"Ошибка сохранения пользователей: {e}")

load_users()
def update_user_stat(user_id: int, key: str):
    uid = str(user_id)
    if uid in users:
        users[uid][key] = users[uid].get(key, 0) + 1
        save_users(users)

def get_user_personality_text(user_id: int) -> str:
    uid = str(user_id)
    if uid in users and users[uid].get("personality_text"):
        return users[uid]["personality_text"]
    return bot_personality
def get_user_personality_voice(user_id: int) -> str:
    uid = str(user_id)
    if uid in users and users[uid].get("personality_voice"):
        return users[uid]["personality_voice"]
    return bot_voice
def get_user_personality_image(user_id: int) -> str:
    uid = str(user_id)
    if uid in users and users[uid].get("personality_image"):
        return users[uid]["personality_image"]
    return bot_image

def get_user_web_search(user_id: int) -> bool:
    uid = str(user_id)
    if uid in users and "web_search" in users[uid]:
        return users[uid]["web_search"]
    return True  # По умолчанию поиск включён

# ----------------- Состояния регистрации -----------------
class ChatExitMiddleware(BaseMiddleware):
    """
    Если пользователь находится в чате (users[uid]['current_chat'] != None),
    то любое нажатие inline-кнопки (callback_query) — кроме явно чатовых —
    автоматически выводит пользователя из чата (current_chat = None).
    Это НЕ трогает текстовые сообщения: отправка текста в чате с ИИ продолжает работать.
    """

    async def on_pre_process_callback_query(self, query: types.CallbackQuery, data: dict):
        uid = str(query.from_user.id)
        # если пользователя нет в users — ничего не делаем
        if uid not in users:
            return

        # если пользователь не в чате — ничего не делаем
        if not users.get(uid, {}).get("current_chat"):
            return

        cb = query.data or ""

        # Белый список callback'ов, которые НЕ должны выводить пользователя из чата
        allowed_prefixes = (
            "open_chat:",          # выбор и открытие чата
            "leave_chat",          # выход из чата
            "open_chats",          # меню чатов
            "create_chat",         # создание чата
            "confirm_delete_chat:",# удаление чата подтверждение
            "noop",                # noop
            "nav_",                # навигация по ответам (nav_text_prev/next, nav_image_...)
            "cancel_edit",         # отмена диалогов/форм
            "admin:tech_support:", # (если нужно) можно добавить и другие чат-связанные префиксы
        )
        # Если callback начинается с одного из префиксов — считаем это чатовой/внутренней операцией
        if any(cb.startswith(p) for p in allowed_prefixes):
            return

        # Иначе — прерываем нахождение в чате
        try:
            users[uid]["current_chat"] = None
            save_users(users)
        except Exception:
            # не фатально — продолжаем
            pass

        # Подтверждаем callback и уведомляем пользователя (без модального окна)
        try:
            await query.answer("⏹ Вы автоматически вышли из чата (взаимодействие с ботом).")
        except Exception:
            pass

        # Отправим пользователю главное меню (как в leave_chat)
        try:
            main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
            main_menu.add(KeyboardButton("👤 Профиль"))
            main_menu.add(KeyboardButton("💬 Чаты"))
            if is_admin(int(uid)):
                main_menu.add(KeyboardButton("🛡️ Админ панель"))
            await bot.send_message(int(uid), "Вы были автоматически выведены из чата.", reply_markup=main_menu)
        except Exception:
            pass

class Registration(StatesGroup):
    waiting_for_name = State()
    waiting_for_text_personality_decision = State()
    waiting_for_text_personality = State()
    waiting_for_image_personality = State()
    waiting_for_image_personality_input = State()   # ← добавляем
    waiting_for_voice_choice = State()               # ← добавляем
    waiting_for_voice_personality = State()          # ← добавляем
class AdminSearch(StatesGroup):
    waiting_for_query = State()

class TechSupportStates(StatesGroup):
    waiting_for_user_request = State()
    waiting_for_admin_reply   = State()
class AdminSend(StatesGroup):
    waiting_for_text = State()
    
class EditSettings(StatesGroup):
    waiting_for_video_api_key = State()
# Состояния редактирования профиля
class EditStickers(StatesGroup):
    waiting_for_sticker = State()  # ждем присланный стикер

class EditProfile(StatesGroup):
    waiting_for_new_name = State()
    waiting_for_new_text_personality = State()
    waiting_for_new_image_personality = State()
    waiting_for_new_voice_personality = State()
    waiting_for_stat_change = State()

class Broadcast(StatesGroup):
    waiting_for_broadcast_text = State()
    waiting_for_broadcast_time = State()

class ChatStates(StatesGroup):
    waiting_for_chat_name = State()
class BanMiddleware(BaseMiddleware):
    async def on_pre_process_message(self, message: types.Message, data: dict):
        uid = str(message.from_user.id)
        if users.get(uid, {}).get("banned", False):
            await message.reply("⚠️ Извините, но доступ к боту для вас временно ограничен. Обратитесь к администратору за дополнительной информацией.")
            raise CancelHandler()
    
    async def on_pre_process_callback_query(self, query: types.CallbackQuery, data: dict):
        uid = str(query.from_user.id)
        if users.get(uid, {}).get("banned", False):
            await query.answer("⚠️ Доступ к боту для вас временно ограничен. Обратитесь к администратору за поддержкой.", show_alert=True)
            raise CancelHandler()
class MaintenanceMiddleware(BaseMiddleware):
    async def on_pre_process_message(self, message: types.Message, data: dict):
        if SETTINGS.get("maintenance") and not is_admin(message.from_user.id):
            await message.reply(
                "🚧 Бот временно недоступен по техническим причинам.\n"
                "Попробуйте позже."
            )
            raise CancelHandler()

    async def on_pre_process_callback_query(self, query: types.CallbackQuery, data: dict):
        if SETTINGS.get("maintenance") and not is_admin(query.from_user.id):
            await query.answer(
                "🚧 Бот временно недоступен по техническим причинам.",
                show_alert=True
            )
            raise CancelHandler()


    async def on_pre_process_callback_query(self, query: types.CallbackQuery, data: dict):
        if query.message and query.message.chat.type != types.ChatType.PRIVATE:
            raise CancelHandler()

    # Здесь можно сохранить списки или обновить настройки бота
# ----------------- Хранение данных о запросах -----------------
image_prompts = {}     # для генерации изображений
text_requests = {}     # для текстовых запросов
user_in_progress = {}  # для отслеживания "занятости" пользователя
dp.middleware.setup(BanMiddleware())

dp.middleware.setup(MaintenanceMiddleware())
dp.middleware.setup(ChatExitMiddleware())
SETTINGS=load_settings()
TEXT_MODEL   = SETTINGS.get("text_model", "o3-mini")
IMAGE_MODEL  = SETTINGS.get("image_model", "midjourney")
HF_API_KEY   = SETTINGS.get("video_api_key")
MAINTENANCE  = SETTINGS.get("maintenance", False)

# ----------------- Проверка подписки -----------------
def require_subscription(func):
    async def wrapper(message: types.Message, *args, **kwargs):
        user_id = message.from_user.id
        if not await check_subscription(user_id):
            keyboard = InlineKeyboardMarkup(row_width=1)
            keyboard.add(
                InlineKeyboardButton("🔔 Подписаться на канал", url=f"https://t.me/{CHANNEL_USERNAME}"),
                InlineKeyboardButton("✅ Проверить подписку", callback_data="check_subscription")
            )
            await message.reply(
                "👋 **Привет!** Чтобы использовать бота, подпишитесь на наш канал!\n"
                "После подписки нажмите кнопку **'Проверить подписку'** ⬇️",
                reply_markup=keyboard,
                parse_mode=ParseMode.MARKDOWN
            )
            return
        return await func(message, *args, **kwargs)
    return wrapper
@dp.errors_handler()  # будет ловить все необработанные исключения
async def all_errors_handler(update: types.Update, exception: Exception):
    # Если это наше «безопасное» исключение — просто пропускаем
    if isinstance(exception, MessageNotModified):
        return True

    # Логируем всё остальное
    logger.exception("Произошла ошибка: %s, сообщите администратору", exception)

    # Можно уведомить админа:
    # await bot.send_message(ADMIN_ID, f"Ошибка: {exception}")

    # Говорим aiogram, что мы обработали ошибку
    return True
@dp.callback_query_handler(lambda c: c.data == "check_subscription")
async def check_subscription_callback(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    if await check_subscription(user_id):
        await bot.answer_callback_query(callback_query.id, "✅ Вы подписаны!", show_alert=True)
        await bot.send_message(user_id, "🎉 Спасибо за подписку! Теперь вы можете пользоваться ботом.")
    else:
        await bot.answer_callback_query(callback_query.id, "❌ Вы не подписаны! Пожалуйста, подпишитесь и попробуйте снова.", show_alert=True)

async def check_subscription(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(f'@{CHANNEL_USERNAME}', user_id)
        return member.status in ['member', 'administrator', 'creator']
    except Exception:
        return False

def is_admin(user_id: int) -> bool:
    uid = str(user_id)
    # Возвращаем значение ключа "admin", если ключа нет – по умолчанию False
    return users.get(uid, {}).get("admin", False)
    
async def show_sticker(chat_id: int, sticker_id: str):
    try:
        return await bot.send_sticker(chat_id, sticker_id)
    except Exception as e:
        logger.warning(f"Cannot send sticker {sticker_id}: {e}")
        return None

async def delete_message_safe(chat_id: int, message_id: int):
    try:
        await bot.delete_message(chat_id, message_id)
    except Exception:
        pass
# ----------------- Логирование чата -----------------
def save_chat_log(user_id, message, response=None):
    try:
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with open(f'{LOG_DIR}/{user_id}_USER.txt', 'a', encoding='utf-8') as file:
            file.write(f"[{timestamp}] {message.from_user.username} ({user_id}): {message.text}\n")
            if response:
                file.write(f"[{timestamp}] Bot: {response}\n")
    except Exception as e:
        logger.error(f"Ошибка при сохранении лога: {e}")

def read_chat_log(user_id, max_messages=50):
    try:
        with open(f'{LOG_DIR}/{user_id}_USER.txt', 'r', encoding='utf-8') as file:
            lines = file.readlines()
        context = []
        for line in lines[-max_messages:]:
            if ': ' in line:
                parts = line.strip().split(' ', 2)
                if len(parts) == 3:
                    _, user_info, content = parts
                    if user_info.endswith(f"({user_id}):"):
                        context.append({"role": "user", "content": content})
                    elif user_info == "Bot:":
                        context.append({"role": "assistant", "content": content})
        return context
    except FileNotFoundError:
        return []
@dp.callback_query_handler(lambda c: c.data == "open_chats")
async def open_chats_menu_callback(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    if uid not in users:
        await callback_query.answer("Сначала пройдите регистрацию.", show_alert=True)
        return

    kb = build_chats_kb(uid, include_delete=False)
    try:
        # редактируем текущее сообщение, если возможно
        await bot.edit_message_text(
            "💬 Чаты — здесь вы можете создать отдельные чаты для общения с ИИ.\n\n"
            "Нажмите «Создать чат», чтобы начать. Чтобы удалить чат — нажмите «Удалить чат» ниже.",
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id,
            reply_markup=kb
        )
    except Exception:
        # если не получилось — отправим новое сообщение
        await bot.send_message(callback_query.message.chat.id,
                               "💬 Чаты — здесь вы можете создать отдельные чаты для общения с ИИ.\n\n"
                               "Нажмите «Создать чат», чтобы начать. Чтобы удалить чат — нажмите «Удалить чат» ниже.",
                               reply_markup=kb)
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "delete_chat")
async def delete_chat_start(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    if uid not in users:
        await callback_query.answer("Сначала пройдите регистрацию.", show_alert=True)
        return

    kb = build_chats_kb(uid, include_delete=True)
    try:
        await bot.edit_message_text(
            "🗑️ Выберите чат для удаления. Будет предложено подтвердить действие.",
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id,
            reply_markup=kb
        )
    except Exception:
        await bot.send_message(callback_query.message.chat.id,
                               "🗑️ Выберите чат для удаления. Будет предложено подтвердить действие.",
                               reply_markup=kb)
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data and c.data.startswith("confirm_delete_chat:"))
async def confirm_delete_chat(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    chat_id = callback_query.data.split("confirm_delete_chat:")[1]

    user_chats = users.get(uid, {}).get("chats", {})
    if chat_id not in user_chats:
        await callback_query.answer("Чат не найден или уже удалён.", show_alert=True)
        return

    # Удаляем чат
    chat_name = user_chats[chat_id].get("name", "Без имени")
    try:
        del users[uid]["chats"][chat_id]
    except Exception:
        users[uid]["chats"].pop(chat_id, None)

    # Если пользователь находился в этом чате — снимаем current_chat
    if users.get(uid, {}).get("current_chat") == chat_id:
        users[uid]["current_chat"] = None

    save_users(users)

    # Ответ пользователю и обновление меню
    kb = build_chats_kb(uid, include_delete=False)
    try:
        await bot.edit_message_text(
            f"✅ Чат «{chat_name}» удалён.",
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id,
            reply_markup=kb
        )
    except Exception:
        await bot.send_message(callback_query.message.chat.id, f"✅ Чат «{chat_name}» удалён.", reply_markup=kb)

    await callback_query.answer(f"Чат «{chat_name}» удалён.")


# Резервный noop (ничего не делать) — уже встречался в твоём коде, но добавлю на всякий случай
@dp.callback_query_handler(lambda c: c.data == "noop")
async def noop_handler(callback_query: types.CallbackQuery):
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "create_chat")
async def create_chat_start(callback_query: types.CallbackQuery):
    await send_prompt(callback_query.from_user.id, "✍️ Введите название для нового чата:")
    await ChatStates.waiting_for_chat_name.set()
    await callback_query.answer()
@dp.message_handler(state=ChatStates.waiting_for_chat_name, content_types=types.ContentTypes.TEXT)
async def create_chat_finish(message: types.Message, state: FSMContext):
    uid = str(message.from_user.id)
    name = message.text.strip()
    if not name:
        await message.reply("Название не может быть пустым. Введите название:")
        return

    chat_id = str(uuid4())
    users.setdefault(uid, {})
    users[uid].setdefault("chats", {})
    users[uid]["chats"][chat_id] = {
        "name": name,
        "history": []  # история сообщений формата [{"from":"user"/"bot","text": "...", "ts": "..."}]
    }
    save_users(users)

    # Отправляем кнопку с новым чатом (чтобы пользователь мог сразу нажать)
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(name, callback_data=f"open_chat:{chat_id}"))
    kb.add(InlineKeyboardButton("🔙 Назад", callback_data="open_chats"))

    await message.reply(f"✅ Чат «{name}» создан.", reply_markup=kb)
    await state.finish()
@dp.callback_query_handler(lambda c: c.data and c.data.startswith("open_chat:"))
async def open_chat(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    chat_id = callback_query.data.split("open_chat:")[1]
    if uid not in users or chat_id not in users[uid].get("chats", {}):
        await callback_query.answer("Чат не найден.", show_alert=True)
        return

    # Помечаем, что пользователь сейчас в этом чате
    users[uid]["current_chat"] = chat_id
    save_users(users)

    # Отправляем приветствие и кнопку "Назад"
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("🔙 Назад", callback_data="leave_chat"))

    await bot.edit_message_text(
        f"💬 Вы в чате: <b>{users[uid]['chats'][chat_id]['name']}</b>\n\n"
        "Здравствуйте! Чем я могу вам помочь?",
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )
    # Запись приветствия в историю чата
    users[uid]["chats"][chat_id].setdefault("history", []).append({
        "from": "bot",
        "text": "Здравствуйте! Чем я могу вам помочь?",
        "ts": datetime.now().isoformat()
    })
    save_users(users)
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "leave_chat")
async def leave_chat(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    if uid in users and users[uid].get("current_chat"):
        users[uid]["current_chat"] = None
        save_users(users)

    # Вернуть пользователя в основное меню профиля (или в список чатов)
    # Здесь используем уже имеющийся в проекте callback 'back_to_profile'
    await callback_query.answer()
    # Если у тебя есть функция, показывающая профиль — можно вызвать её. Иначе просто отправим главное меню:
    main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
    main_menu.add(KeyboardButton("👤 Профиль"))
    main_menu.add(KeyboardButton("💬 Чаты"))
    if is_admin(callback_query.from_user.id):
        main_menu.add(KeyboardButton("🛡️ Админ панель"))
    await bot.send_message(callback_query.from_user.id, "Вы вышли из чата.", reply_markup=main_menu)
    # удаляем (или обновляем) сообщение с кнопками
    try:
        await bot.delete_message(callback_query.message.chat.id, callback_query.message.message_id)
    except Exception:
        pass

# Обработчик для кнопки "🛡️ Админ панель" (reply‑клавиатура)
@dp.message_handler(lambda message: message.text == "🛡️ Админ панель", chat_type=types.ChatType.PRIVATE)
async def admin_panel_command(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.reply("🚫 У вас нет прав администратора.")
        return
    await bot.send_sticker(message.chat.id, SETTINGS["sticker_profile"])
    await show_admin_panel(message.chat.id)
@dp.message_handler(lambda message: message.chat.type != types.ChatType.PRIVATE)
async def group_block_message(message: types.Message):
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("🤖 Перейти к Шмыгзе", url="https://t.me/Shmygza_bot")
    )
    await message.reply(
        "⚠️ К сожалению, Шмыгза не работает в группах.\nПожалуйста, перейдите в личные сообщения 👇",
        reply_markup=kb
    )

@dp.callback_query_handler(lambda c: c.data == "admin_panel_command")
async def admin_panel_command_handler(callback_query: types.CallbackQuery):
    await show_admin_panel(callback_query.message.chat.id)
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "change_text_model")
async def change_text_model_callback(callback_query: types.CallbackQuery):
    import g4f
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    from g4f.client import Client

    chat_id = callback_query.message.chat.id
    await callback_query.answer()

    excluded = [
        'sdxl-turbo', 'sd-3.5', 'flux', 'flux-pro',
        'flux-dev', 'flux-schnell', 'dall-e-3',
        'midjourney', 'gpt-image'
    ]

    # список моделей
    text_models = sorted({
        getattr(getattr(g4f.models, attr), 'name', None)
        for attr in dir(g4f.models)
        if getattr(getattr(g4f.models, attr), 'name', None)
        and getattr(getattr(g4f.models, attr), 'name', None) not in excluded
    })

    # клавиатура с базовыми кнопками
    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(InlineKeyboardButton("✍️ Ввести вручную", callback_data="admin:enter_text_model"))
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings_models"))

    msg = await callback_query.message.answer(
        "📝 Выберите модель для текстовой генерации:",
        reply_markup=keyboard
    )

    client = Client()

    def ping_model_sync(model: str) -> tuple[str, bool]:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "ping"}],
                provider_kwargs={
                    "browser_executable_path": "/home/container/.local/share/pyppeteer/local-chromium/575458/chrome-linux/chrome"
                }
            )
            return model, bool(response and getattr(response, "choices", None))
        except Exception as e:
            print(f"[ping_model_sync] {model} error={e}")
            return model, False

    async def supervisor():
        print(f"[supervisor] старт проверки {len(text_models)} моделей")
        working = []
        try:
            for coro in asyncio.as_completed([asyncio.to_thread(ping_model_sync, m) for m in text_models]):
                model, ok = await coro
                print(f"[supervisor] проверено: {model} -> {ok}")
                if ok:
                    working.append(model)
                    keyboard.inline_keyboard.insert(
                        0, [InlineKeyboardButton(model, callback_data=f"admin:set_text_model:{model}")]
                    )
                    await msg.edit_reply_markup(reply_markup=keyboard)

            await callback_query.message.answer(f"✅ Проверка моделей завершена! Рабочих: {len(working)}")
        finally:
            try:
                await client.aclose()
            except:
                pass
            checking_tasks.pop(chat_id, None)

    # если у чата уже идёт проверка — отменяем её
    old = checking_tasks.get(chat_id)
    if old and not old.done():
        old.cancel()

    task = asyncio.create_task(supervisor())
    checking_tasks[chat_id] = task

# обработчик выбора модели (останавливает проверку)
# Заменить ВСЕ существующие обработчики admin:set_text_model: этим единственным обработчиком
@dp.callback_query_handler(lambda c: c.data and c.data.startswith("admin:set_text_model:"))
async def set_text_model_callback(callback_query: types.CallbackQuery):
    import g4f
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    global SETTINGS, TEXT_MODEL, users

    await callback_query.answer()  # убирать "часики" в Telegram

    uid = str(callback_query.from_user.id)
    model = callback_query.data.split("admin:set_text_model:")[1]

    # Список недопустимых/картинокых моделей (как у тебя в коде)
    excluded = ['sdxl-turbo','sd-3.5','flux','flux-pro','flux-dev','flux-schnell','dall-e-3','midjourney','gpt-image']

    # Формируем список доступных текстовых моделей из g4f
    try:
        text_models = sorted({
            getattr(getattr(g4f.models, attr), 'name', None)
            for attr in dir(g4f.models)
            if getattr(getattr(g4f.models, attr), 'name', None)
            and getattr(getattr(g4f.models, attr), 'name', None) not in excluded
        })
    except Exception as e:
        # если по какой-то причине g4f не доступен — логируем и считаем модель недоступной
        print(f"[set_text_model] error listing g4f models: {e}")
        text_models = []

    if model not in text_models:
        # если модель отсутствует в списке — предупреждаем (пользователь мог выбрать из устаревших кнопок)
        await callback_query.answer("❌ Модель не найдена или недоступна.", show_alert=True)
        return

    # Обновляем память и сохраняем в SETTINGS.json через save_settings
    try:
        TEXT_MODEL = model
        SETTINGS["text_model"] = model
        save_settings(SETTINGS)      # функция есть в коде — она пишет SETTINGS_FILE
        print(f"[set_text_model] saved SETTINGS.json text_model={model}")
    except Exception as e:
        print(f"[set_text_model] error saving SETTINGS: {e}")
        await callback_query.answer("❌ Ошибка при сохранении настроек (см. лог).", show_alert=True)
        return

    # Опционально: сохранить персональную модель для пользователя, если структура users есть
    try:
        if uid in users:
            users[uid]["text_model"] = model
            save_users(users)
    except Exception as e:
        print(f"[set_text_model] warning: cannot save users: {e}")

    # Подтверждаем пользователю
    await bot.send_message(callback_query.message.chat.id, f"✅ Модель изменена и сохранена: <b>{model}</b>", parse_mode=ParseMode.HTML)

    # Перерисовываем меню настроек (используем тот же текст, что в admin_bot_settings_models)
    try:
        current_text_model = SETTINGS.get("text_model", TEXT_MODEL)
        current_image_model = SETTINGS.get("image_model", IMAGE_MODEL)
        kb = InlineKeyboardMarkup(row_width=1)
        kb.add(
            InlineKeyboardButton("🔍 Проверить модели", callback_data="admin:check_models"),
            InlineKeyboardButton("📝 Смена текстовой модели", callback_data="change_text_model"),
            InlineKeyboardButton("🖼 Смена модели изображений", callback_data="admin:change_image_model"),
            InlineKeyboardButton("🔑 Редактировать Video API ключ", callback_data="admin:edit_video_api_key"),
            InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings"),
        )
        await bot.edit_message_text(
            text=(
                "⚙️ Настройки моделей:\n\n"
                f"Текущая текстовая модель: <b>{current_text_model}</b>\n"
                f"Текущая модель изображений: <b>{current_image_model}</b>\n\n"
                "Выберите действие:"
            ),
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id,
            parse_mode="HTML",
            reply_markup=kb
        )
    except MessageNotModified:
        pass
    except Exception as e:
        print(f"[set_text_model] error editing settings menu: {e}")

# 🔹 Обработка кнопки "Ввести вручную"
@dp.callback_query_handler(lambda c: c.data == "admin:enter_text_model")
async def admin_enter_text_model(callback_query: types.CallbackQuery, state: FSMContext):
    await callback_query.answer()
    await bot.send_message(callback_query.message.chat.id, "✍️ Введите название модели вручную:")
    await state.set_state("waiting_for_model_name")


# 🔹 Обработка ручного ввода модели
@dp.message_handler(state="waiting_for_model_name")
async def process_manual_model_name(message: types.Message, state: FSMContext):
    model_name = message.text.strip()

    # Сохраняем модель в settings.json
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            settings = json.load(f)
    else:
        settings = {}

    settings["text_model"] = model_name

    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=4)

    # Отправляем сообщение
    keyboard = InlineKeyboardMarkup()
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings"))

    await message.answer(
        f"✅ Модель установлена: <b>{model_name}</b>",
        reply_markup=keyboard,
        parse_mode="HTML"
    )

    # Завершаем FSM
    await state.finish()
@dp.callback_query_handler(lambda c: c.data and c.data.startswith("admin:toggle_maintenance:"))
async def admin_toggle_maintenance(callback_query: types.CallbackQuery):
    action = callback_query.data.split(":")[-1]  # "on" или "off"
    new_status = True if action == "on" else False
    SETTINGS["maintenance"] = new_status

    # ❗ Передаём SETTINGS в save_settings
    save_settings(SETTINGS)

    await callback_query.answer(f"Техработы {'включены' if new_status else 'выключены'}!")
    await admin_maintenance_menu(callback_query)
@dp.callback_query_handler(lambda c: c.data == "admin:stats")
async def admin_stats_menu(callback_query: types.CallbackQuery):
    total_users = len(users)
    total_admins = sum(1 for u in users.values() if u.get("admin"))
    total_banned = sum(1 for u in users.values() if u.get("banned"))

    total_text = sum(u.get("text_count", 0) for u in users.values())
    total_voice = sum(u.get("voice_count", 0) for u in users.values())
    total_images = sum(u.get("image_count", 0) for u in users.values())

    text = (
        "<b>📊 Общая статистика бота</b>\n\n"
        f"👥 Пользователей: <code>{total_users}</code>\n"
        f"🛡️ Администраторов: <code>{total_admins}</code>\n"
        f"🚫 Забанено: <code>{total_banned}</code>\n\n"
        f"📝 Текстовых запросов: <code>{total_text}</code>\n"
        f"🎤 Голосовых запросов: <code>{total_voice}</code>\n"
        f"🖼 Генераций изображений: <code>{total_images}</code>"
    )

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("🔙 Назад", callback_data="system_ops"))

    await bot.edit_message_text(
        text=text,
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "tech_support")
async def tech_support_user(callback_query: types.CallbackQuery):
    await send_prompt(callback_query.from_user.id, "👩‍💻 Опишите вашу проблему или вопрос:")
    await TechSupportStates.waiting_for_user_request.set()
    await callback_query.answer()
@dp.message_handler(state=TechSupportStates.waiting_for_user_request, content_types=types.ContentTypes.TEXT)
async def process_user_support_request(message: types.Message, state: FSMContext):
    uid = str(message.from_user.id)
    request_text = message.text.strip()

    support_requests[uid] = {
        "text": request_text,
        "time": datetime.now()
    }

    await message.reply("✅ Ваш запрос отправлен в техподдержку. Ожидайте ответа.")
    await state.finish()

    # 📣 Рассылаем уведомление всем админам
    user_name = message.from_user.full_name
    username = f"@{message.from_user.username}" if message.from_user.username else ""
    admin_alert = (
        f"👩‍💻 Новый запрос в техподдержку\n\n"
        f"👤 Пользователь: {user_name} {username}\n"
        f"🆔 ID: {uid}\n"
        f"🕒 Время: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"📨 Сообщение:\n{request_text}\n\n"
        f"ℹ️ Открой админ-панель > 👩‍💻 Тех поддержка, чтобы ответить."
    )

    # Получаем список админов из users.json
    admin_ids = [int(admin_uid) for admin_uid, u in users.items() if u.get("admin")]
    
    for admin_id in admin_ids:
        try:
            await bot.send_message(admin_id, admin_alert)
        except Exception as e:
            print(f"❌ Не удалось отправить админу {admin_id}: {e}")
@dp.callback_query_handler(lambda c: c.data == "admin:tech_support_list")
async def admin_tech_support_list(callback_query: types.CallbackQuery):
    kb = InlineKeyboardMarkup(row_width=1)
    # Для каждого запроса — кнопка с именем и временем
    for uid, req in support_requests.items():
        time_str = req["time"].strftime("%Y-%m-%d %H:%M")
        name = users.get(uid, {}).get("name", uid)
        kb.add(InlineKeyboardButton(f"{name} ({time_str})", callback_data=f"admin:tech_support:{uid}"))
    kb.add(InlineKeyboardButton("🔙 Назад", callback_data="admin_panel_command"))
    await bot.edit_message_text("Список запросов техподдержки:", chat_id=callback_query.message.chat.id,
                                message_id=callback_query.message.message_id,
                                reply_markup=kb)
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data.startswith("admin:tech_support:"))
async def admin_show_support_request(callback_query: types.CallbackQuery, state: FSMContext):
    uid = callback_query.data.split(":")[-1]
    req = support_requests.get(uid)
    if not req:
        await callback_query.answer("Запрос не найден.", show_alert=True)
        return
    await state.update_data(support_user=uid)
    kb = InlineKeyboardMarkup().add(InlineKeyboardButton("❌ Отмена", callback_data="admin:tech_support_cancel"))
    text = f"📨 Запрос от {users.get(uid, {}).get('name', uid)}:\n\n{req['text']}"
    await bot.edit_message_text(text, chat_id=callback_query.message.chat.id,
                                message_id=callback_query.message.message_id,
                                reply_markup=kb)
    await TechSupportStates.waiting_for_admin_reply.set()
    await callback_query.answer()
@dp.message_handler(state=TechSupportStates.waiting_for_admin_reply, content_types=types.ContentTypes.TEXT)
async def process_admin_support_reply(message: types.Message, state: FSMContext):
    data = await state.get_data()
    uid = data.get("support_user")
    # Сохраняем, кто отвечает, чтобы обрабатывать обратный reply
    support_admin_context[uid] = message.from_user.id
    # Отправляем пользователю
    await bot.send_message(int(uid), f"📨 Ответ техподдержки:\n\n{message.text}")
    await message.reply("✅ Ответ отправлен пользователю.")
    # После ответа удаляем из очереди, если нужно
    support_requests.pop(uid, None)
    await state.finish()

@dp.callback_query_handler(lambda c: c.data.startswith("admin:set_think_model:"))
async def set_think_model_callback(callback_query: types.CallbackQuery):
    global THINK_MODEL, SETTINGS
    model = callback_query.data.split("admin:set_think_model:")[1]
    THINK_MODEL = model
    SETTINGS["think_model"] = model
    save_settings(SETTINGS)
    await callback_query.answer(f"✅ Модель размышления изменена на {model}", show_alert=True)
    # вернёмся в меню
    await admin_bot_settings(callback_query)
@dp.callback_query_handler(lambda c: c.data.startswith("admin:send_message:"))
async def admin_send_message(callback_query: types.CallbackQuery, state: FSMContext):
    target_uid = callback_query.data.split(":")[-1]
    await state.update_data(send_to_uid=target_uid)
    await send_prompt(callback_query.from_user.id, "Введите текст личного сообщения пользователю:")
    await AdminSend.waiting_for_text.set()
    await callback_query.answer()

@dp.message_handler(state=AdminSend.waiting_for_text, content_types=types.ContentTypes.TEXT)
async def process_admin_send_message(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_uid = data.get("send_to_uid")
    try:
        await bot.send_message(int(target_uid), f"📨 Личное сообщение от администратора:\n\n{message.text}")
        await message.reply("✅ Сообщение отправлено пользователю.")
    except Exception as e:
        await message.reply(f"❌ Не удалось отправить сообщение: {e}")
    await state.finish()
@dp.callback_query_handler(lambda c: c.data == "admin:change_image_model")
async def change_image_model_callback(callback_query: types.CallbackQuery):
    excluded = ['sdxl-turbo', 'sd-3.5', 'flux', 'flux-pro', 'flux-dev', 
                'flux-schnell', 'dall-e-3', 'midjourney', 'gpt-image']
    image_models = []
    # Если в коде были заранее заданные модели (например, в config), их тоже можно добавить:
    try:
        from config import IMAGE_MODELS as base_images
    except ImportError:
        base_images = []
    for m in base_images:
        image_models.append(m)
    # Добавляем модели из g4f (если они есть и являются изображениями)
    for attr in dir(g4f.models):
        model_obj = getattr(g4f.models, attr)
        model_name = getattr(model_obj, 'name', None)
        if model_name and model_name in excluded:
            image_models.append(model_name)
    # Обязательно добавляем названия из excluded даже если их нет в g4f.models
    for m in excluded:
        if m not in image_models:
            image_models.append(m)
    image_models = sorted(set(image_models))

    keyboard = InlineKeyboardMarkup(row_width=2)
    for model in image_models:
        keyboard.add(InlineKeyboardButton(model, callback_data=f"admin:set_image_model:{model}"))
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings_models"))

    await bot.edit_message_text(
        "🖼 Выберите модель для генерации изображений:",
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=keyboard
    )
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("admin:set_image_model:"))
async def set_image_model_callback(callback_query: types.CallbackQuery):
    excluded = ['sdxl-turbo', 'sd-3.5', 'flux', 'flux-pro', 'flux-dev', 
                'flux-schnell', 'dall-e-3', 'midjourney' 'gpt-image']
    image_models = []
    try:
        from config import IMAGE_MODELS as base_images
    except ImportError:
        base_images = []
    for m in base_images:
        image_models.append(m)
    for attr in dir(g4f.models):
        model_obj = getattr(g4f.models, attr)
        model_name = getattr(model_obj, 'name', None)
        if model_name and model_name in excluded:
            image_models.append(model_name)
    for m in excluded:
        if m not in image_models:
            image_models.append(m)
    image_models = sorted(set(image_models))

    global IMAGE_MODEL, SETTINGS
    model = callback_query.data.split("admin:set_image_model:")[1]

    if model in image_models:
        IMAGE_MODEL = model
        SETTINGS["image_model"] = model
        save_settings(SETTINGS)
        await callback_query.answer()
        await bot.send_message(callback_query.message.chat.id, f"✅ Модель изображений изменена на {model}")
    else:
        await callback_query.answer()
        await bot.send_message(callback_query.message.chat.id, "❌ Модель не найдена.")

    keyboard = InlineKeyboardMarkup()
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings"))
    await bot.edit_message_text(
        f"⚙️ Настройки бота:\n\nТекущая модель изображений: **{IMAGE_MODEL}**",
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=keyboard
    )

@dp.callback_query_handler(lambda c: c.data.startswith("admin:user_stats:"))
async def admin_user_stats_handler(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    user = users.get(target_uid)
    if not user:
        await callback_query.answer("Пользователь не найден.", show_alert=True)
        return

    # Собираем данные пользователя
    reg_date = user.get("reg_date", "неизвестно")
    text_count = user.get("text_count", 0)
    voice_count = user.get("voice_count", 0)
    image_count = user.get("image_count", 0)
    admin_status = "✅ Да" if user.get("admin", False) else "❌ Нет"
    banned_status = "🔒 Да" if user.get("banned", False) else "🔓 Нет"

    personality_text = user.get("personality_text", "— не задано —")
    personality_image = user.get("personality_image", "— не задано —")
    personality_voice = user.get("personality_voice", "— не задано —")

    # Экранируем HTML-сущности
    from html import escape
    name_html = escape(user.get("name", "Не указано"))
    reg_date_html = escape(reg_date)
    personality_text_html = escape(personality_text)
    personality_image_html = escape(personality_image)
    personality_voice_html = escape(personality_voice)

    # Собираем части сообщения
    parts = []
    parts.append(
        "📊 <b>Статистика пользователя</b>\n"
        f"👤 <b>Имя</b>: <code>{name_html}</code>\n"
        f"🆔 <b>ID</b>: <code>{target_uid}</code>\n"
        f"📅 <b>Дата регистрации</b>: <code>{reg_date_html}</code>"
    )
    parts.append(
        "📝 <b>Запросы</b>:\n"
        f"• Текст: <code>{text_count}</code>\n"
        f"• Голос: <code>{voice_count}</code>\n"
        f"• Изображения: <code>{image_count}</code>"
    )
    parts.append(
        "⚙️ <b>Статус</b>:\n"
        f"• Админ: {admin_status}\n"
        f"• Забанен: {banned_status}"
    )
    parts.append(f"<b>💬 Характер для текста</b>:\n<pre>{personality_text_html}</pre>")
    parts.append(f"<b>🎨 Характер для изображений</b>:\n<pre>{personality_image_html}</pre>")
    parts.append(f"<b>🎤 Характер для голосовой генерации</b>:\n<pre>{personality_voice_html}</pre>")

    # Функция для разбивки на куски по лимиту
    def split_parts(parts_list, limit=4000):
        chunks = []
        current = ""
        for part in parts_list:
            segment = part + "\n\n"
            if len(current) + len(segment) > limit:
                chunks.append(current.strip())
                current = segment
            else:
                current += segment
        if current:
            chunks.append(current.strip())
        return chunks

    message_chunks = split_parts(parts)

    # Клавиатура
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("✏️ Изменить", callback_data=f"admin:edit_stats_menu:{target_uid}"))
    kb.add(InlineKeyboardButton("📨 Отправить сообщение", callback_data=f"admin:send_message:{target_uid}"))
    kb.add(InlineKeyboardButton("📜 Просмотр логов", callback_data=f"admin:user_logs:{target_uid}"))
    kb.add(InlineKeyboardButton("🔙 Назад", callback_data=f"admin:user_details:{target_uid}"))

    # Отправляем первый кусок через edit_message_text с клавиатурой
    await bot.edit_message_text(
        message_chunks[0],
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )
    # Отправляем остальные куски как отдельные сообщения
    for chunk in message_chunks[1:]:
        await bot.send_message(
            callback_query.message.chat.id,
            chunk,
            parse_mode=ParseMode.HTML
        )

    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("admin:user_logs:"))
async def admin_user_logs_handler(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    keyboard = InlineKeyboardMarkup(row_width=2)
    # Кнопка "За все время"
    keyboard.add(InlineKeyboardButton("За все время", callback_data=f"admin:logs:all:{target_uid}"))
    
    # Кнопки для предыдущих 5 дней.
    today = datetime.now()
    for i in range(1, 8):
        day = today - timedelta(days=i)
        date_str = day.strftime("%Y-%m-%d")
        keyboard.add(InlineKeyboardButton(date_str, callback_data=f"admin:logs:date:{date_str}:{target_uid}"))
    
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data=f"admin:user_stats:{target_uid}"))
    await bot.edit_message_text(
        "Выберите за какой период просмотреть логи:",
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=keyboard
    )
    await callback_query.answer()
    
@dp.callback_query_handler(lambda c: c.data.startswith("admin:logs:"))
async def admin_view_logs_handler(callback_query: types.CallbackQuery):
    data_parts = callback_query.data.split(":")
    # Форматы: "admin:logs:all:{target_uid}" или "admin:logs:date:{date}:{target_uid}"
    mode = data_parts[2]
    target_uid = data_parts[-1]
    log_file = f'{LOG_DIR}/{target_uid}_USER.txt'
    
    if not os.path.exists(log_file):
        await callback_query.answer("Логи отсутствуют.", show_alert=True)
        return

    try:
        with open(log_file, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except Exception as e:
        await callback_query.answer(f"Ошибка чтения логов: {e}", show_alert=True)
        return

    if mode == "all":
        filtered_logs = lines
        title = "Логи за все время"
    else:
        selected_date = data_parts[3]  # формат YYYY-MM-DD
        # Фильтруем строки, где timestamp начинается с выбранной даты (учитывая формат "[YYYY-MM-DD HH:MM:SS]")
        filtered_logs = [line for line in lines if line.startswith(f"[{selected_date}")]
        title = f"Логи за {selected_date}"
    
    if not filtered_logs:
        logs_text = "Записей не найдено."
    else:
        logs_text = "".join(filtered_logs)
    
    # Ограничиваем длину сообщения, если оно слишком длинное.
    if len(logs_text) > 4000:
        logs_text = logs_text[-4000:]
    
    # Формируем клавиатуру с кнопкой "🔙 Назад"
    keyboard = InlineKeyboardMarkup().add(
        InlineKeyboardButton("🔙 Назад", callback_data=f"admin:user_logs:{target_uid}")
    )
    
    await bot.send_message(
        callback_query.from_user.id,
        f"**{title}**\n\n```\n{logs_text}\n```",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=keyboard
    )
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data.startswith("admin:edit_stats_menu:"))
async def admin_edit_stats_menu(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(
        InlineKeyboardButton("📝 Текстовые запросы", callback_data=f"admin:edit_stat:text:{target_uid}"),
        InlineKeyboardButton("🖼 Генерация изображений", callback_data=f"admin:edit_stat:image:{target_uid}"),
        InlineKeyboardButton("🎤 Голосовые сообщения", callback_data=f"admin:edit_stat:voice:{target_uid}"),
        InlineKeyboardButton("🕒 Дата регистрации", callback_data=f"admin:edit_stat:reg:{target_uid}"),
        InlineKeyboardButton("🔙 Назад", callback_data=f"admin:user_stats:{target_uid}")
    )
    await bot.edit_message_text(
        "✏️ Что вы хотите изменить?",
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=keyboard
    )
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data.startswith("admin:edit_stat:"))
async def admin_stat_choice(callback_query: types.CallbackQuery, state: FSMContext):
    parts = callback_query.data.split(":")
    stat_type = parts[2]
    uid = parts[3]
    keyboard = InlineKeyboardMarkup()
    keyboard.add(InlineKeyboardButton("❌ Отменить", callback_data="cancel_edit"))
    await state.update_data(target_uid=uid, stat_type=stat_type)

    prompts = {
        "text": "Введите новое количество текстовых запросов:",
        "image": "Введите новое количество генераций изображений:",
        "voice": "Введите новое количество голосовых сообщений:",
        "reg": "Введите новую дату регистрации (в формате YYYY-MM-DD HH:MM:SS):"
    }
    await send_prompt(callback_query.from_user.id, prompts.get(stat_type, "Что-то пошло не так"))
    await EditProfile.waiting_for_stat_change.set()

@dp.message_handler(state=EditProfile.waiting_for_stat_change, content_types=types.ContentTypes.TEXT)
async def process_stat_change(message: types.Message, state: FSMContext):
    data = await state.get_data()
    uid = data["target_uid"]
    field = data["stat_type"]
    value = message.text.strip()

    try:
        if field == "reg":
            dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
            users[uid]["reg_date"] = dt.isoformat()
        else:
            num = int(value)
            if field == "text":
                users[uid]["text_count"] = num
            elif field == "image":
                users[uid]["image_count"] = num
            elif field == "voice":
                users[uid]["voice_count"] = num
        save_users(users)
        await message.reply("✅ Данные успешно обновлены.")
    except Exception as e:
        await message.reply(f"❌ Ошибка: {e}")
    await state.finish()

# Пример обработчика возвращения в профиль (для кнопки "🔙 Назад" в админ-панели)
@dp.callback_query_handler(lambda c: c.data == "exit_admin")
async def exit_admin_panel(callback_query: types.CallbackQuery, state: FSMContext):
    try:
        await bot.delete_message(
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id
        )
    except Exception as e:
        logger.error(f"Ошибка при удалении сообщения при выходе из админ панели: {e}")

    # Получаем UID и имя пользователя
    uid = str(callback_query.from_user.id)
    name = users.get(uid, {}).get("name", "Пользователь")

    # Сообщение о выходе из админ-панели
    await bot.send_message(
        callback_query.from_user.id,
        f"🛡️ {name}, ваша сессия администратора завершена.\n\n"
        "Спасибо за проделанную работу! Вы успешно возвращены в обычный режим бота. 🤖"
    )
    uid = str(message.from_user.id)
    if uid in users:
        users[uid]["current_chat"] = None
    # Отправляем приветственное меню, как в /start
    if uid in users:
        greeting_text = (
            f"🎉 Приветствую тебя, {name}!\n\n"
            "Я — Шмыгза, твой личный помощник.\n\n"
            "🛠️ Со мной ты можешь делать всё, что захочешь:\n"
            "💬 Пиши сообщения, отправляй голосовые сообщения, создавай изображения, и генерируй видео.\n\n"
        )
        main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
        main_menu.add(KeyboardButton("👤 Профиль"))
        main_menu.add(KeyboardButton("💬 Чаты"))
        if is_admin(callback_query.from_user.id):
            main_menu.add(KeyboardButton("🛡️ Админ панель"))
        await bot.send_sticker(callback_query.message.chat.id, SETTINGS["sticker_welcome"])
        await bot.send_message(callback_query.from_user.id, greeting_text, reply_markup=main_menu)

    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "exit_menu")
async def exit_profile_panel(callback_query: types.CallbackQuery, state: FSMContext):
    try:
        await bot.delete_message(
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id
        )
    except Exception as e:
        logger.error(f"Ошибка при удалении сообщения при выходе из админ панели: {e}")

    # Получаем UID и имя пользователя
    uid = str(callback_query.from_user.id)
    name = users.get(uid, {}).get("name", "Пользователь")
    uid = str(message.from_user.id)
    if uid in users:
        users[uid]["current_chat"] = None
    # Отправляем приветственное меню, как в /start
    if uid in users:
        greeting_text = (
            f"🎉 Приветствую тебя, {name}!\n\n"
            "Я — Шмыгза, твой личный помощник.\n\n"
            "🛠️ Со мной ты можешь делать всё, что захочешь:\n"
            "💬 Пиши сообщения, отправляй голосовые сообщения, создавай изображения, и генерируй видео.\n\n"
        )
        main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
        main_menu.add(KeyboardButton("👤 Профиль"))
        main_menu.add(KeyboardButton("💬 Чаты"))
        if is_admin(callback_query.from_user.id):
            main_menu.add(KeyboardButton("🛡️ Админ панель"))
        await bot.send_sticker(callback_query.message.chat.id, SETTINGS["sticker_welcome"])
        await bot.send_message(callback_query.from_user.id, greeting_text, reply_markup=main_menu)
        

    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "admin:user_list")
async def admin_user_list_handler(callback_query: types.CallbackQuery):
    if not is_admin(callback_query.from_user.id):
        await callback_query.answer("Нет доступа.", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(row_width=1)
    if not users:
        keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin_panel_command"))
        await bot.edit_message_text(
            "Список пользователей пуст.",
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id,
            reply_markup=keyboard
        )
        return
    # Для каждого пользователя формируем кнопку, передавая идентификатор
    for uid, user_data in users.items():
        btn_text = f"{user_data.get('name', 'NoName')} ({uid})"
        keyboard.add(InlineKeyboardButton(btn_text, callback_data=f"admin:user_details:{uid}"))
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin_panel_command"))
    await bot.edit_message_text(
        "Список пользователей:",
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=keyboard
    )
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("admin:user_details:"))
async def admin_user_details_handler(callback_query: types.CallbackQuery):
    data_parts = callback_query.data.split(":")
    if len(data_parts) < 3:
        await callback_query.answer("Ошибка данных.", show_alert=True)
        return
    target_uid = data_parts[2]
    target_user = users.get(target_uid)
    if not target_user:
        await callback_query.answer("Пользователь не найден.", show_alert=True)
        return

    text = f"Редактирование профиля пользователя: {target_user.get('name', 'NoName')} ({target_uid})"
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(InlineKeyboardButton("📝 Изменить имя", callback_data=f"admin:edit:name:{target_uid}"))
    keyboard.add(InlineKeyboardButton("💬 Изменить текстовый характер", callback_data=f"admin:edit:text:{target_uid}"))
    keyboard.add(InlineKeyboardButton("🎨 Изменить характер для изображений", callback_data=f"admin:edit:image:{target_uid}"))
    keyboard.add(InlineKeyboardButton("🎤 Изменить голосовой характер", callback_data=f"admin:edit:voice:{target_uid}"))
    keyboard.add(InlineKeyboardButton("🔍 Настройка поиска", callback_data=f"admin:edit:search:{target_uid}"))
    keyboard.add(InlineKeyboardButton("🗑️ Удалить аккаунт", callback_data=f"admin:delete:{target_uid}"))
    # Новая кнопка "Управление правами"
    keyboard.add(InlineKeyboardButton("⚙️ Управление правами", callback_data=f"admin:manage:{target_uid}"))
    keyboard.add(InlineKeyboardButton("📊 Статистика пользователя", callback_data=f"admin:user_stats:{target_uid}"))
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin:user_list"))
    
    await bot.edit_message_text(
        text,
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=keyboard
    )
    await callback_query.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("admin:manage:"))
async def admin_manage_rights(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    user = users.get(target_uid)
    if not user:
         await callback_query.answer("Пользователь не найден", show_alert=True)
         return

    keyboard = InlineKeyboardMarkup(row_width=1)
    # Кнопка для смены статуса бана
    if user.get("banned", False):
         ban_button_text = "Разбанить 🔓"
    else:
         ban_button_text = "Забанить 🔒"
    keyboard.add(InlineKeyboardButton(ban_button_text, callback_data=f"admin:toggle_ban:{target_uid}"))

    # Кнопка для смены админ-прав
    if user.get("admin", False):
         admin_button_text = "Снять админа 🚫"
    else:
         admin_button_text = "Назначить админом ✅"
    keyboard.add(InlineKeyboardButton(admin_button_text, callback_data=f"admin:toggle_admin:{target_uid}"))

    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data=f"admin:user_details:{target_uid}"))
    
    await bot.edit_message_text(
         f"Управление правами пользователя {user.get('name', 'NoName')} ({target_uid})",
         chat_id=callback_query.message.chat.id,
         message_id=callback_query.message.message_id,
         reply_markup=keyboard
    )
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("admin:toggle_ban:"))
async def admin_toggle_ban(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    if target_uid in users:
        current_status = users[target_uid].get("banned", False)
        users[target_uid]["banned"] = not current_status  # переключаем статус
        save_users(users)
        new_status = "заблокирован" if users[target_uid]["banned"] else "разблокирован"
        await callback_query.answer(f"Пользователь {new_status} 👍", show_alert=True)
    else:
        await callback_query.answer("Пользователь не найден", show_alert=True)
    # Обновляем экран управления правами
    await admin_manage_rights(callback_query)


@dp.callback_query_handler(lambda c: c.data.startswith("admin:toggle_admin:"))
async def admin_toggle_admin(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    if target_uid in users:
        current_admin = users[target_uid].get("admin", False)
        users[target_uid]["admin"] = not current_admin  # переключаем статус админа
        save_users(users)
        new_status = "назначен администратором" if users[target_uid]["admin"] else "лишён админ-прав"
        await callback_query.answer(f"Пользователь {new_status} ⚙️", show_alert=True)
    else:
        await callback_query.answer("Пользователь не найден", show_alert=True)
    # Обновляем экран управления правами
    await admin_manage_rights(callback_query)

# ------------------------------------------------------------------------------


@dp.callback_query_handler(lambda c: c.data.startswith("admin:delete:"))
async def admin_delete_handler(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    if target_uid in users:
        del users[target_uid]
        save_users(users)
        await callback_query.answer("Пользователь удалён.", show_alert=True)
    else:
        await callback_query.answer("Пользователь не найден.", show_alert=True)
    # Возвращаем список пользователей после удаления
    await admin_user_list_handler(callback_query)

@dp.callback_query_handler(lambda c: c.data.startswith("admin_edit_"))
async def admin_edit_user(callback_query: types.CallbackQuery):
    if not is_admin(callback_query.from_user.id):
        await callback_query.answer("Нет доступа.", show_alert=True)
        return
    _, _, target_uid = callback_query.data.partition("admin_edit_")
    # Для редактирования можно отправить новое inline меню с кнопками аналогичными основному редактированию
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(InlineKeyboardButton("Изменить имя", callback_data=f"admin_edit_name_{target_uid}"))
    keyboard.add(InlineKeyboardButton("Изменить характер для текста", callback_data=f"admin_edit_text_{target_uid}"))
    keyboard.add(InlineKeyboardButton("Изменить характер для изображений", callback_data=f"admin_edit_image_{target_uid}"))
    keyboard.add(InlineKeyboardButton("Настройка поиска", callback_data=f"admin_edit_search_{target_uid}"))
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="admin_user_list"))
    await bot.edit_message_text(f"Изменение профиля пользователя ({target_uid}):", 
                                chat_id=callback_query.message.chat.id,
                                message_id=callback_query.message.message_id,
                                reply_markup=keyboard)
    await callback_query.answer()

# Далее – обработчики редактирования для каждого пункта (аналогично пользовательским)
@dp.callback_query_handler(lambda c: c.data.startswith("admin:edit:name:"))
async def admin_edit_name_handler(callback_query: types.CallbackQuery, state: FSMContext):
    target_uid = callback_query.data.split(":")[-1]
    await state.update_data(admin_target_uid=target_uid)
    await send_prompt(callback_query.from_user.id, "Введите новое имя для выбранного пользователя:")
    await EditProfile.waiting_for_new_name.set()
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data.startswith("admin:edit:voice:"))
async def admin_edit_voice_personality(callback_query: types.CallbackQuery, state: FSMContext):
    target_uid = callback_query.data.split(":")[-1]
    await state.update_data(admin_target_uid=target_uid)
    await send_prompt(
        callback_query.from_user.id,
        "Введите новый голосовой характер для генерации:"
    )
    await EditProfile.waiting_for_new_voice_personality.set()
    await callback_query.answer()
    
@dp.callback_query_handler(lambda c: c.data.startswith("admin:edit:image:"))
async def admin_edit_image_handler(callback_query: types.CallbackQuery, state: FSMContext):
    target_uid = callback_query.data.split(":")[-1]
    await state.update_data(admin_target_uid=target_uid)
    await send_prompt(callback_query.from_user.id, "Введите новое описание характера для генерации изображений:")
    await EditProfile.waiting_for_new_image_personality.set()
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "admin:bot_settings")
async def admin_bot_settings(callback_query: types.CallbackQuery):
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("📝 Управление моделями", callback_data="admin:bot_settings_models"),
        InlineKeyboardButton("⚙️ Системное управление", callback_data="admin:system_ops"),
        InlineKeyboardButton("✉️ Рассылка сообщений", callback_data="admin:broadcast"),
         InlineKeyboardButton("🔙 Назад", callback_data="admin_panel_command"),
    )
    await bot.edit_message_text(
        text=(
            "⚙️ Главное меню настроек бота:\n\n"
            "Выберите нужный раздел:"
        ),
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=kb
    )
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "admin:system_ops")
async def admin_system_ops(callback_query: types.CallbackQuery):

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("🛠 Техработы", callback_data="admin:bot_maintenance"),
        InlineKeyboardButton("📊 Статистика бота", callback_data="admin:stats"),
        InlineKeyboardButton("🖼 Интерфейс", callback_data="admin:interface"),
        InlineKeyboardButton("🔃 Перезагрузить бота", callback_data="admin:bot_restart"),
        InlineKeyboardButton("📂 FTP Клиент", callback_data="system_ops:files"),
        InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings"),
    )
    await bot.edit_message_text(
        text=(
            f"⚙️ Системное управление\n\n"
            "Выберите действие:"
        ),
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=kb
    )
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "system_ops:editor")
async def system_ops_editor(callback_query: types.CallbackQuery):
    await callback_query.answer()

    keyboard = InlineKeyboardMarkup()
    for fname in EDITABLE_FILES:
        if os.path.exists(fname):
            keyboard.add(InlineKeyboardButton(f"📝 {fname}", callback_data=f"system_ops:edit:{fname}"))

    await callback_query.message.edit_text("Выбери файл для редактирования:", reply_markup=keyboard)
@dp.callback_query_handler(lambda c: c.data.startswith("system_ops:edit:"))
async def system_ops_edit_file(callback_query: types.CallbackQuery, state: FSMContext):
    await callback_query.answer()
    filename = callback_query.data.split(":", 2)[2]

    if not os.path.exists(filename):
        await callback_query.message.answer(f"❌ Файл {filename} не найден.")
        return

    with open(filename, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    preview = content[:3500] + ("..." if len(content) > 3500 else "")
    await callback_query.message.answer(
        f"📝 Содержимое `{filename}`:\n\n<pre>{preview}</pre>\n\nОтправь мне новый файл-документ, чтобы заменить содержимое.",
        parse_mode="HTML"
    )

    await state.update_data(editing_file=filename)
    await state.set_state("awaiting_file_replace")
@dp.message_handler(content_types=types.ContentType.DOCUMENT, state="awaiting_file_replace")
async def handle_file_replace(message: types.Message, state: FSMContext):
    data = await state.get_data()
    filename = data.get("editing_file")

    if not filename:
        await message.answer("⚠️ Ошибка: не выбран файл для редактирования.")
        await state.finish()
        return

    try:
        file = await bot.get_file(message.document.file_id)
        file_path = file.file_path

        # скачиваем как temp
        temp_name = "temp_upload"
        await bot.download_file(file_path, temp_name)

        # заменяем содержимое
        with open(temp_name, "r", encoding="utf-8", errors="ignore") as src:
            new_content = src.read()
        with open(filename, "w", encoding="utf-8") as dst:
            dst.write(new_content)

        os.remove(temp_name)

        await message.answer(f"✅ Файл `{filename}` успешно обновлён содержимым из `{message.document.file_name}`.")
    except Exception as e:
        await message.answer(f"❌ Ошибка при замене файла: {e}")

    await state.finish()
@dp.callback_query_handler(lambda c: c.data == "system_ops:backup")
async def system_ops_backup(callback_query: types.CallbackQuery):
    await callback_query.answer()

    backup_name = "backup.zip"
    with zipfile.ZipFile(backup_name, "w") as zipf:
        try:
            for fname in EDITABLE_FILES:
                if os.path.exists(fname):
                    zipf.write(fname)
        except Exception as e:
            await callback_query.message.answer(f"⚠️ Ошибка при создании бэкапа: {e}")
            return

    try:
        await bot.send_document(callback_query.from_user.id, types.InputFile(backup_name))
        await callback_query.message.answer("✅ Бэкап создан и отправлен.")
    except Exception as e:
        await callback_query.message.answer(f"⚠️ Ошибка при отправке бэкапа: {e}")

@dp.callback_query_handler(lambda c: c.data == "system_ops:files")
async def system_ops_files(callback_query: types.CallbackQuery):
    await callback_query.answer()
    path = "."  # можно поменять на конкретную папку, например "uploads"

    files = os.listdir(path)
    if not files:
        text = "📂 На хостинге пока нет файлов."
    else:
        text = "📂 Файлы на хостинге:\n" + "\n".join(f"▫ {f}" for f in files)

    keyboard = InlineKeyboardMarkup()
    keyboard.add(InlineKeyboardButton("📝 Редактор", callback_data="system_ops:editor"))
    keyboard.add(InlineKeyboardButton("💾 Бэкап", callback_data="system_ops:backup"))
    keyboard.add(InlineKeyboardButton("➕ Добавить файл", callback_data="system_ops:add_file"))
    keyboard.add(InlineKeyboardButton("⬇ Скачать файл", callback_data="system_ops:download_file"))
    if files:
        keyboard.add(InlineKeyboardButton("🗑 Удалить файл", callback_data="system_ops:delete_file"))

    await callback_query.message.edit_text(text, reply_markup=keyboard)
@dp.callback_query_handler(lambda c: c.data == "system_ops:add_file")
async def system_ops_add_file(callback_query: types.CallbackQuery, state: FSMContext):
    await callback_query.answer()
    await callback_query.message.answer("📤 Отправь файл, который нужно загрузить на хост.")
    await state.set_state("awaiting_file_upload")
@dp.callback_query_handler(lambda c: c.data == "system_ops:download_file")
async def system_ops_download_file(callback_query: types.CallbackQuery):
    await callback_query.answer()
    path = "."
    files = os.listdir(path)

    if not files:
        await callback_query.message.answer("❌ Нет файлов для скачивания.")
        return

    keyboard = InlineKeyboardMarkup()
    for f in files:
        keyboard.add(InlineKeyboardButton(f"⬇ {f}", callback_data=f"system_ops:download:{f}"))

    await callback_query.message.edit_text("Выбери файл для скачивания:", reply_markup=keyboard)

@dp.callback_query_handler(lambda c: c.data.startswith("system_ops:download:"))
async def system_ops_confirm_download(callback_query: types.CallbackQuery):
    await callback_query.answer()
    filename = callback_query.data.split(":", 2)[2]

    try:
        if os.path.exists(filename):
            await bot.send_document(callback_query.from_user.id, types.InputFile(filename))
            await callback_query.message.answer(f"✅ Файл `{filename}` отправлен тебе.", parse_mode="Markdown")
        else:
            await callback_query.message.answer(f"❌ Файл `{filename}` не найден.")
    except Exception as e:
        await callback_query.message.answer(f"⚠️ Ошибка при отправке файла `{filename}`: {e}")
    

@dp.message_handler(content_types=types.ContentType.DOCUMENT, state="awaiting_file_upload")
async def handle_file_upload(message: types.Message, state: FSMContext):
    file = await bot.get_file(message.document.file_id)
    file_path = file.file_path
    destination = message.document.file_name

    await bot.download_file(file_path, destination)

    await message.answer(f"✅ Файл `{destination}` успешно загружен.", parse_mode="Markdown")
    await state.finish()
@dp.callback_query_handler(lambda c: c.data == "system_ops:delete_file")
async def system_ops_delete_file(callback_query: types.CallbackQuery):
    await callback_query.answer()
    path = "."
    files = os.listdir(path)

    keyboard = InlineKeyboardMarkup()
    for f in files:
        keyboard.add(InlineKeyboardButton(f"🗑 {f}", callback_data=f"system_ops:delete:{f}"))

    await callback_query.message.edit_text("Выбери файл для удаления:", reply_markup=keyboard)


@dp.callback_query_handler(lambda c: c.data.startswith("system_ops:delete:"))
async def system_ops_confirm_delete(callback_query: types.CallbackQuery):
    await callback_query.answer()
    filename = callback_query.data.split(":", 2)[2]

    try:
        os.remove(filename)
        await callback_query.message.answer(f"✅ Файл `{filename}` удалён.", parse_mode="Markdown")
    except Exception as e:
        await callback_query.message.answer(f"❌ Ошибка при удалении файла `{filename}`: {e}")

@dp.callback_query_handler(lambda c: c.data == "admin:interface")
async def admin_interface_menu(callback_query: types.CallbackQuery):
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("⏳ Загрузка",   callback_data="admin:set_sticker:sticker_loading"))
    kb.add(InlineKeyboardButton("❌ Ошибка",     callback_data="admin:set_sticker:sticker_error"))
    kb.add(InlineKeyboardButton("👋 Приветствие",callback_data="admin:set_sticker:sticker_welcome"))
    kb.add(InlineKeyboardButton("👤 Профиль",    callback_data="admin:set_sticker:sticker_profile"))
    kb.add(InlineKeyboardButton("🎤 Голос",      callback_data="admin:set_sticker:sticker_voice"))
    kb.add(InlineKeyboardButton("🖼 Изображение",callback_data="admin:set_sticker:sticker_image"))
    kb.add(InlineKeyboardButton("🔙 Назад",      callback_data="admin:system_ops"))
    await bot.edit_message_text(
        "🖼 <b>Выберите, какой стикер изменить</b>:",
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data and c.data.startswith("admin:set_sticker:"))
async def admin_set_sticker_start(callback_query: types.CallbackQuery, state: FSMContext):
    _, _, key = callback_query.data.split(":")  # e.g. "admin:set_sticker:sticker_profile"
    await state.update_data(sticker_key=key)

    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("❌ Отменить", callback_data="cancel_edit")
    )

    await bot.send_message(
        callback_query.from_user.id,
        f"📨 Пришлите новый стикер для <b>{key.replace('sticker_', '')}</b>:",
        reply_markup=kb,
        parse_mode=ParseMode.HTML
    )

    await EditStickers.waiting_for_sticker.set()
    await callback_query.answer()

@dp.message_handler(state=EditStickers.waiting_for_sticker, content_types=types.ContentType.STICKER)
async def process_new_sticker(message: types.Message, state: FSMContext):
    data = await state.get_data()
    key = data["sticker_key"]
    file_id = message.sticker.file_id

    # Обновляем SETTINGS и сохраняем
    SETTINGS[key] = file_id
    save_settings(SETTINGS)

    await message.reply(f"✅ Стикер <b>{key.replace('sticker_', '')}</b> обновлён!", parse_mode=ParseMode.HTML)
    await state.finish()
@dp.message_handler(state=EditStickers.waiting_for_sticker, content_types=types.ContentType.ANY)
async def process_new_sticker_invalid(message: types.Message, state: FSMContext):
    await message.reply("❗ Пожалуйста, отправьте именно стикер.")

@dp.callback_query_handler(lambda c: c.data == "admin:bot_maintenance")
async def admin_maintenance_menu(callback_query: types.CallbackQuery):
    status = SETTINGS.get("maintenance", False)
    # 🔴 Включены, 🟢 Выключены
    status_text = "🔴 Включены" if status else "🟢 Выключены"
    # Кнопка-переключатель: если сейчас OFF, показываем "🔴 Включить"; иначе — "🟢 Выключить"
    toggle_label = "🔴 Включить" if not status else "🟢 Выключить"
    toggle_action = "on" if not status else "off"

    text = (
        f"⚙️ Система технических работ\n\n"
        f"Текущий статус: {status_text}\n\n"
        "При включении техработ доступ к боту будет ограничен для обычных пользователей.\n"
        "Администраторы смогут продолжать работу."
    )

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(toggle_label, callback_data=f"admin:toggle_maintenance:{toggle_action}"))
    kb.add(InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings"))

    await bot.edit_message_text(
        text=text,
        chat_id=callback_query.message.chat.id,
        message_id=callback_query.message.message_id,
        reply_markup=kb
    )
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "admin:bot_settings_models")
async def admin_bot_settings_models(callback_query: types.CallbackQuery):
    # Получаем текущие значения из SETTINGS
    current_text_model = SETTINGS.get("text_model", "не задано")
    current_image_model = SETTINGS.get("image_model", "не задано")
    current_video_key = SETTINGS.get("video_api_key", "не задано")

    text = (
        "⚙️ Настройки моделей:\n\n"
        f"Текущая текстовая модель: <b>{current_text_model}</b>\n"
        f"Текущая модель изображений: <b>{current_image_model}</b>\n"
        f"Видео API ключ: <code>{current_video_key}</code>\n\n"
        "Выберите действие:"
    )

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("🔍 Проверить модели", callback_data="admin:check_models"),
        InlineKeyboardButton("📝 Смена текстовой модели", callback_data="change_text_model"),
        InlineKeyboardButton("🖼 Смена модели изображений", callback_data="admin:change_image_model"),
        InlineKeyboardButton("🔑 Редактировать Video API ключ", callback_data="admin:edit_video_api_key"),
        InlineKeyboardButton("🔙 Назад", callback_data="admin:bot_settings"),
    )

    try:
        await bot.edit_message_text(
            text=text,
            chat_id=callback_query.message.chat.id,
            message_id=callback_query.message.message_id,
            parse_mode="HTML",
            reply_markup=kb
        )
    except MessageNotModified:
        # игнорируем, если текст и разметка не изменились
        pass
    except Exception as e:
        # здесь можно залогировать или уведомить админа
        logger.exception("Ошибка при редактировании меню моделей: %s", e)

    # даже если не было изменений — всё равно «убираем часики»
    try:
        await callback_query.answer()
    except MessageNotModified:
        pass

async def show_admin_panel(chat_id):
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(InlineKeyboardButton("📋 Список пользователей", callback_data="admin:user_list"))
    keyboard.add(InlineKeyboardButton("👩‍💻 Тех поддержка",       callback_data="admin:tech_support_list"))
    keyboard.add(InlineKeyboardButton("⚙️ Настройки бота", callback_data="admin:bot_settings"))
    keyboard.add(InlineKeyboardButton("🔙 Выйти из админ панели", callback_data="exit_admin"))

    await bot.send_message(chat_id, "🛡️ Добро пожаловать в админ-панель! Выберите действие:", reply_markup=keyboard)
async def notify_restart():
    if os.path.exists(RESTART_DATA_FILE):
        try:
            with open(RESTART_DATA_FILE, "r") as f:
                data = json.load(f)
                admin_id = data.get("admin_id")
                if admin_id:
                    await bot.send_message(admin_id, "✅ Бот успешно запущен.")
        except Exception as e:
            print("Ошибка при отправке сообщения после перезапуска:", e)
        finally:
            os.remove(RESTART_DATA_FILE)

    
@dp.callback_query_handler(lambda c: c.data == "admin:bot_restart")
async def admin_restart_bot(callback_query: types.CallbackQuery):
    # ID админа
    admin_id = callback_query.from_user.id

    # Сохраняем ID админа во временный файл
    with open(RESTART_DATA_FILE, "w") as f:
        json.dump({"admin_id": admin_id}, f)

    # Уведомляем админа
    await bot.send_message(admin_id, "🔄 Перезагрузка бота...")

    # Перезапускаем процесс
    os.execv(sys.executable, [sys.executable] + sys.argv)



@dp.message_handler(state=EditProfile.waiting_for_new_name, content_types=types.ContentTypes.TEXT)
async def handle_name_update(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_uid = data.get("admin_target_uid", str(message.from_user.id))

    if target_uid not in users:
        await message.reply("❌ Ошибка: пользователь не найден.")
        await state.finish()
        return

    new_name = message.text.strip()
    users[target_uid]["name"] = new_name
    save_users(users)

    if str(message.from_user.id) == target_uid:
        await message.reply(f"✅ Ваше имя успешно изменено на: {new_name}")
    else:
        name = users[target_uid].get("name", "Пользователь")
        await message.reply(f"✅ Имя пользователя *{name}* изменено на: {new_name}", parse_mode="Markdown")

    await state.finish()

@dp.message_handler(state=EditProfile.waiting_for_new_voice_personality, content_types=types.ContentTypes.TEXT)
async def process_new_voice_personality(message: types.Message, state: FSMContext):
    data = await state.get_data()
    uid  = data.get("admin_target_uid", str(message.from_user.id))
    users[uid]["personality_voice"] = message.text.strip()
    save_users(users)
    await message.reply("✅ Голосовой характер успешно обновлён.")
    await state.finish()

@dp.callback_query_handler(lambda c: c.data.startswith("admin:edit:text:"))
async def admin_edit_text_handler(callback_query: types.CallbackQuery, state: FSMContext):
    target_uid = callback_query.data.split(":")[-1]
    await state.update_data(admin_target_uid=target_uid)
    await send_prompt(callback_query.from_user.id, "Введите новое описание характера для текстовой генерации:")
    await EditProfile.waiting_for_new_text_personality.set()
    await callback_query.answer()
@dp.message_handler(state=EditProfile.waiting_for_new_text_personality, content_types=types.ContentTypes.TEXT)
async def handle_text_personality_update(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_uid = data.get("admin_target_uid", str(message.from_user.id))  # если нет admin_target_uid, значит обычный пользователь

    if target_uid not in users:
        await message.reply("❌ Ошибка: пользователь не найден.")
        await state.finish()
        return

    new_text = message.text.strip()
    users[target_uid]["personality_text"] = new_text
    save_users(users)

    if str(message.from_user.id) == target_uid:
        await message.reply("✅ Характер для текстовой генерации успешно обновлён.")
    else:
        name = users[target_uid].get("name", "Пользователь")
        await message.reply(f"✅ Характер пользователя *{name}* изменён.", parse_mode="Markdown")

    await state.finish()
    
@dp.callback_query_handler(lambda c: c.data == "admin:edit_video_api_key")
async def edit_video_api_key(callback_query: types.CallbackQuery):
    # Запрос нового ключа
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("❌ Отменить", callback_data="cancel_edit")
    )
    await bot.send_message(callback_query.from_user.id,
                           "✍️ Введите новый HF API ключ для видеогенерации:",
                           reply_markup=kb)
    await EditSettings.waiting_for_video_api_key.set()
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "cancel_edit", state=EditSettings.waiting_for_video_api_key)
async def cancel_edit(callback_query: types.CallbackQuery, state: FSMContext):
    await state.finish()
    await bot.send_message(callback_query.from_user.id, "❌ Отмена изменения.")
    await callback_query.answer()

@dp.message_handler(state=EditSettings.waiting_for_video_api_key, content_types=types.ContentTypes.TEXT)
async def process_new_video_key(message: types.Message, state: FSMContext):
    new_key = message.text.strip()
    SETTINGS['video_api_key'] = new_key
    save_settings(SETTINGS)
    global HF_API_KEY
    HF_API_KEY = new_key
    await message.reply("✅ Видео API ключ обновлён.")
    await state.finish()

    
@dp.message_handler(state=EditProfile.waiting_for_new_image_personality, content_types=types.ContentTypes.TEXT)
async def handle_image_personality_update(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_uid = data.get("admin_target_uid", str(message.from_user.id))

    if target_uid not in users:
        await message.reply("❌ Ошибка: пользователь не найден.")
        await state.finish()
        return

    new_image = message.text.strip()
    users[target_uid]["personality_image"] = new_image
    save_users(users)

    if str(message.from_user.id) == target_uid:
        await message.reply("✅ Характер для генерации изображений успешно обновлён.")
    else:
        name = users[target_uid].get("name", "Пользователь")
        await message.reply(f"✅ Характер изображений пользователя *{name}* изменён.", parse_mode="Markdown")

    await state.finish()

@dp.message_handler(state=EditProfile.waiting_for_new_image_personality, content_types=types.ContentTypes.TEXT)
async def admin_process_new_image(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_uid = data.get("admin_target_uid")
    if not target_uid or target_uid not in users:
        await message.reply("Ошибка: пользователь не найден.")
        await state.finish()
        return
    new_image = message.text.strip()
    users[target_uid]["personality_image"] = new_image
    save_users(users)
    await message.reply("Описание характера для генерации изображений изменено.")
    await state.finish()
    
@dp.callback_query_handler(lambda c: c.data == "delete_account")
async def delete_account_handler(callback_query: types.CallbackQuery, **kwargs):
    uid = str(callback_query.from_user.id)
    if uid in users:
        del users[uid]
        save_users(users)
        await bot.answer_callback_query(callback_query.id, "Ваш аккаунт удалён.", show_alert=True)
        await bot.send_message(callback_query.from_user.id, "Аккаунт удалён. Для регистрации введите /start.")
    else:
        await bot.answer_callback_query(callback_query.id, "Аккаунт не найден.", show_alert=True)   
# Редактирование настройки поиска
@dp.callback_query_handler(lambda c: c.data.startswith("admin:edit:search:"))
async def admin_edit_search_handler(callback_query: types.CallbackQuery, state: FSMContext):
    target_uid = callback_query.data.split(":")[-1]
    await state.update_data(admin_target_uid=target_uid)
    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton("🔍Включить поиск", callback_data=f"admin:search:on:{target_uid}"),
        InlineKeyboardButton("🔍Отключить поиск", callback_data=f"admin:search:off:{target_uid}")
    )
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data=f"admin:user_details:{target_uid}"))
    await bot.send_message(callback_query.from_user.id, "Настройка поиска в интернете:", reply_markup=keyboard)
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("admin:search:on:"))
async def admin_search_on_handler(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    if target_uid in users:
        users[target_uid]["web_search"] = True
        save_users(users)
        await callback_query.answer("Поиск включён для пользователя.", show_alert=True)
    else:
        await callback_query.answer("Пользователь не найден.", show_alert=True)

@dp.callback_query_handler(lambda c: c.data.startswith("admin:search:off:"))
async def admin_search_off_handler(callback_query: types.CallbackQuery):
    target_uid = callback_query.data.split(":")[-1]
    if target_uid in users:
        users[target_uid]["web_search"] = False
        save_users(users)
        await callback_query.answer("Поиск отключён для пользователя.", show_alert=True)
    else:
        await callback_query.answer("Пользователь не найден.", show_alert=True)

# 3. Рассылка сообщений
@dp.callback_query_handler(lambda c: c.data == "admin:broadcast")
async def admin_broadcast_handler(callback_query: types.CallbackQuery, state: FSMContext):
    await send_prompt(callback_query.from_user.id, "Введите сообщение или отправьте файл для рассылки всем пользователям:")
    await Broadcast.waiting_for_broadcast_text.set()
    await callback_query.answer()
@dp.message_handler(state=Broadcast.waiting_for_broadcast_text, content_types=types.ContentTypes.ANY)
async def process_broadcast_message(message: types.Message, state: FSMContext):
    # Сохраняем сообщение для рассылки
    await state.update_data(broadcast_message=message)
    await message.answer("🕒 Введите дату и время для отправки (в формате ДД.ММ.ГГГГ ЧЧ:ММ)\n\nПример: `11.11.2011 11:11`", parse_mode="Markdown")
    await Broadcast.waiting_for_broadcast_time.set()

@dp.message_handler(state=Broadcast.waiting_for_broadcast_time, content_types=types.ContentTypes.TEXT)
async def process_broadcast_time(message: types.Message, state: FSMContext):
    try:
        # Парсим дату
        send_time = datetime.strptime(message.text, "%d.%m.%Y %H:%M")
        now = datetime.now()

        if send_time <= now:
            await message.answer("⚠️ Дата и время должны быть в будущем. Попробуйте снова.")
            return

        # Получаем сохранённое сообщение
        data = await state.get_data()
        broadcast_message = data["broadcast_message"]

        # Сколько ждать
        delay = (send_time - now).total_seconds()
        await message.answer(f"✅ Рассылка запланирована на {send_time.strftime('%d.%m.%Y %H:%M')}")

        # Запускаем отложенную задачу
        asyncio.create_task(start_broadcast(broadcast_message, delay))

        await state.finish()

    except ValueError:
        await message.answer("⚠️ Неверный формат даты. Введите в формате: `11.11.2011 11:11`", parse_mode="Markdown")
async def start_broadcast(message: types.Message, delay: float):
    await asyncio.sleep(delay)

    admin_id = message.from_user.id
    success, failed = 0, 0
    all_users = list(users.keys())

    for uid in all_users:
        try:
            await bot.copy_message(chat_id=uid, from_chat_id=admin_id, message_id=message.message_id)
            success += 1
        except Exception as e:
            failed += 1
            logger.warning(f"Не удалось отправить сообщение пользователю {uid}: {e}")

    await bot.send_message(admin_id, f"✅ Рассылка завершена!\n📨 Успешно: {success}\n⚠️ Ошибок: {failed}")
@dp.callback_query_handler(lambda c: c.data == "cancel_edit", state="*")
async def cancel_edit_callback(callback_query: types.CallbackQuery, state: FSMContext):
    await state.finish()
    await bot.send_message(callback_query.from_user.id, "❌ Изменение отменено.")
    await callback_query.answer()
    
# ----------------- Голосовые сообщения: распознавание и генерация -----------------
def recognize_speech_google(audio_path: str) -> str:
    recognizer = sr.Recognizer()
    with sr.AudioFile(audio_path) as source:
        audio = recognizer.record(source)
    try:
        return recognizer.recognize_google(audio, language="ru-RU")
    except sr.UnknownValueError:
        return "⚠️ Не удалось розпознать речь. Попробуйте позже."
    except sr.RequestError:
        return "⚠️Ошибка при запросе к сервису распознавания."
@dp.message_handler(content_types=types.ContentType.VOICE)
@require_subscription
async def voice_to_voice_handler(message: types.Message, state: FSMContext = None, raw_state=None):
    """
    Обработчик голосовых сообщений:
    1. Скачивает голосовое сообщение (.oga)
    2. Конвертирует его в .wav с помощью ffmpeg
    3. Распознаёт голосовое сообщение в текст
    4. Дополняет текст характеристикой пользователя
    5. Генерирует голосовое сообщение по итоговому тексту и отправляет его пользователю
    """
    os.makedirs("downloads", exist_ok=True)
    if message is None or not hasattr(message, 'chat'):
        raise ValueError("Message object with chat context is required to send stickers")
    chat_id = message.chat.id
    voice = await message.voice.get_file()
    source_file = f"downloads/{voice.file_id}.oga"
    wav_file = f"downloads/{voice.file_id}.wav"
    await bot.download_file(voice.file_path, source_file)
    await message.answer_sticker(config.STICKER_VOICE)
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-i", source_file, wav_file, "-y",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await process.communicate()
    recognized_text = recognize_speech_google(wav_file)
    if not recognized_text or recognized_text.startswith("Не удалось") or recognized_text.startswith("Ошибка"):
        await message.reply("Ошибка распознавания голосового сообщения.")
        if os.path.exists(source_file):
            os.remove(source_file)
        if os.path.exists(wav_file):
            os.remove(wav_file)
        return
    personality = get_user_personality_voice(message.from_user.id)
    voice_prompt = f"{personality}\n{recognized_text}"
    voice_audio = generate_voice(voice_prompt, voice="alloy")
    if voice_audio:
        await bot.send_voice(message.chat.id, InputFile(voice_audio, filename="response.mp3"))
        update_user_stat(message.from_user.id, "voice_count")
    else:
        await message.reply("Ошибка генерации голосового сообщения.")
    if os.path.exists(source_file):
        os.remove(source_file)
    if os.path.exists(wav_file):
        os.remove(wav_file)
def generate_animation(avatar_image: str, audio_path: str, output_path: str):
    """
    Генерирует анимацию говорящего лица через MakeItTalk.
    
    :param avatar_image: путь к jpg изображению лица
    :param audio_path: путь к wav аудио
    :param output_path: путь для сохранения mp4 видео
    :return: путь к созданному видео, или None если ошибка
    """
    import subprocess

    # Абсолютные пути
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    avatar_image = os.path.join(BASE_DIR, avatar_image)
    audio_path = os.path.join(BASE_DIR, audio_path)
    output_path = os.path.join(BASE_DIR, output_path)
    demo_script = os.path.join(BASE_DIR, "MakeItTalk", "MakeItTalk-main", "main_end2end.py")

    if not os.path.exists(demo_script):
        print(f"MakeItTalk script не найден: {demo_script}")
        return None
    if not os.path.exists(avatar_image):
        print(f"Аватарка не найдена: {avatar_image}")
        return None
    if not os.path.exists(audio_path):
        print(f"Аудио не найдено: {audio_path}")
        return None

    try:
        result = subprocess.run(
            ["python", demo_script,
             "--jpg", avatar_image,
             "--wav", audio_path,
             "--outfile", output_path],
            capture_output=True, text=True
        )
        print("STDOUT:", result.stdout)
        print("STDERR:", result.stderr)

        if os.path.exists(output_path):
            return output_path
        else:
            print("Ошибка: видео не создано")
            return None
    except Exception as e:
        print(f"Ошибка при генерации анимации: {e}")
        return None
def generate_voice(text: str, voice="alloy", api_key="u-8AgXjr-Bifl4-J"):
    try:
        url = "https://text.pollinations.ai/"
        params = {"model": "openai-audio", "voice": voice}
        json_data = {"messages": [{"role": "user", "content": text}]}
        headers = {"Authorization": f"Bearer u-8AgXjr-Bifl4-J"}  # добавляем ключ

        response = requests.post(url, params=params, json=json_data, headers=headers)
        if response.status_code == 200 and response.headers.get("Content-Type") == "audio/mpeg":
            audio_buffer = BytesIO(response.content)
            audio_buffer.name = "response.mp3"
            return audio_buffer
        else:
            logger.error(f"Failed to generate voice. Status: {response.status_code}, Response: {response.text}")
    except Exception as e:
        logger.error(f"Voice generation error: {e}")
    return None
    
def split_html_preserve_tags(html_text: str, limit: int = 4000) -> list[str]:
    tag_regex = re.compile(r'<(/?)(\w+)[^>]*?>')
    self_closing_tags = {'br', 'hr', 'img', 'meta', 'input', 'link'}
    parts = []
    pos = 0
    open_stack = []

    while pos < len(html_text):
        end = min(pos + limit, len(html_text))
        last_safe = end

        # Найти последнее безопасное место (по тегам)
        for match in tag_regex.finditer(html_text, pos, end):
            last_safe = match.end()

        chunk = html_text[pos:last_safe]

        # Трекинг открытых/закрытых тегов
        temp_stack = open_stack.copy()
        for match in tag_regex.finditer(chunk):
            slash, tag = match.groups()
            tag = tag.lower()
            full_tag = match.group(0)

            if slash == '':
                if tag not in self_closing_tags and not full_tag.endswith('/>'):
                    temp_stack.append(tag)
            else:
                if tag in temp_stack:
                    idx = len(temp_stack) - 1 - temp_stack[::-1].index(tag)
                    temp_stack = temp_stack[:idx]

        # Закрываем все незакрытые теги
        closed_chunk = chunk
        for tag in reversed(temp_stack):
            closed_chunk += f'</{tag}>'

        parts.append(closed_chunk)

        # Подготавливаем открытые теги для следующего куска
        open_stack = temp_stack.copy()
        reopen = ''.join(f'<{tag}>' for tag in open_stack)

        pos = last_safe
        if pos < len(html_text):
            html_text = reopen + html_text[pos:]
            pos = 0  # сбрасываем, потому что текст обновили

    return parts
   
@dp.message_handler(content_types=types.ContentType.VOICE)
@require_subscription
async def voice_to_voice_handler(message: types.Message, state: FSMContext = None, raw_state=None):
    """
    Обработчик голосовых сообщений:
    1. Скачивает голосовое сообщение (.oga)
    2. Конвертирует его в .wav с помощью ffmpeg
    3. Распознаёт голосовое сообщение в текст
    4. Дополняет текст характеристикой пользователя
    5. Генерирует голосовое сообщение по итоговому тексту и отправляет его пользователю
    """
    os.makedirs("downloads", exist_ok=True)
    if message is None or not hasattr(message, 'chat'):
        raise ValueError("Message object with chat context is required to send stickers")
    chat_id = message.chat.id
    voice = await message.voice.get_file()
    source_file = f"downloads/{voice.file_id}.oga"
    wav_file = f"downloads/{voice.file_id}.wav"
    await bot.download_file(voice.file_path, source_file)
    await message.answer_sticker(config.STICKER_VOICE)
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-i", source_file, wav_file, "-y",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await process.communicate()
    recognized_text = recognize_speech_google(wav_file)
    if not recognized_text or recognized_text.startswith("Не удалось") or recognized_text.startswith("Ошибка"):
        await message.reply("Ошибка распознавания голосового сообщения.")
        if os.path.exists(source_file):
            os.remove(source_file)
        if os.path.exists(wav_file):
            os.remove(wav_file)
        return
    personality = get_user_personality_voice(message.from_user.id)
    voice_prompt = f"{personality}\n{recognized_text}"
    voice_audio = generate_voice(voice_prompt, voice="alloy")
    if voice_audio:
        await bot.send_voice(message.chat.id, InputFile(voice_audio, filename="response.mp3"))
        update_user_stat(message.from_user.id, "voice_count")
    else:
        await message.reply("Ошибка генерации голосового сообщения.")
    if os.path.exists(source_file):
        os.remove(source_file)
    if os.path.exists(wav_file):
        os.remove(wav_file)

@dp.message_handler(content_types=types.ContentType.VOICE)
@require_subscription
async def handle_voice(message: types.Message):
    if message.chat.type != 'private':
        return
    os.makedirs("downloads", exist_ok=True)
    if message is None or not hasattr(message, 'chat'):
            raise ValueError("Message object with chat context is required to send stickers")
    chat_id = message.chat.id
    voice = await message.voice.get_file()
    file_path = f"downloads/{voice.file_id}.oga"
    wav_path = f"downloads/{voice.file_id}.wav"
    await bot.download_file(voice.file_path, file_path)
    subprocess.run(["ffmpeg", "-i", file_path, wav_path, "-y"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    recognized_text = recognize_speech_google(wav_path)
    if not recognized_text:
        await message.reply("Ошибка распознавания голоса.")
        return
    personality = get_user_personality_voice(message.from_user.id)
    voice_prompt = f"{personality}\n{recognized_text}"
    voice_response = generate_voice(voice_prompt, voice="alloy")
    if voice_response:
        await bot.send_voice(message.chat.id, InputFile(voice_response, filename="response.mp3"))
        update_user_stat(message.from_user.id, "voice_count")
    else:
        await message.reply("Ошибка генерации голосового сообщения.")
    os.remove(file_path)
    os.remove(wav_path)

# ----------------- Генерация текста (GPT) -----------------

async def ask_gpt(
    user_id: int,
    prompt: str,
    messages: list,
    message: types.Message = None,
    sticker_type: str = "THINK"
) -> str:
    client = Client()
    personality = get_user_personality_text(user_id)
    base_messages = [{"role": "system", "content": personality}]
    combined = [*base_messages, {"role": "user", "content": prompt}]
    model_reply: str = ""

    # 1) Отправляем стартовый стикер (если передан message)
    if message:
        try:
            if sticker_type == "VOICE":
                await bot.send_sticker(message.chat.id, SETTINGS["sticker_voice"])
            elif sticker_type == "IMAGE":
                await bot.send_sticker(message.chat.id, SETTINGS["sticker_image"])
            elif sticker_type == "THINK":
                await bot.send_sticker(message.chat.id, SETTINGS["sticker_loading"])
        except Exception as e:
            logger.warning(f"Cannot send initial sticker: {e}")

    # 2) Если это запрос на генерацию изображения — обрабатываем отдельно
    if sticker_type == "IMAGE":
        # 2.1) Переводим/улучшаем prompt
        prompt_en = await refine_prompt(user_id, prompt)

        # 2.2) Пытаемся сгенерировать изображение до 5 раз
        image_url = None
        for _ in range(5):
            image_url = await generate_image(prompt_en)
            if image_url:
                break
            await asyncio.sleep(2)

        # 2.3) Если не удалось — сообщаем об ошибке
        if not image_url:
            if message:
                await message.reply(
                    "Не удалось сгенерировать изображение после нескольких попыток. Попробуйте позже."
                )
            return ""

        # 2.4) Успешно получили URL — возвращаем его
        return image_url

    # 3) Иначе — обычная GPT-генерация текста (до 3 попыток)
    for _ in range(3):
        try:
            final = await asyncio.to_thread(lambda: client.chat.completions.create(
                model=TEXT_MODEL,
                messages=combined,
                web_search=get_user_web_search(user_id),
                provider_kwargs={
                    "browser_executable_path": os.environ["CHROME_EXECUTABLE_PATH"]
                }
            ))
            content = final.choices[0].message.content
            if content:
                model_reply = content.strip()
                break
        except Exception as e:
            logger.error(f"Retry error on {TEXT_MODEL}: {e}")

    # 4) Если текст не получен — возвращаем сообщение об ошибке
    if not model_reply:
        return f"⚠️ Ошибка: модель {TEXT_MODEL} не дала ответа. Попробуйте позже."

    return model_reply
@dp.callback_query_handler(lambda c: c.data == "admin:check_models")
async def admin_check_models_handler(callback_query: types.CallbackQuery):
    await callback_query.answer()
    first_msg = await callback_query.message.answer("🔍 Запуск системы проверки моделей...")

    client = Client()
    excluded = [
        'sdxl-turbo', 'sd-3.5', 'flux', 'flux-pro',
        'flux-dev', 'flux-schnell', 'dall-e-3',
        'midjourney', 'gpt-image'
    ]

    # Получаем список моделей
    text_models = sorted({
        getattr(getattr(g4f.models, attr), 'name', None)
        for attr in dir(g4f.models)
        if getattr(getattr(g4f.models, attr), 'name', None)
        and getattr(getattr(g4f.models, attr), 'name', None) not in excluded
    })

    def ping_model(model: str) -> str:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "ping"}],
                provider_kwargs={
                    "browser_executable_path": "/home/container/.local/share/pyppeteer/local-chromium/575458/chrome-linux/chrome"
                }
            )
            if response and getattr(response, "choices", None):
                return f"✅ {model}"
            else:
                return f"⚠️ {model} (пустой ответ)"
        except Exception as e:
            return f"❌ {model} ({str(e).splitlines()[0]})"

    accumulated_results = []  # все результаты
    batch_results = []        # результаты текущего блока (по 5 моделей)
    current_msg = first_msg

    for coro in asyncio.as_completed([asyncio.to_thread(ping_model, m) for m in text_models]):
        result = await coro
        accumulated_results.append(result)
        batch_results.append(result)

        # Когда набираем 5 моделей или это последняя модель
        if len(batch_results) == 5 or len(accumulated_results) == len(text_models):
            try:
                # Редактируем текущее сообщение с накопленными результатами
                await current_msg.edit_text("\n".join(accumulated_results))
            except Exception:
                # Если нельзя редактировать — создаём новое сообщение
                current_msg = await callback_query.message.answer("\n".join(accumulated_results))
            batch_results = []  # сбрасываем текущий блок
def get_available_text_models():
    excluded = [
        'sdxl-turbo', 'sd-3.5', 'flux', 'flux-pro',
        'flux-dev', 'flux-schnell', 'dall-e-3',
        'midjourney', 'gpt-image'
    ]
    return sorted({
        getattr(getattr(g4f.models, attr), 'name', None)
        for attr in dir(g4f.models)
        if getattr(getattr(g4f.models, attr), 'name', None)
        and getattr(getattr(g4f.models, attr), 'name', None) not in excluded
    })


def safe_chat_request(messages):
    with open("settings.json", "r", encoding="utf-8") as f:
        settings = json.load(f)

    primary_model = settings.get("text_model", "qwen-3-0.6b")
    all_models = get_available_text_models()

    # сначала текущая из settings, потом все остальные
    models_to_try = [primary_model] + [m for m in all_models if m != primary_model]

    last_error = None
    for model in models_to_try:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                provider_kwargs={
                    "browser_executable_path": "/home/container/.local/share/pyppeteer/local-chromium/575458/chrome-linux/chrome"
                }
            )
            if response and getattr(response, "choices", None):
                # если переключились — обновляем settings.json
                if model != primary_model:
                    settings["text_model"] = model
                    with open("settings.json", "w", encoding="utf-8") as f:
                        json.dump(settings, f, ensure_ascii=False, indent=4)
                return response
        except Exception as e:
            last_error = str(e)

    raise RuntimeError(f"❌ Все модели оказались недоступны. Последняя ошибка: {last_error}")

def split_text(text, max_size=4000):
    """Разбивает текст на части, чтобы не превышать лимит Telegram."""
    lines = text.splitlines()
    parts = []
    current = ""
    for line in lines:
        if len(current) + len(line) + 1 > max_size:
            parts.append(current)
            current = line
        else:
            current += ("\n" if current else "") + line
    if current:
        parts.append(current)
    return parts


# ----------------- Генерация изображений -----------------
async def generate_image(prompt: str) -> str:
    try:
        client = Client()
        response = await client.images.async_generate(
            model=IMAGE_MODEL,  
            prompt=prompt,
            response_format="url"
        )
        if response and hasattr(response, "data") and response.data:
            return response.data[0].url
        return None
    except Exception as e:
        logger.error(f"Ошибка при генерации изображения: {e}")
        return None


# ----------------- Хэндлеры регистрации -----------------
@dp.message_handler(commands=['start'], chat_type=types.ChatType.PRIVATE)
@require_subscription
async def cmd_start(message: types.Message, state: FSMContext, **kwargs):
    uid = str(message.from_user.id)
    if uid in users:
        # Пользователь уже есть — показываем ему главное меню
        await finish_start_for_existing(message, state, **kwargs)
    else:
        # Новый пользователь — начинаем регистрацию
        await message.reply("👋 Привет! Напиши, как мне тебя называть!")
        await Registration.waiting_for_name.set()


@dp.message_handler(state=Registration.waiting_for_name, content_types=types.ContentTypes.TEXT)
async def reg_name(message: types.Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("Да", callback_data="reg_text_yes"),
           InlineKeyboardButton("Нет", callback_data="reg_text_no"))
    await message.reply("💬 Хочешь задать свой характер для текстовых ответов?", reply_markup=kb)
    await Registration.waiting_for_text_personality_decision.set()

@dp.callback_query_handler(lambda c: c.data in ["reg_text_yes","reg_text_no"], state=Registration.waiting_for_text_personality_decision)
async def reg_text_personality_q(callback_query: types.CallbackQuery, state: FSMContext):
    if callback_query.data=="reg_text_yes":
        await bot.send_message(callback_query.from_user.id, "✍️ Опиши, каким должен быть мой текстовый стиль:")
        await Registration.waiting_for_text_personality.set()
    else:
        await state.update_data(personality_text=bot_personality)
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(InlineKeyboardButton("Да", callback_data="reg_image_yes"),
               InlineKeyboardButton("Нет", callback_data="reg_image_no"))
        await bot.send_message(callback_query.from_user.id, "🎨 Хочешь задать свой характер для изображений?", reply_markup=kb)
        await Registration.waiting_for_image_personality.set()
    await callback_query.answer()

@dp.message_handler(state=Registration.waiting_for_text_personality, content_types=types.ContentTypes.TEXT)
async def reg_text_personality(message: types.Message, state: FSMContext):
    await state.update_data(personality_text=message.text.strip())
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("Да", callback_data="reg_image_yes"),
           InlineKeyboardButton("Нет", callback_data="reg_image_no"))
    await message.reply("🎨 Хочешь задать свой характер для изображений?", reply_markup=kb)
    await Registration.waiting_for_image_personality.set()

@dp.callback_query_handler(lambda c: c.data in ["reg_image_yes","reg_image_no"], state=Registration.waiting_for_image_personality)
async def reg_image_personality_q(callback_query: types.CallbackQuery, state: FSMContext):
    if callback_query.data=="reg_image_yes":
        await bot.send_message(callback_query.from_user.id, "✍️ Опиши, каким должен быть мой стиль для генерации изображений:")
        await Registration.waiting_for_image_personality_input.set()
    else:
        await state.update_data(personality_image=bot_image)
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(InlineKeyboardButton("Да", callback_data="reg_voice_custom"),
               InlineKeyboardButton("Нет", callback_data="reg_voice_default"))
        await bot.send_message(callback_query.from_user.id, "🔊 Хочешь задать свой характер для голосовых сообщений?", reply_markup=kb)
        await Registration.waiting_for_voice_choice.set()
    await callback_query.answer()

@dp.message_handler(state=Registration.waiting_for_image_personality_input, content_types=types.ContentTypes.TEXT)
async def reg_image_personality_input(message: types.Message, state: FSMContext):
    await state.update_data(personality_image=message.text.strip())
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("Да", callback_data="reg_voice_custom"),
           InlineKeyboardButton("Нет", callback_data="reg_voice_default"))
    await message.reply("🔊 Хочешь задать свой характер для голосовых сообщений?", reply_markup=kb)
    await Registration.waiting_for_voice_choice.set()

@dp.callback_query_handler(lambda c: c.data=="reg_voice_default", state=Registration.waiting_for_voice_choice)
async def reg_voice_default(callback_query: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    _register_user(callback_query.from_user.id, data, bot_voice)
    await finish_registration(callback_query.from_user.id)
    await state.finish()
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data=="reg_voice_custom", state=Registration.waiting_for_voice_choice)
async def reg_voice_custom_q(callback_query: types.CallbackQuery, state: FSMContext):
    await bot.send_message(callback_query.from_user.id, "✍️ Опиши, каким должен быть мой голосовой стиль:")
    await Registration.waiting_for_voice_personality.set()
    await callback_query.answer()

@dp.message_handler(state=Registration.waiting_for_voice_personality, content_types=types.ContentTypes.TEXT)
async def reg_voice_personality(message: types.Message, state: FSMContext):
    data = await state.get_data()
    _register_user(message.from_user.id, data, message.text.strip())
    await finish_registration(message.from_user.id)
    await state.finish()

# вспомогательные функции
def _register_user(uid_int, data, voice_personality):
    uid = str(uid_int)
    users[uid] = {
        "name": data["name"],
        "personality_text": data.get("personality_text", bot_personality),
        "personality_image": data.get("personality_image", bot_image),
        "personality_voice": voice_personality,
        "reg_date": datetime.now().isoformat(),
        "text_count":0, "image_count":0, "voice_count":0,
        "admin":False, "banned":False, "web_search":False
    }
    save_users(users)

async def finish_registration(uid_int):
    uid = str(uid_int)
    main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
    main_menu.add(KeyboardButton("👤 Профиль"))
    main_menu.add(KeyboardButton("💬 Чаты"))
    # если нужно админ-меню сразу показывать:
    if is_admin(int(uid)):
        main_menu.add(KeyboardButton("🛡️ Админ панель"))
    await bot.send_message(
        uid_int,
        f"✨ Регистрация завершена, {users[uid]['name']}!",
        reply_markup=main_menu
    )

async def finish_start_for_existing(message: types.Message, state: FSMContext, **kwargs):
    uid = str(message.from_user.id)
    name = users.get(uid, {}).get("name", "Пользователь")
    uid = str(message.from_user.id)
    if uid in users:
        users[uid]["current_chat"] = None
    print(chromium_executable())
    greeting_text = (
        f"🎉 Приветствую тебя, {name}!\n\n"
        "Я — Шмыгза, твой личный помощник.\n\n"
        "🛠️ Со мной ты можешь делать всё, что захочешь:\n"
        "💬 Пиши сообщения, отправляй голосовые сообщения, создавай изображения, и генерируй видео.\n\n"
    )
    main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
    main_menu.add(KeyboardButton("👤 Профиль"))
    main_menu.add(KeyboardButton("💬 Чаты"))
    if is_admin(message.from_user.id):
        main_menu.add(KeyboardButton("🛡️ Админ панель"))
    await bot.send_sticker(message.chat.id, SETTINGS["sticker_welcome"])
    await message.reply(greeting_text, reply_markup=main_menu)
    await state.finish()


@dp.callback_query_handler(lambda c: c.data in ["enable_web_search", "disable_web_search"])
async def toggle_web_search(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    if uid in users:
        if callback_query.data == "enable_web_search":
            users[uid]["web_search"] = True
            await bot.send_message(callback_query.from_user.id, "Поиск в интернете включён.")
        else:
            users[uid]["web_search"] = False
            await bot.send_message(callback_query.from_user.id, "Поиск в интернете отключён.")
        save_users(users)
    else:
        await bot.send_message(callback_query.from_user.id, "Сначала пройдите регистрацию.")
    await callback_query.answer()

@dp.message_handler(state=Registration.waiting_for_image_personality, content_types=types.ContentTypes.TEXT)
async def process_image_personality(message: types.Message, state: FSMContext):
    data = await state.get_data()
    uid = str(message.from_user.id)
    users[uid] = {
        "name":                data["name"],
        "personality_text":    data.get("personality_text", bot_personality),
        "personality_image":   message.text.strip(),
        "personality_voice":   bot_voice,              # временно дефолт
        "reg_date":            datetime.now().isoformat(),
        "text_count":          0,
        "voice_count":         0,
        "image_count":         0,
        "admin":               False,
        "banned":              False,
        "web_search":          False,
    }
    save_users(users)

    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("Нет", callback_data="voice_personality_default"),
        InlineKeyboardButton("Да", callback_data="voice_personality_customc"),
    )
    kb.add(InlineKeyboardButton("❌ Отменить", callback_data="cancel_edit"))
    await message.reply("🔊 Хочешь задать свой характер для голосовых сообщений?", reply_markup=kb)
    await Registration.waiting_for_voice_choice.set()
    
@dp.callback_query_handler(lambda c: c.data=="voice_personality_default", state=Registration.waiting_for_voice_choice)
async def voice_personality_default(callback_query: types.CallbackQuery, state: FSMContext):
    uid = str(callback_query.from_user.id)
    users[uid]["personality_voice"] = bot_voice
    save_users(users)

    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add(KeyboardButton("👤 Профиль"))
    await bot.send_message(uid, f"✨ Всё готово, {users[uid]['name']}!", reply_markup=kb)
    await state.finish()
    await callback_query.answer()

# 4) Если выбрали свой — спрашиваем текстом (с кнопкой ❌ Отменить)
@dp.callback_query_handler(lambda c: c.data=="voice_personality_custom", state=Registration.waiting_for_voice_choice)
async def voice_personality_custom_prompt(callback_query: types.CallbackQuery, state: FSMContext):
    await send_prompt(callback_query.from_user.id, "🔊 Введите свой голосовой характер для генерации:")
    await Registration.waiting_for_voice_personality.set()
    await callback_query.answer()
@dp.message_handler(state=Registration.waiting_for_voice_personality, content_types=types.ContentTypes.TEXT)
async def process_voice_personality(message: types.Message, state: FSMContext):
    uid = str(message.from_user.id)
    users[uid]["personality_voice"] = message.text.strip()
    save_users(users)

    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add(KeyboardButton("👤 Профиль"))
    await message.reply(f"✨ Всё готово, {users[uid]['name']}!", reply_markup=kb)
    await state.finish()

@dp.message_handler(state=Registration.waiting_for_image_personality, content_types=types.ContentTypes.TEXT)
async def process_custom_image_personality(message: types.Message, state: FSMContext):
    personality_image = message.text.strip()
    data = await state.get_data()
    name = data.get("name")
    personality_text = data.get("personality_text", bot_personality)
    reg_date = datetime.datetime.now().isoformat()
    users[str(message.from_user.id)] = {
        "name": name,
        "personality_text": personality_text,
        "personality_image": personality_image,
        "personality_voice":   bot_voice,
        "reg_date": reg_date,
        "text_count": 0,
        "voice_count": 0,
        "image_count": 0,
        "admin": False,      # Новое поле: по умолчанию пользователь не является администратором
        "banned": False,      # Новое поле: пользователь не забанен
        "web_search": False
    }
    save_users(users)
    main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
    main_menu.add(KeyboardButton("👤 Профиль"))
    await message.reply(
        f"✨ Всё готово, {name}!\n\n"
        "Теперь ты можешь общаться со мной, отправлять голосовые сообщения и генерировать изображения.",
        reply_markup=main_menu
    )
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "text_personality_default")
async def text_personality_default_handler(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    # Обновляем значение характера для текста на стандартное (например, bot_personality)
    users[uid]["personality_text"] = bot_personality  
    save_users(users)
    await bot.send_message(callback_query.from_user.id, "Текстовый характер сброшен на стандартный.")
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data in ["personality_text_yes", "personality_text_no"], state=Registration.waiting_for_text_personality_decision)
async def process_text_personality_decision(callback_query: types.CallbackQuery, state: FSMContext):
    decision = callback_query.data
    if decision == "personality_text_yes":
        await bot.send_message(
            callback_query.from_user.id,
            "✍️ Опиши, пожалуйста, каким ты хочешь видеть мой характер для текстовой генерации!\n\n"
            "Например:\n«Ты быстрый, энергичный и всегда готов помочь!»"
        )
        await Registration.waiting_for_text_personality.set()
    else:
        # Если пользователь отказывается, используем стандартный характер для текста
        await state.update_data(personality_text=bot_personality)
        # Предлагаем выбрать характер для изображений
        keyboard = InlineKeyboardMarkup(row_width=2)
        keyboard.add(
            InlineKeyboardButton("Да", callback_data="personality_image_yes"),
            InlineKeyboardButton("Нет", callback_data="personality_image_no")
        )
        await bot.send_message(
            callback_query.from_user.id,
            "👌 Отлично!\n\n"
            "Я буду использовать стандартный характер для общения.\n\n"
            "А теперь выбери: хочешь задать свой характер для генерации изображений?",
            reply_markup=keyboard
        )
        # Переходим к выбору характера для изображений
        await Registration.waiting_for_image_personality.set()
    await callback_query.answer()

@dp.message_handler(state=Registration.waiting_for_text_personality, content_types=types.ContentTypes.TEXT)
async def process_custom_text_personality(message: types.Message, state: FSMContext):
    custom_personality = message.text.strip()
    await state.update_data(personality_text=custom_personality)
    await message.reply(
                "🚀 Почти готово!\n\n"
                "Теперь придумай для меня стиль рисования.\n\n"
                "Например: «Реалистичные картины с яркими красками» или «Мультяшный мир мечты» 🎨"
            )
    await Registration.waiting_for_image_personality.set()

@dp.message_handler(state=Registration.waiting_for_image_personality, content_types=types.ContentTypes.TEXT)
async def process_image_personality(message: types.Message, state: FSMContext):
    personality_image = message.text.strip()
    data = await state.get_data()
    name = data.get("name")
    personality_text = data.get("personality_text", bot_personality)
    reg_date = datetime.datetime.now().isoformat()
    users[str(message.from_user.id)] = {
        "name": name,
        "personality_text": personality_text,
        "personality_image": personality_image,
        "reg_date": reg_date,
        "text_count": 0,
        "voice_count": 0,
        "image_count": 0,
        "admin": False,      # Новое поле: по умолчанию пользователь не является администратором
        "banned": False,      # Новое поле: пользователь не забанен
        "web_search": False
    }
    save_users(users)
    main_menu = ReplyKeyboardMarkup(resize_keyboard=True)
    main_menu.add(KeyboardButton("👤 Профиль"))
    await message.reply(
        f"✨ Всё готово, {name}!\n\n"
        "Теперь ты можешь говорить со мной, отправлять голосовые сообщения и создавать удивительные изображения.\n\n"
        "Давай начнём наше путешествие в мир творчества! 🎨🚀",
        reply_markup=main_menu
    )
    await state.finish()
    
@dp.callback_query_handler(lambda c: c.data == "start_registration")
async def handle_start_registration(callback_query: types.CallbackQuery, state: FSMContext):
    await cmd_start(callback_query.message, state)
    await callback_query.answer()
# ----------------- Профиль и редактирование профиля -----------------
@dp.message_handler(lambda message: message.text.strip() == "👤 Профиль")
@require_subscription
async def show_profile(message: types.Message, state: FSMContext, **kwargs):
    if message.chat.type != 'private':
        return await message.reply("В личку бота.")

    uid = str(message.from_user.id)
    if uid not in users:
        kb = InlineKeyboardMarkup().add(
            InlineKeyboardButton("Регистрация", callback_data="start_registration")
        )
        return await message.reply("Не зарегистрированы.", reply_markup=kb)
    uid = str(message.from_user.id)
    if uid in users:
        users[uid]["current_chat"] = None

    # Клавиатура: 3 сверху, одна снизу
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("✏️ Редактировать профиль", callback_data="edit_profile"),
        InlineKeyboardButton("👩‍💻 Тех поддержка", callback_data="tech_support"),
        InlineKeyboardButton("🗑️ Удалить аккаунт", callback_data="delete_account")
    )
    kb.add(InlineKeyboardButton("🔙 Назад", callback_data="exit_menu"))

    await bot.send_sticker(message.chat.id, SETTINGS["sticker_profile"])

    user = users.get(uid, {})
    reg = datetime.fromisoformat(user.get("reg_date", datetime.now().isoformat()))
    delta_text = format_timedelta(datetime.now() - reg)

    name = user.get("name", "Пользователь")
    text_count = user.get("text_count", 0)
    voice_count = user.get("voice_count", 0)
    image_count = user.get("image_count", 0)

    profile_text = (
        f"🎯 <b>Профиль пользователя</b>\n"
        f" 👤 <b>Имя:</b> <code>{name}</code>\n"
        f" 📅 <b>С регистрации прошло:</b> <code>{delta_text}</code>\n\n\n"
        f"📊 <b>Статистика активности</b>\n\n"
        f"✍️ <b>Запросов текстовой генерации:</b> <code>{text_count:,}</code>\n"
        f"🎤 <b>Запросов голосовой генерации:</b> <code>{voice_count:,}</code>\n"
        f"🖼 <b>Запросов генерации изображений:</b> <code>{image_count:,}</code>"
    )


    await bot.send_message(
        message.chat.id,
        profile_text,
        parse_mode=types.ParseMode.HTML,
        reply_markup=kb
    )
@dp.callback_query_handler(lambda c: c.data == "toggle_search_menu")
async def show_toggle_search_menu(callback_query: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton("🔍Включить поиск", callback_data="enable_web_search"),
        InlineKeyboardButton("🔍Отключить поиск", callback_data="disable_web_search"),
        InlineKeyboardButton("🔙 Назад", callback_data="back_to_profile")
    )
    await bot.edit_message_text("Выберите настройку поиска в интернете:", 
                                chat_id=callback_query.message.chat.id,
                                message_id=callback_query.message.message_id,
                                reply_markup=keyboard)
    await callback_query.answer()
    
@dp.callback_query_handler(lambda c: c.data == "back_to_profile")
async def back_to_profile_handler(c: types.CallbackQuery):
    uid = str(c.from_user.id)
    user = users.get(uid)
    if not user:
        kb = InlineKeyboardMarkup().add(
            InlineKeyboardButton("Регистрация", callback_data="start_registration")
        )
        await bot.send_message(uid, "Не зарегистрированы.", reply_markup=kb)
        return await c.answer()

    now = datetime.now()
    delta_text = format_timedelta(now - datetime.fromisoformat(user["reg_date"]))
    profile_text = (
        f"👤 **Профиль пользователя: {user['name']}**\n\n"
        f"🕒 **Время с регистрации:** {delta_text}\n\n"
        f"ℹ️ Основная информация\n\n"
        f"✍️ **Текстовых запросов:** {user.get('text_count', 0):,}\n"
        f"🎤 **Голосовых запросов:** {user.get('voice_count', 0):,}\n"
        f"🖼 **Генераций изображений:** {user.get('image_count', 0):,}"
    )
    kb = InlineKeyboardMarkup(row_width=3).add(
        InlineKeyboardButton("✏️ Редактировать профиль", callback_data="edit_profile"),
        InlineKeyboardButton("🗑️ Удалить аккаунт", callback_data="delete_account"),
        InlineKeyboardButton("🔙 Назад", callback_data="exit_menu")
    )
    await bot.edit_message_text(profile_text, chat_id=c.message.chat.id,
                                message_id=c.message.message_id,
                                parse_mode=ParseMode.MARKDOWN,
                                reply_markup=kb)
    await c.answer()

@dp.callback_query_handler(lambda c: c.data == "edit_profile")
async def edit_profile_menu(callback_query: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(InlineKeyboardButton("📝Изменить имя", callback_data="edit_name"))
    keyboard.add(InlineKeyboardButton("💬Изменить характер для текста", callback_data="edit_text_personality"))
    keyboard.add(InlineKeyboardButton("🎨Изменить характер для изображений", callback_data="edit_image_personality"))
    keyboard.add(InlineKeyboardButton("🔊Изменить голосовой характер", callback_data="edit_voice_personality"))
    keyboard.add(InlineKeyboardButton("🔍Поиск информации", callback_data="toggle_search_menu"))
    keyboard.add(InlineKeyboardButton("🔙 Назад", callback_data="back_to_profile"))
    await bot.edit_message_text("Выберите, что хотите изменить:", 
                                chat_id=callback_query.message.chat.id,
                                message_id=callback_query.message.message_id,
                                reply_markup=keyboard)
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "edit_name")
async def edit_name_user(callback_query: types.CallbackQuery):
    # Используем send_prompt вместо bot.send_message
    await send_prompt(callback_query.from_user.id, "Введите новое имя:")
    await EditProfile.waiting_for_new_name.set()
    await callback_query.answer()

@dp.message_handler(state=EditProfile.waiting_for_new_name, content_types=types.ContentTypes.TEXT)
async def process_new_name_user(message: types.Message, state: FSMContext):
    new_name = message.text.strip()
    uid = str(message.from_user.id)
    users[uid]["name"] = new_name
    save_users(users)
    await message.reply(f"Имя изменено на: {new_name}")
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "edit_text_personality")
async def edit_text_personality_user(callback_query: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(
        InlineKeyboardButton("Ввести новое описание", callback_data="text_personality_custom"),
        InlineKeyboardButton("Сбросить на стандартный", callback_data="text_personality_default"),
        InlineKeyboardButton("🔙 Назад", callback_data="back_to_profile")
    )
    await bot.edit_message_text("Выберите действие для текстового характера:",
                                chat_id=callback_query.message.chat.id,
                                message_id=callback_query.message.message_id,
                                reply_markup=keyboard)
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "text_personality_default")
async def text_personality_default_handler(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    # Обновляем значение характера для текста на стандартное (например, bot_personality)
    users[uid]["personality_text"] = bot_personality  
    save_users(users)
    await bot.send_message(callback_query.from_user.id, "Текстовый характер сброшен на стандартный.")
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "edit_voice_personality")
async def edit_voice_personality(callback_query: types.CallbackQuery):
    await send_prompt(
        callback_query.from_user.id,
        "Введите новый голосовой характер для генерации:"
    )
    await EditProfile.waiting_for_new_voice_personality.set()
    await callback_query.answer()

@dp.message_handler(state=EditProfile.waiting_for_new_voice_personality, content_types=types.ContentTypes.TEXT)
async def process_new_voice_personality(message: types.Message, state: FSMContext):
    uid = str(message.from_user.id)
    users[uid]["personality_voice"] = message.text.strip()
    save_users(users)
    await message.reply("✅ Голосовой характер сохранён.")
    await state.finish()
@dp.callback_query_handler(lambda c: c.data == "edit_image_personality")
async def edit_image_personality_user(callback_query: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(
        InlineKeyboardButton("Ввести новое описание", callback_data="image_personality_custom"),
        InlineKeyboardButton("Сбросить на стандартный", callback_data="image_personality_default"),
        InlineKeyboardButton("🔙 Назад", callback_data="back_to_profile")
    )
    await bot.edit_message_text("Выберите действие для характера изображений:",
                                chat_id=callback_query.message.chat.id,
                                message_id=callback_query.message.message_id,
                                reply_markup=keyboard)
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "text_personality_custom")
async def text_personality_custom_handler(callback_query: types.CallbackQuery):
    """
    Запрашивает у пользователя ввод нового описания характера для текстовой генерации
    и переводит состояние в ожидание текста.
    """
    # Используем send_prompt, чтобы к клавиатуре автоматически добавилась кнопка ❌ Отменить
    await send_prompt(
        callback_query.from_user.id,
        "Введите новое описание характера для текстовой генерации, например:\n«Ты быстрый, энергичный и всегда готов помочь!»"
    )
    # Переходим в состояние ожидания ввода пользовательского текстового характера
    await EditProfile.waiting_for_new_text_personality.set()
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "text_personality_default")
async def text_personality_default_handler(callback_query: types.CallbackQuery):
    """
    Сбрасывает текстовый характер пользователя на стандартный (bot_personality).
    """
    uid = str(callback_query.from_user.id)
    users[uid]["personality_text"] = bot_personality
    save_users(users)
    await bot.send_message(callback_query.from_user.id, "Текстовый характер сброшен на стандартный.")
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "image_personality_custom")
async def image_personality_custom_handler(callback_query: types.CallbackQuery):
    await send_prompt(callback_query.from_user.id,
                      "Введите новое описание характера для генерации изображений,\nнапример:\n«Стиль реализма с яркими красками...»")
    await EditProfile.waiting_for_new_image_personality.set()
    await callback_query.answer()

@dp.callback_query_handler(lambda c: c.data == "image_personality_default")
async def image_personality_default_handler(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    users[uid]["personality_image"] = bot_image  # Сбрасываем на стандартное значение (bot_image)
    save_users(users)
    await bot.send_message(callback_query.from_user.id, "Характер изображений сброшен на стандартный.")
    await callback_query.answer()
@dp.callback_query_handler(lambda c: c.data == "image_personality_default")
async def image_personality_default_handler(callback_query: types.CallbackQuery):
    uid = str(callback_query.from_user.id)
    users[uid]["personality_image"] = bot_image  # Сбрасываем на стандартное значение (bot_image)
    save_users(users)
    await bot.send_message(callback_query.from_user.id, "Характер изображений сброшен на стандартный.")
    await callback_query.answer()

@dp.message_handler(state=EditProfile.waiting_for_new_text_personality, content_types=types.ContentTypes.TEXT)
async def process_new_text_personality_user(message: types.Message, state: FSMContext):
    new_text = message.text.strip()
    uid = str(message.from_user.id)
    users[uid]["personality_text"] = new_text
    save_users(users)
    await message.reply("Описание характера для текстовой генерации успешно обновлено.")
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "edit_image_personality")
async def edit_image_personality_user(callback_query: types.CallbackQuery):
    await send_prompt(
        callback_query.from_user.id,
        "Введите новое описание характера для генерации изображений,\nнапример:\n«Стиль реализма с живыми красками...»"
    )
    await EditProfile.waiting_for_new_image_personality.set()
    await callback_query.answer()

@dp.message_handler(state=EditProfile.waiting_for_new_image_personality, content_types=types.ContentTypes.TEXT)
async def process_new_image_personality_user(message: types.Message, state: FSMContext):
    new_image = message.text.strip()
    uid = str(message.from_user.id)
    users[uid]["personality_image"] = new_image
    save_users(users)
    await message.reply("Описание характера для генерации изображений успешно обновлено.")
    await state.finish()

@dp.message_handler(lambda msg: msg.text and msg.text.lower().endswith("видео"))
async def video_generation_handler(message: types.Message):
    # Стикер загрузки
    await message.answer_sticker(config.STICKER_IMAGE)

    prompt = message.text[:-len("видео")].strip()
    if not prompt:
        await message.reply("Укажите описание перед словом 'видео'.")
        return

    if not HF_API_KEY:
        await message.reply("❌ Видео API ключ не задан. Обратитесь к администратору.")
        return

    user_id = message.from_user.id

    # проверяем не в процессе ли уже пользователь
    if user_in_progress.get(user_id):
        await message.reply("⏳ Пожалуйста, дождитесь завершения предыдущей генерации.")
        return

    try:
        user_in_progress[user_id] = True

        client = AsyncClient(provider=HuggingFaceMedia, api_key=HF_API_KEY)
        video_models = client.models.get_video()
        if not video_models:
            await message.reply("❌ Нет доступных видео-моделей.")
            return

        resp = await client.media.generate(
            model=video_models[0], prompt=prompt, response_format="url"
        )
        video_url = resp.data[0].url

        await bot.send_video(chat_id=message.chat.id, video=video_url)

    except Exception as e:
        logger.error(f"Ошибка генерации видео: {e}")
        await message.reply("❌ Ошибка при генерации видео. Попробуйте позже.")

    finally:
        user_in_progress[user_id] = False

# ----------------- Генерация изображений (команда по ключевым словам) -----------------
async def refine_prompt(user_id: int, raw_prompt: str) -> str:
    """
    Преобразует пользовательский промт в чистый английский запрос для генерации изображения.
    Всегда использует модель o3-mini для перефразирования.
    Без стикеров, без LOADING, без THINK — просто GPT-вызов.
    """
    client = Client()

    # Системное сообщение с персональностью пользователя
    personality = get_user_personality_text(user_id)
    base_messages = [
        {"role": "system", "content": personality},
        {"role": "user", "content":
            f"Make from the following prompt for image generation a clean, concise prompt "
            f"in English without extra words: {raw_prompt}"
        }
    ]

    try:
        # Принудительно используем o3-mini
        response = await asyncio.to_thread(lambda:
            client.chat.completions.create(
                model="o3-mini",
                messages=base_messages,
                web_search=False,
                provider_kwargs={
                    "browser_executable_path": os.environ["CHROME_EXECUTABLE_PATH"]
                }
            )
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        logger.error(f"Ошибка в refine_prompt с o3-mini: {e}")
        # Если не удалось, возвращаем исходный текст
        return raw_prompt

@dp.message_handler(
    lambda message: any(message.text.lower().startswith(prefix) for prefix in (
        "сгенерируй", "создай", "нарисуй", "изобрази", "сделай картинку", "получи изображение"
    )),
    state="*"
)
@require_subscription
async def image_generation_text_handler(message: types.Message, state: FSMContext, **kwargs):
    user_id = message.from_user.id
    text = message.text.strip()
    prefixes = (
        "сгенерируй", "создай", "нарисуй",
        "изобрази", "сделай картинку", "получи изображение"
    )
    
    # 1. Вытаскиваем промт
    raw_prompt = None
    for p in prefixes:
        if text.lower().startswith(p):
            raw_prompt = text[len(p):].strip()
            break
    if not raw_prompt:
        await message.reply("Пожалуйста, укажите описание после ключевого слова.")
        return

    if user_in_progress.get(user_id):
        await message.reply("Ваш предыдущий запрос обрабатывается. Пожалуйста, подождите.")
        return
    user_in_progress[user_id] = True

    try:
        # 2. Получаем чистый английский промт — без THINK/LOADING
        await bot.send_sticker(message.chat.id, SETTINGS["sticker_image"])
        prompt_en = await refine_prompt(user_id, raw_prompt)

        # 3. Генерация картинки (до 5 попыток)
        image_url = None
        for _ in range(5):
            image_url = await generate_image(prompt_en)
            if image_url:
                break
            await asyncio.sleep(2)

        if not image_url:
            await message.reply(
                "Не удалось сгенерировать изображение после нескольких попыток. Попробуйте позже."
            )
            return

        # 4. Сохраняем в историю
        image_histories[user_id] = {
            "prompt": prompt_en,
            "urls":   [image_url],
            "index":  0,
        }
        update_user_stat(user_id, "image_count")

        # 5. Отправляем изображение
        await bot.send_photo(
            chat_id=message.chat.id,
            photo=image_url,
            caption="Картинка готова!\n\nИспользуйте кнопки ⬅️ и ➡️, чтобы листать варианты",
            reply_markup=nav_kb("image")
        )

    except Exception as e:
        logger.error(f"Ошибка в обработчике генерации изображения: {e}")
        await bot.send_sticker(message.chat.id, SETTINGS["sticker_error"])
        await message.reply(f"Произошла ошибка при генерации изображения: {e}")

    finally:
        user_in_progress[user_id] = False

# ----------------- Текстовые запросы и генерация голоса -----------------
# Обработчик для кнопки на ReplyKeyboard "Чаты"
@dp.message_handler(lambda message: message.chat.type == 'private' and message.text and message.text.strip() in ("💬 Чаты", "Чаты"))
@require_subscription
async def chats_menu_via_replykb(message: types.Message, state: FSMContext, **kwargs):
    uid = str(message.from_user.id)
    if uid not in users:
        kb = InlineKeyboardMarkup().add(
            InlineKeyboardButton("Пройти регистрацию", callback_data="start_registration")
        )
        await message.reply("Вы не зарегистрированы. Пожалуйста, пройдите регистрацию.", reply_markup=kb)
        return

    kb = build_chats_kb(uid, include_delete=False)
    await bot.send_message(
        message.chat.id,
        "💬 Чаты — здесь вы можете создать отдельные чаты для общения с ИИ.\n\n"
        "Нажмите «Создать чат», чтобы начать. Чтобы удалить чат — нажмите «Удалить чат» ниже.",
        reply_markup=kb
    )
@dp.message_handler(
    lambda message: (
        message.chat.type == 'private'
        or (message.chat.type != 'private' and message.text.startswith('!'))
    ),
    state="*"
)
# ─────────────── ask_bot ─────────────────
@dp.message_handler(content_types=types.ContentTypes.TEXT)
@require_subscription
async def ask_bot(message: types.Message, state: FSMContext, **kwargs):
    uid = str(message.from_user.id)
    if uid not in users:
        kb = InlineKeyboardMarkup().add(InlineKeyboardButton("Пройти регистрацию", callback_data="start_registration"))
        await message.reply("Вы не зарегистрированы. Пожалуйста, пройдите регистрацию.", reply_markup=kb if message.chat.type=='private' else None)
        return

    user_id = message.from_user.id
    query = message.text.strip()
    if message.chat.type != 'private' and query.startswith('!'):
        query = query[1:].strip()

    # Проверка: пользователь должен находиться в чате, чтобы обращаться к ИИ
    current_chat = users.get(uid, {}).get("current_chat")
    if not current_chat:
        keyboard = InlineKeyboardMarkup().add(
            InlineKeyboardButton("💬 Чаты", callback_data="open_chats")
        )
        await message.reply(
            "Вы не находитесь в чате. Чтобы начать работу с ИИ,\n"
            "нажмите кнопку ниже, чтобы перейти в чаты",
            reply_markup=keyboard
        )
        return

    # Проверка на текущую обработку запроса
    if user_in_progress.get(user_id):
        await message.reply("Ваш предыдущий запрос обрабатывается. Пожалуйста, подождите.")
        return

    # Устанавливаем блокировку и запускаем авторазблокировку
    user_in_progress[user_id] = True

    async def auto_unblock(uid_int, message_obj):
        try:
            await asyncio.sleep(300)  # 5 минут
            if user_in_progress.get(uid_int):
                user_in_progress[uid_int] = False
                await bot.send_message(message_obj.chat.id, "⚠️ Ответ от ИИ не был получен за 5 минут. Попробуйте снова.")
        except asyncio.CancelledError:
            return

    unblock_task = asyncio.create_task(auto_unblock(user_id, message))

    try:
        # Восстанавливаем контекст из истории чата (если есть), иначе читаем общий лог
        chat_history = users.get(uid, {}).get("chats", {}).get(current_chat, {}).get("history", [])
        # Преобразуем в формат сообщений для модели
        ctx = []
        for item in chat_history[-50:]:
            role = "user" if item.get("from") == "user" else "assistant"
            ctx.append({"role": role, "content": item.get("text", "")})
        # Если нет истории чата — используем общий лог
        if not ctx:
            ctx = read_chat_log(user_id)[-50:]

        name = users[uid].get("name", "Пользователь")
        greeting = {"role": "system", "content": f"Привет, меня зовут {name}!"}

        # ——— голосовой режим ———
        if query.lower().endswith("голос"):
            prompt = query[:-4].strip()
            if not prompt:
                return await message.reply("Укажите текст перед словом 'голос'.")

            # ask_gpt покажет VOICE→LOADING, вернёт текст
            text_answer = await ask_gpt(user_id, prompt, [greeting] + ctx, message=message, sticker_type="VOICE")
            # Сохранение истории в чате
            users.setdefault(uid, {}).setdefault("chats", {}).setdefault(current_chat, {}).setdefault("history", [])
            users[uid]["chats"][current_chat]["history"].append({
                "from": "user",
                "text": prompt,
                "ts": datetime.now().isoformat()
            })
            users[uid]["chats"][current_chat]["history"].append({
                "from": "bot",
                "text": text_answer,
                "ts": datetime.now().isoformat()
            })
            save_users(users)

            voice_audio = generate_voice(text_answer)
            if voice_audio:
                await message.reply_voice(InputFile(voice_audio, filename="response.mp3"))
                update_user_stat(user_id, "voice_count")
            else:
                await message.reply("Ошибка генерации голосового сообщения.")
            return

        # ——— текстовый режим ———
        answer = await ask_gpt(user_id, query, [greeting] + ctx, message=message, sticker_type="THINK")

        # Сохраняем в историю чата
        users.setdefault(uid, {}).setdefault("chats", {}).setdefault(current_chat, {}).setdefault("history", [])
        users[uid]["chats"][current_chat]["history"].append({
            "from": "user",
            "text": query,
            "ts": datetime.now().isoformat()
        })
        users[uid]["chats"][current_chat]["history"].append({
            "from": "bot",
            "text": answer,
            "ts": datetime.now().isoformat()
        })
        save_users(users)

        # Сохраняем общий лог и статистику
        text_histories[user_id] = {
            "prompt": query,
            "responses": [answer],
            "index": 0
        }
        save_chat_log(user_id, message, answer)
        update_user_stat(user_id, "text_count")

        # Разбиваем на HTML-чанки и отправляем
        content = apply_custom_tags(answer)
        parts = [content[i:i+4000] for i in range(0, len(content), 4000)]
        for chunk in parts[:-1]:
            await bot.send_message(message.chat.id, chunk, parse_mode=ParseMode.HTML)
        await bot.send_message(message.chat.id, parts[-1], parse_mode=ParseMode.HTML, reply_markup=nav_kb("text"))

    except Exception as e:
        logger.error(f"ask_bot error: {e}")
        # при ошибке удаляем все старые стикеры и показываем ERROR
        await bot.send_sticker(message.chat.id, SETTINGS["sticker_error"])
        await message.reply(f"Произошла ошибка: {e}")

    finally:
        # Отменяем задачу авторазблокировки, если она ещё не сработала
        try:
            if 'unblock_task' in locals() and not unblock_task.done():
                unblock_task.cancel()
        except Exception:
            pass
        user_in_progress[user_id] = False


@dp.callback_query_handler(lambda c: c.data.startswith("nav_"))
async def navigation(callback_query: types.CallbackQuery):
    # 1) Подтверждаем приём и показываем загрузку
    await callback_query.answer()
    await bot.send_sticker(callback_query.message.chat.id, SETTINGS["sticker_loading"])

    # 2) Разбираем, что нужно листать
    _, kind, direction = callback_query.data.split("_")
    uid     = callback_query.from_user.id
    chat_id = callback_query.message.chat.id
    msg_id  = callback_query.message.message_id

    # 3) Удаляем старое сообщение
    try:
        await bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except:
        pass

    if kind == "text":
        # ... текстовая логика без изменений ...
        hist = text_histories.get(uid)
        if not hist:
            return

        idx = hist["index"] + (1 if direction=="next" else -1)
        idx = max(0, idx)
        if direction=="next" and idx >= len(hist["responses"]):
            new_txt = await ask_gpt(uid, hist["prompt"], read_chat_log(uid)[-50:])
            hist["responses"].append(new_txt)
        hist["index"] = idx

        # Отправляем текст по частям, кнопки под последним
        content = apply_custom_tags(hist["responses"][idx])
        parts = split_html_preserve_tags(content)
        for chunk in parts[:-1]:
            await bot.send_message(chat_id=chat_id, text=chunk, parse_mode=ParseMode.HTML)
        await bot.send_message(
            chat_id=chat_id,
            text=parts[-1],
            parse_mode=ParseMode.HTML,
            reply_markup=nav_kb("text")
        )

    else:  # kind == "image"
        hist = image_histories.get(uid)
        if not hist:
            return

        idx = hist["index"] + (1 if direction=="next" else -1)
        idx = max(0, idx)
        if direction=="next" and idx >= len(hist["urls"]):
            new_url = await generate_image(hist["prompt"])
            hist["urls"].append(new_url)
        hist["index"] = idx

        url = hist["urls"][idx]
        caption = "Картинка готова!\n\nИспользуйте кнопки ⬅️ и ➡️, чтобы листать варианты"

        await bot.send_photo(
            chat_id=chat_id,
            photo=url,
            caption=caption,
            reply_markup=nav_kb("image")
        )
# ----------------- Запуск бота -----------------
if __name__ == '__main__':
    print("-------------------------------------------------------------------")
    print("------------------------БОТ УСПЕШНО ЗАПУЩЕН------------------------")
    print("-------------------------------------------------------------------")

async def on_startup(dispatcher):
    asyncio.create_task(schedule_reboot())  # если у тебя есть такая функция
    await notify_restart()

# Запуск бота
executor.start_polling(
    dp,
    skip_updates=True,
    on_startup=on_startup
)