import asyncio
import logging
import sqlite3
from datetime import datetime
import os
import sys
import random
import shutil
from pathlib import Path
from typing import Optional, Dict
import threading

# Устанавливаем цикл событий ДО импорта pyrogram
try:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
except:
    pass

# Теперь импортируем pyrogram
try:
    import pyrogram
    from pyrogram import Client as PyroClient
    PYROGRAM_AVAILABLE = True
    print("✅ Pyrogram загружен")
except ImportError:
    PYROGRAM_AVAILABLE = False
    print("❌ Pyrogram не установлен. Установите: pip install pyrogram tgcrypto")
    sys.exit(1)

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from telethon import TelegramClient, errors
from telethon.sessions import StringSession
from telethon import events
from telethon.tl.types import Channel, Chat, User
from dotenv import load_dotenv

# Загрузка переменных окружения
load_dotenv()

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# Конфигурация
BOT_TOKEN = os.getenv('BOT_TOKEN')
API_ID = os.getenv('API_ID')
API_HASH = os.getenv('API_HASH')
ADMIN_IDS = []
admin_ids_str = os.getenv('ADMIN_IDS', '')
if admin_ids_str:
    ADMIN_IDS = [int(id.strip()) for id in admin_ids_str.split(',') if id.strip()]

if not BOT_TOKEN or not API_ID or not API_HASH:
    logger.error("Проверьте .env файл! Должны быть BOT_TOKEN, API_ID, API_HASH")
    sys.exit(1)

# Инициализация бота
bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# ========== БАЗА ДАННЫХ ==========
class Database:
    def __init__(self):
        self.conn = sqlite3.connect('bot.db', check_same_thread=False)
        self.cursor = self.conn.cursor()
        self.init_db()
    
    def init_db(self):
        # Аккаунты
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone TEXT UNIQUE,
                session_string TEXT,
                is_active INTEGER DEFAULT 1,
                is_banned INTEGER DEFAULT 0,
                last_check TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Чаты
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT UNIQUE,
                title TEXT,
                username TEXT,
                chat_type TEXT,
                is_active INTEGER DEFAULT 1,
                requires_subscription INTEGER DEFAULT 0,
                custom_cooldown INTEGER DEFAULT 5,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Подписки
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS account_chats (
                account_id INTEGER,
                chat_id INTEGER,
                is_joined INTEGER DEFAULT 0,
                last_check TIMESTAMP,
                FOREIGN KEY (account_id) REFERENCES accounts(id),
                FOREIGN KEY (chat_id) REFERENCES chats(id),
                PRIMARY KEY (account_id, chat_id)
            )
        ''')
        
        # Рассылки
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS mailings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message TEXT,
                default_cooldown INTEGER DEFAULT 5,
                status TEXT DEFAULT 'pending',
                scheduled_time TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP,
                is_stopped INTEGER DEFAULT 0,
                is_infinite INTEGER DEFAULT 0,
                total_sent INTEGER DEFAULT 0
            )
        ''')
        
        # Отправленные
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS sent_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mailing_id INTEGER,
                account_id INTEGER,
                chat_id INTEGER,
                message_id TEXT,
                sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (mailing_id) REFERENCES mailings(id),
                FOREIGN KEY (account_id) REFERENCES accounts(id),
                FOREIGN KEY (chat_id) REFERENCES chats(id)
            )
        ''')
        
        # Автоответы
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS auto_replies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER UNIQUE,
                reply_text TEXT,
                is_active INTEGER DEFAULT 1,
                FOREIGN KEY (account_id) REFERENCES accounts(id)
            )
        ''')
        
        # Ответы
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS replies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER,
                user_id TEXT,
                replied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (account_id) REFERENCES accounts(id),
                UNIQUE(account_id, user_id)
            )
        ''')
        
        # Спонсоры
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS sponsor_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_username TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        self.conn.commit()
        logger.info("База данных готова")
    
    # Аккаунты
    def add_account(self, phone, session):
        self.cursor.execute(
            'INSERT OR REPLACE INTO accounts (phone, session_string) VALUES (?, ?)',
            (phone, session)
        )
        self.conn.commit()
        return self.cursor.lastrowid
    
    def get_accounts(self):
        self.cursor.execute('SELECT * FROM accounts WHERE is_active = 1 AND is_banned = 0')
        return self.cursor.fetchall()
    
    def get_account(self, account_id):
        self.cursor.execute('SELECT * FROM accounts WHERE id = ?', (account_id,))
        return self.cursor.fetchone()
    
    def update_account_status(self, account_id, is_banned=False):
        self.cursor.execute(
            'UPDATE accounts SET is_banned = ?, last_check = ? WHERE id = ?',
            (1 if is_banned else 0, datetime.now(), account_id)
        )
        self.conn.commit()
    
    # Чаты
    def add_chat(self, chat_id, title, username=None, chat_type=None, cooldown=5):
        self.cursor.execute(
            'INSERT OR IGNORE INTO chats (chat_id, title, username, chat_type, custom_cooldown) VALUES (?, ?, ?, ?, ?)',
            (str(chat_id), title, username, chat_type, cooldown)
        )
        self.conn.commit()
        return self.cursor.lastrowid
    
    def get_chats(self, only_groups=True):
        if only_groups:
            self.cursor.execute('SELECT * FROM chats WHERE is_active = 1 AND chat_type IN ("channel", "group", "supergroup")')
        else:
            self.cursor.execute('SELECT * FROM chats WHERE is_active = 1')
        return self.cursor.fetchall()
    
    def get_chat(self, chat_id):
        self.cursor.execute('SELECT * FROM chats WHERE id = ?', (chat_id,))
        return self.cursor.fetchone()
    
    def update_chat_cooldown(self, chat_id, cooldown):
        self.cursor.execute(
            'UPDATE chats SET custom_cooldown = ? WHERE id = ?',
            (cooldown, chat_id)
        )
        self.conn.commit()
    
    # Подписки
    def add_subscription(self, account_id, chat_id):
        self.cursor.execute(
            'INSERT OR IGNORE INTO account_chats (account_id, chat_id) VALUES (?, ?)',
            (account_id, chat_id)
        )
        self.conn.commit()
    
    def update_subscription(self, account_id, chat_id, joined):
        self.cursor.execute(
            'UPDATE account_chats SET is_joined = ?, last_check = ? WHERE account_id = ? AND chat_id = ?',
            (1 if joined else 0, datetime.now(), account_id, chat_id)
        )
        self.conn.commit()
    
    # Рассылки
    def create_mailing(self, message, cooldown, is_infinite=False):
        self.cursor.execute(
            'INSERT INTO mailings (message, default_cooldown, status, is_infinite) VALUES (?, ?, ?, ?)',
            (message, cooldown, 'pending', 1 if is_infinite else 0)
        )
        self.conn.commit()
        return self.cursor.lastrowid
    
    def get_mailing(self, mailing_id):
        self.cursor.execute('SELECT * FROM mailings WHERE id = ?', (mailing_id,))
        return self.cursor.fetchone()
    
    def get_active_mailings(self):
        self.cursor.execute('SELECT * FROM mailings WHERE status = "active" AND is_stopped = 0')
        return self.cursor.fetchall()
    
    def start_mailing(self, mailing_id):
        self.cursor.execute(
            'UPDATE mailings SET status = ?, is_stopped = 0 WHERE id = ?',
            ('active', mailing_id)
        )
        self.conn.commit()
    
    def stop_mailing(self, mailing_id):
        self.cursor.execute(
            'UPDATE mailings SET status = ?, is_stopped = 1, completed_at = ? WHERE id = ?',
            ('stopped', datetime.now(), mailing_id)
        )
        self.conn.commit()
    
    def update_mailing_status(self, mailing_id, status):
        self.cursor.execute(
            'UPDATE mailings SET status = ?, completed_at = ? WHERE id = ?',
            (status, datetime.now() if status in ['completed', 'failed'] else None, mailing_id)
        )
        self.conn.commit()
    
    def is_mailing_stopped(self, mailing_id):
        self.cursor.execute('SELECT is_stopped FROM mailings WHERE id = ?', (mailing_id,))
        row = self.cursor.fetchone()
        return row and row[0] == 1
    
    def increment_sent(self, mailing_id):
        self.cursor.execute(
            'UPDATE mailings SET total_sent = total_sent + 1 WHERE id = ?',
            (mailing_id,)
        )
        self.conn.commit()
    
    # Отправленные
    def add_sent(self, mailing_id, account_id, chat_id):
        self.cursor.execute(
            'INSERT INTO sent_messages (mailing_id, account_id, chat_id) VALUES (?, ?, ?)',
            (mailing_id, account_id, chat_id)
        )
        self.conn.commit()
    
    # Статистика
    def get_stats(self):
        self.cursor.execute('SELECT COUNT(*) FROM sent_messages')
        sent = self.cursor.fetchone()[0]
        
        self.cursor.execute('SELECT COUNT(*) FROM replies')
        replies = self.cursor.fetchone()[0]
        
        self.cursor.execute('SELECT COUNT(*) FROM accounts WHERE is_active = 1 AND is_banned = 0')
        accounts = self.cursor.fetchone()[0]
        
        self.cursor.execute('SELECT COUNT(*) FROM chats WHERE is_active = 1')
        chats = self.cursor.fetchone()[0]
        
        self.cursor.execute('SELECT COUNT(*) FROM mailings')
        mailings = self.cursor.fetchone()[0]
        
        self.cursor.execute('SELECT COUNT(*) FROM mailings WHERE status = "completed"')
        completed = self.cursor.fetchone()[0]
        
        self.cursor.execute('SELECT COUNT(*) FROM mailings WHERE status = "active"')
        active = self.cursor.fetchone()[0]
        
        return {
            'sent': sent,
            'replies': replies,
            'accounts': accounts,
            'chats': chats,
            'mailings': mailings,
            'completed': completed,
            'active': active
        }
    
    # Автоответы
    def set_auto_reply(self, account_id, text):
        self.cursor.execute(
            'INSERT OR REPLACE INTO auto_replies (account_id, reply_text) VALUES (?, ?)',
            (account_id, text)
        )
        self.conn.commit()
    
    def get_auto_reply(self, account_id):
        self.cursor.execute('SELECT reply_text FROM auto_replies WHERE account_id = ?', (account_id,))
        row = self.cursor.fetchone()
        return row[0] if row else None
    
    def get_all_auto_replies(self):
        self.cursor.execute('''
            SELECT a.id, a.phone, ar.reply_text 
            FROM auto_replies ar
            JOIN accounts a ON ar.account_id = a.id
        ''')
        return self.cursor.fetchall()
    
    def add_reply(self, account_id, user_id):
        try:
            self.cursor.execute(
                'INSERT OR IGNORE INTO replies (account_id, user_id) VALUES (?, ?)',
                (account_id, str(user_id))
            )
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Ошибка при добавлении ответа: {e}")
            return False
    
    def has_replied(self, account_id, user_id):
        self.cursor.execute(
            'SELECT COUNT(*) FROM replies WHERE account_id = ? AND user_id = ?',
            (account_id, str(user_id))
        )
        return self.cursor.fetchone()[0] > 0
    
    # Спонсоры
    def add_sponsor(self, username):
        self.cursor.execute(
            'INSERT OR IGNORE INTO sponsor_channels (channel_username) VALUES (?)',
            (username,)
        )
        self.conn.commit()
    
    def get_sponsors(self):
        self.cursor.execute('SELECT channel_username FROM sponsor_channels')
        return [row[0] for row in self.cursor.fetchall()]

db = Database()

# ========== СОСТОЯНИЯ FSM ==========
class AddAccount(StatesGroup):
    phone = State()
    code = State()
    password = State()
    tdata_path = State()
    session_string = State()

class AddChat(StatesGroup):
    link = State()
    cooldown = State()

class CreateMailing(StatesGroup):
    message = State()
    cooldown = State()
    type = State()

class SetupAutoReply(StatesGroup):
    account = State()
    text = State()

class AddSponsor(StatesGroup):
    username = State()

class SetChatCooldown(StatesGroup):
    chat_id = State()
    cooldown = State()

# ========== МЕНЕДЖЕР АККАУНТОВ ==========
class AccountManager:
    def __init__(self):
        self.clients = {}
        self.tasks = {}
    
    async def get_client(self, account_id, session_string=None):
        if account_id in self.clients:
            return self.clients[account_id]
        
        if session_string:
            try:
                client = TelegramClient(StringSession(session_string), int(API_ID), API_HASH)
                await client.connect()
                if await client.is_user_authorized():
                    self.clients[account_id] = client
                    return client
            except Exception as e:
                logger.error(f"Ошибка подключения аккаунта {account_id}: {e}")
        return None
    
    async def remove_client(self, account_id):
        if account_id in self.clients:
            if account_id in self.tasks:
                self.tasks[account_id].cancel()
            await self.clients[account_id].disconnect()
            del self.clients[account_id]
    
    async def join_chat(self, account_id, link):
        client = self.clients.get(account_id)
        if not client:
            acc = db.get_account(account_id)
            if acc:
                client = await self.get_client(account_id, acc[2])
        
        if not client:
            return False, "Клиент не найден"
        
        try:
            entity = await client.get_entity(link)
            if hasattr(entity, 'megagroup') or hasattr(entity, 'broadcast'):
                await client.join_channel(entity)
            else:
                await client.join_chat(entity)
            return True, "Успешно"
        except errors.UserAlreadyParticipantError:
            return True, "Уже в чате"
        except Exception as e:
            return False, str(e)
    
    async def send_message(self, account_id, chat_id, text):
        client = self.clients.get(account_id)
        if not client:
            return False, "Клиент не найден"
        
        try:
            try:
                entity = await client.get_entity(int(chat_id))
            except ValueError:
                return False, f"Не удалось найти чат с ID {chat_id}"
            
            if isinstance(entity, User):
                return False, "Личный чат - пропускаем"
            
            try:
                await client.send_message(entity, text)
                return True, "Отправлено"
            except errors.ChatWriteForbiddenError:
                return False, "Нет прав для отправки"
            except errors.UserBannedInChannelError:
                return False, "Аккаунт заблокирован в чате"
            except errors.FloodWaitError as e:
                wait_time = e.seconds
                logger.warning(f"Flood wait {wait_time}с для аккаунта {account_id}")
                await asyncio.sleep(wait_time)
                return False, f"Flood wait {wait_time}с"
            except Exception as e:
                error_text = str(e).lower()
                if 'subscribe' in error_text or 'join' in error_text:
                    sponsors = db.get_sponsors()
                    for sponsor in sponsors:
                        if sponsor in error_text:
                            await self.join_chat(account_id, sponsor)
                            await asyncio.sleep(2)
                            return await self.send_message(account_id, chat_id, text)
                return False, str(e)
                
        except Exception as e:
            return False, str(e)
    
    async def start_auto_reply(self, account_id):
        if account_id in self.tasks:
            self.tasks[account_id].cancel()
        
        client = self.clients.get(account_id)
        if not client:
            return
        
        @client.on(events.NewMessage(incoming=True))
        async def handler(event):
            try:
                if not event.is_private:
                    return
                
                user = await event.get_sender()
                user_id = str(user.id)
                
                if db.has_replied(account_id, user_id):
                    return
                
                reply_text = db.get_auto_reply(account_id)
                if reply_text:
                    await event.reply(reply_text)
                    db.add_reply(account_id, user_id)
                    logger.info(f"Автоответ отправлен пользователю {user_id}")
                
            except errors.FloodWaitError as e:
                logger.warning(f"Flood wait в автоответе: {e.seconds}с")
                await asyncio.sleep(e.seconds)
            except Exception as e:
                logger.error(f"Ошибка в автоответчике: {e}")
        
        task = asyncio.create_task(self._keep_alive())
        self.tasks[account_id] = task
        logger.info(f"Автоответчик запущен для аккаунта {account_id}")
    
    async def _keep_alive(self):
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            pass

manager = AccountManager()
mailing_tasks: Dict[int, asyncio.Task] = {}

# ========== КОМАНДА START ==========
@dp.message(Command("start"))
async def start(message: types.Message):
    if ADMIN_IDS and message.from_user.id not in ADMIN_IDS:
        await message.answer("❌ Нет доступа")
        return
    
    keyboard = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📱 Аккаунты")],
            [KeyboardButton(text="💬 Чаты")],
            [KeyboardButton(text="📨 Рассылки")],
            [KeyboardButton(text="🤖 Автоответы")],
            [KeyboardButton(text="📊 Статистика")],
            [KeyboardButton(text="📢 Спонсоры")]
        ],
        resize_keyboard=True
    )
    
    await message.answer("👋 Главное меню:", reply_markup=keyboard)

# ========== АККАУНТЫ ==========
@dp.message(F.text == "📱 Аккаунты")
async def accounts_menu(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить аккаунт", callback_data="add_account")],
        [InlineKeyboardButton(text="📋 Список аккаунтов", callback_data="list_accounts")],
        [InlineKeyboardButton(text="🔍 Проверить аккаунты", callback_data="check_accounts")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await message.answer("📱 Управление аккаунтами:", reply_markup=keyboard)

@dp.callback_query(F.data == "add_account")
async def add_account_menu(callback: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📱 По номеру телефона", callback_data="add_by_phone")],
        [InlineKeyboardButton(text="📂 Из папки tdata", callback_data="add_by_tdata")],
        [InlineKeyboardButton(text="🔑 По строке сессии", callback_data="add_by_session")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="accounts_menu")]
    ])
    
    await callback.message.edit_text(
        "Выберите способ добавления аккаунта:",
        reply_markup=keyboard
    )
    await callback.answer()

@dp.callback_query(F.data == "accounts_menu")
async def back_to_accounts_menu(callback: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить аккаунт", callback_data="add_account")],
        [InlineKeyboardButton(text="📋 Список аккаунтов", callback_data="list_accounts")],
        [InlineKeyboardButton(text="🔍 Проверить аккаунты", callback_data="check_accounts")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await callback.message.edit_text("📱 Управление аккаунтами:", reply_markup=keyboard)
    await callback.answer()

# ========== ДОБАВЛЕНИЕ ПО НОМЕРУ ТЕЛЕФОНА ==========
@dp.callback_query(F.data == "add_by_phone")
async def add_by_phone(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "📱 Введите номер телефона:\n"
        "Пример: +79001234567"
    )
    await state.set_state(AddAccount.phone)
    await callback.answer()

@dp.message(AddAccount.phone)
async def process_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip()
    if not phone.startswith('+'):
        phone = '+' + phone
    
    await state.update_data(phone=phone)
    
    msg = await message.answer("🔄 Отправка запроса...")
    
    try:
        client = TelegramClient(StringSession(), int(API_ID), API_HASH)
        await client.connect()
        
        if await client.is_user_authorized():
            await msg.edit_text("❌ Аккаунт уже авторизован")
            await client.disconnect()
            await state.clear()
            return
        
        sent = await client.send_code_request(phone)
        
        await state.update_data(client=client, phone_hash=sent.phone_code_hash)
        
        await msg.edit_text(
            "✅ Код отправлен!\n"
            "Введите код из Telegram:"
        )
        await state.set_state(AddAccount.code)
        
    except errors.PhoneNumberInvalidError:
        await msg.edit_text("❌ Неверный формат номера")
        await state.clear()
    except errors.FloodWaitError as e:
        await msg.edit_text(f"❌ Подождите {e.seconds}с")
        await state.clear()
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {str(e)}")
        logger.error(f"Phone error: {e}")
        await state.clear()

@dp.message(AddAccount.code)
async def process_code(message: types.Message, state: FSMContext):
    code = message.text.strip()
    data = await state.get_data()
    
    client = data.get('client')
    phone = data.get('phone')
    phone_hash = data.get('phone_hash')
    
    if not client:
        await message.answer("❌ Ошибка, начните заново")
        await state.clear()
        return
    
    msg = await message.answer("🔄 Проверка кода...")
    
    try:
        await client.sign_in(phone, code, phone_code_hash=phone_hash)
        
        session = client.session.save()
        account_id = db.add_account(phone, session)
        
        await msg.edit_text("✅ Аккаунт добавлен!")
        
        # Подписка на чаты
        chats = db.get_chats(only_groups=False)
        if chats:
            status = await message.answer("🔄 Подписка на чаты...")
            success = 0
            for chat in chats:
                link = f"@{chat[3]}" if chat[3] else chat[1]
                ok, _ = await manager.join_chat(account_id, link)
                if ok:
                    db.add_subscription(account_id, chat[0])
                    db.update_subscription(account_id, chat[0], True)
                    success += 1
                await asyncio.sleep(2)
            await status.edit_text(f"✅ Подписано: {success}/{len(chats)}")
        
        if db.get_auto_reply(account_id):
            await manager.start_auto_reply(account_id)
        
        await client.disconnect()
        await state.clear()
        
    except errors.SessionPasswordNeededError:
        await msg.edit_text("🔐 Введите пароль 2FA:")
        await state.set_state(AddAccount.password)
    except errors.PhoneCodeInvalidError:
        await msg.edit_text("❌ Неверный код. Попробуйте снова:")
    except errors.PhoneCodeExpiredError:
        await msg.edit_text("❌ Код истек. Начните заново.")
        await client.disconnect()
        await state.clear()
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {str(e)}")
        logger.error(f"Code error: {e}")
        await client.disconnect()
        await state.clear()

@dp.message(AddAccount.password)
async def process_password(message: types.Message, state: FSMContext):
    password = message.text
    data = await state.get_data()
    
    client = data.get('client')
    phone = data.get('phone')
    
    if not client:
        await message.answer("❌ Ошибка")
        await state.clear()
        return
    
    msg = await message.answer("🔄 Проверка пароля...")
    
    try:
        await client.sign_in(password=password)
        
        session = client.session.save()
        account_id = db.add_account(phone, session)
        
        await msg.edit_text("✅ Аккаунт добавлен!")
        
        chats = db.get_chats(only_groups=False)
        if chats:
            status = await message.answer("🔄 Подписка на чаты...")
            success = 0
            for chat in chats:
                link = f"@{chat[3]}" if chat[3] else chat[1]
                ok, _ = await manager.join_chat(account_id, link)
                if ok:
                    db.add_subscription(account_id, chat[0])
                    db.update_subscription(account_id, chat[0], True)
                    success += 1
                await asyncio.sleep(2)
            await status.edit_text(f"✅ Подписано: {success}/{len(chats)}")
        
        if db.get_auto_reply(account_id):
            await manager.start_auto_reply(account_id)
        
        await client.disconnect()
        await state.clear()
        
    except errors.PasswordHashInvalidError:
        await msg.edit_text("❌ Неверный пароль")
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {str(e)}")
        logger.error(f"2FA error: {e}")
        await client.disconnect()
        await state.clear()

# ========== ДОБАВЛЕНИЕ ПО СТРОКЕ СЕССИИ ==========
@dp.callback_query(F.data == "add_by_session")
async def add_by_session(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "🔑 Введите строку сессии:"
    )
    await state.set_state(AddAccount.session_string)
    await callback.answer()

@dp.message(AddAccount.session_string)
async def process_session_string(message: types.Message, state: FSMContext):
    session_string = message.text.strip()
    
    msg = await message.answer("🔄 Проверка сессии...")
    
    try:
        client = TelegramClient(StringSession(session_string), int(API_ID), API_HASH)
        await client.connect()
        
        if not await client.is_user_authorized():
            await msg.edit_text("❌ Сессия недействительна")
            await client.disconnect()
            await state.clear()
            return
        
        me = await client.get_me()
        phone = getattr(me, 'phone', 'unknown')
        
        account_id = db.add_account(f"+{phone}" if phone != 'unknown' else f"session_{me.id}", session_string)
        
        await msg.edit_text(f"✅ Аккаунт @{me.username or me.first_name} успешно добавлен!")
        
        chats = db.get_chats(only_groups=False)
        if chats:
            status = await message.answer("🔄 Подписка на чаты...")
            success = 0
            for chat in chats:
                link = f"@{chat[3]}" if chat[3] else chat[1]
                ok, _ = await manager.join_chat(account_id, link)
                if ok:
                    db.add_subscription(account_id, chat[0])
                    db.update_subscription(account_id, chat[0], True)
                    success += 1
                await asyncio.sleep(2)
            await status.edit_text(f"✅ Подписано: {success}/{len(chats)}")
        
        if db.get_auto_reply(account_id):
            await manager.start_auto_reply(account_id)
        
        await client.disconnect()
        await state.clear()
        
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {str(e)}")
        logger.error(f"Session import error: {e}")
        await state.clear()

# ========== ДОБАВЛЕНИЕ ЧЕРЕЗ TDATA ==========
@dp.callback_query(F.data == "add_by_tdata")
async def add_by_tdata_start(callback: types.CallbackQuery, state: FSMContext):
    if not PYROGRAM_AVAILABLE:
        await callback.message.edit_text(
            "❌ Для работы с tdata требуется установка pyrogram\n"
            "Установите: pip install pyrogram tgcrypto"
        )
        await callback.answer()
        return
    
    await callback.message.edit_text(
        "📂 **Импорт аккаунта из Telegram Desktop**\n\n"
        "1. Закройте Telegram Desktop\n"
        "2. Найдите папку tdata:\n"
        "   - Windows: `C:\\Users\\[USERNAME]\\AppData\\Roaming\\Telegram Desktop\\tdata`\n"
        "   - Linux: `~/.local/share/TelegramDesktop/tdata`\n"
        "   - Mac: `~/Library/Application Support/Telegram Desktop/tdata`\n\n"
        "3. Скопируйте всю папку tdata в удобное место\n"
        "4. Введите полный путь к папке tdata:"
    )
    await state.set_state(AddAccount.tdata_path)
    await callback.answer()

@dp.message(AddAccount.tdata_path)
async def process_tdata_path(message: types.Message, state: FSMContext):
    tdata_path = message.text.strip()
    tdata_path = tdata_path.strip('"').strip("'")
    
    msg = await message.answer("🔄 Проверка папки tdata...")
    
    if not os.path.exists(tdata_path):
        await msg.edit_text("❌ Папка не найдена!")
        await state.clear()
        return
    
    if not os.path.isdir(tdata_path):
        await msg.edit_text("❌ Указанный путь не является папкой!")
        await state.clear()
        return
    
    await msg.edit_text("🔄 Импортирую аккаунт из tdata...")
    
    try:
        temp_dir = Path("temp_tdata_session")
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        temp_dir.mkdir(exist_ok=True)
        
        # Копируем файлы tdata
        for item in os.listdir(tdata_path):
            src = os.path.join(tdata_path, item)
            dst = os.path.join(temp_dir, item)
            if os.path.isfile(src):
                shutil.copy2(src, dst)
            elif os.path.isdir(src) and item in ['key_datas', 'maps']:
                shutil.copytree(src, dst, dirs_exist_ok=True)
        
        # Создаем временный клиент Pyrogram в отдельном потоке
        def run_pyrogram():
            try:
                app = PyroClient(
                    "temp_session",
                    api_id=int(API_ID),
                    api_hash=API_HASH,
                    workdir=str(temp_dir),
                    in_memory=True
                )
                app.start()
                me = app.get_me()
                session_string = app.export_session_string()
                app.stop()
                return me, session_string
            except Exception as e:
                logger.error(f"Pyrogram error: {e}")
                return None, None
        
        # Запускаем в отдельном потоке
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, run_pyrogram)
        
        if result and result[0] and result[1]:
            me, pyro_session = result
            
            # Создаем Telethon клиент
            tele_client = TelegramClient(StringSession(), int(API_ID), API_HASH)
            await tele_client.connect()
            
            # Пытаемся импортировать сессию
            # Примечание: это упрощенный подход, может потребоваться доработка
            await tele_client.start()
            
            if await tele_client.is_user_authorized():
                tele_session = tele_client.session.save()
                
                phone = getattr(me, 'phone', 'unknown')
                account_id = db.add_account(f"+{phone}" if phone != 'unknown' else f"tdata_{me.id}", tele_session)
                
                await msg.edit_text(f"✅ Аккаунт @{me.username or me.first_name} успешно импортирован!")
                
                chats = db.get_chats(only_groups=False)
                if chats:
                    status = await message.answer("🔄 Подписка на чаты...")
                    success = 0
                    for chat in chats:
                        link = f"@{chat[3]}" if chat[3] else chat[1]
                        ok, _ = await manager.join_chat(account_id, link)
                        if ok:
                            db.add_subscription(account_id, chat[0])
                            db.update_subscription(account_id, chat[0], True)
                            success += 1
                        await asyncio.sleep(2)
                    await status.edit_text(f"✅ Подписано: {success}/{len(chats)}")
                
                if db.get_auto_reply(account_id):
                    await manager.start_auto_reply(account_id)
                
                await tele_client.disconnect()
                
                # Очищаем временные файлы
                shutil.rmtree(temp_dir)
                await state.clear()
                return
            else:
                await msg.edit_text("❌ Не удалось авторизоваться с tdata")
                await tele_client.disconnect()
        else:
            await msg.edit_text("❌ Не удалось импортировать аккаунт из tdata")
        
        # Очищаем временные файлы
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        
        await state.clear()
        
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {str(e)}")
        logger.error(f"Tdata import error: {e}")
        
        # Очищаем временные файлы в случае ошибки
        temp_dir = Path("temp_tdata_session")
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        
        await state.clear()

# ========== СПИСОК АККАУНТОВ ==========
@dp.callback_query(F.data == "list_accounts")
async def list_accounts(callback: types.CallbackQuery):
    accounts = db.get_accounts()
    
    if not accounts:
        await callback.message.edit_text("📭 Нет аккаунтов")
        await callback.answer()
        return
    
    text = "📋 Аккаунты:\n\n"
    for acc in accounts:
        text += f"ID: {acc[0]}\n"
        text += f"📱 {acc[1]}\n"
        text += f"Статус: {'✅' if acc[3] and not acc[4] else '❌'}\n"
        text += "-" * 20 + "\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="accounts_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

# ========== ПРОВЕРКА АККАУНТОВ ==========
@dp.callback_query(F.data == "check_accounts")
async def check_accounts(callback: types.CallbackQuery):
    await callback.message.edit_text("🔍 Проверка аккаунтов...")
    
    accounts = db.get_accounts()
    results = []
    
    for acc in accounts:
        client = await manager.get_client(acc[0], acc[2])
        if client:
            try:
                me = await client.get_me()
                results.append(f"✅ {acc[1]}: {me.first_name}")
                db.update_account_status(acc[0], False)
            except:
                results.append(f"❌ {acc[1]}: ошибка подключения")
                db.update_account_status(acc[0], True)
        else:
            results.append(f"❌ {acc[1]}: не подключен")
            db.update_account_status(acc[0], True)
    
    text = "Результаты проверки:\n\n" + "\n".join(results)
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="accounts_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

# ========== ЧАТЫ ==========
@dp.message(F.text == "💬 Чаты")
async def chats_menu(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить чат", callback_data="add_chat")],
        [InlineKeyboardButton(text="📋 Список чатов", callback_data="list_chats")],
        [InlineKeyboardButton(text="⚙️ Настроить задержку", callback_data="chat_cooldown")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await message.answer("💬 Управление чатами:", reply_markup=keyboard)

@dp.callback_query(F.data == "add_chat")
async def add_chat(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "🔗 Введите ссылку на чат или канал:\n"
        "@username или https://t.me/..."
    )
    await state.set_state(AddChat.link)
    await callback.answer()

@dp.message(AddChat.link)
async def process_chat_link(message: types.Message, state: FSMContext):
    link = message.text.strip()
    await state.update_data(link=link)
    
    await message.answer(
        "⏱️ Введите задержку для этого чата (сек):\n"
        "(по умолчанию 5)"
    )
    await state.set_state(AddChat.cooldown)

@dp.message(AddChat.cooldown)
async def process_chat_cooldown(message: types.Message, state: FSMContext):
    try:
        cooldown = int(message.text)
        if cooldown < 1:
            cooldown = 5
    except:
        cooldown = 5
    
    data = await state.get_data()
    link = data['link']
    
    accounts = db.get_accounts()
    if not accounts:
        await message.answer("❌ Нет аккаунтов для проверки")
        await state.clear()
        return
    
    msg = await message.answer("🔄 Получение информации о чате...")
    
    try:
        client = await manager.get_client(accounts[0][0], accounts[0][2])
        if not client:
            await msg.edit_text("❌ Не удалось подключиться к аккаунту")
            await state.clear()
            return
        
        entity = await client.get_entity(link)
        
        title = getattr(entity, 'title', str(entity.id))
        username = getattr(entity, 'username', None)
        
        if isinstance(entity, Channel):
            chat_type = 'channel'
        elif isinstance(entity, Chat):
            if hasattr(entity, 'megagroup') and entity.megagroup:
                chat_type = 'supergroup'
            else:
                chat_type = 'group'
        elif isinstance(entity, User):
            chat_type = 'user'
            await msg.edit_text("❌ Это личный чат, нельзя добавить в рассылку")
            await state.clear()
            return
        else:
            chat_type = 'unknown'
        
        chat_id = db.add_chat(entity.id, title, username, chat_type, cooldown)
        
        await msg.edit_text(f"✅ {chat_type} '{title}' добавлен с задержкой {cooldown}с")
        
        status = await message.answer("🔄 Подписка аккаунтов на чат...")
        success = 0
        
        for acc in accounts:
            chat_link = f"@{username}" if username else str(entity.id)
            ok, _ = await manager.join_chat(acc[0], chat_link)
            if ok:
                db.add_subscription(acc[0], chat_id)
                db.update_subscription(acc[0], chat_id, True)
                success += 1
            await asyncio.sleep(2)
        
        await status.edit_text(f"✅ Подписано аккаунтов: {success}/{len(accounts)}")
        
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {str(e)}")
    
    await state.clear()

@dp.callback_query(F.data == "list_chats")
async def list_chats(callback: types.CallbackQuery):
    chats = db.get_chats(only_groups=False)
    
    if not chats:
        await callback.message.edit_text("📭 Нет чатов")
        await callback.answer()
        return
    
    text = "📋 Список чатов:\n\n"
    for chat in chats:
        type_emoji = {
            'channel': '📢',
            'group': '👥',
            'supergroup': '👥',
            'user': '👤',
            'unknown': '💬'
        }.get(chat[4], '💬')
        
        text += f"{type_emoji} ID: {chat[0]}\n"
        text += f"Название: {chat[2]}\n"
        text += f"Username: @{chat[3] if chat[3] else 'нет'}\n"
        text += f"Тип: {chat[4]}\n"
        text += f"Задержка: {chat[7]}с\n"
        text += "-" * 20 + "\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="chats_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "chats_menu")
async def back_to_chats_menu(callback: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить чат", callback_data="add_chat")],
        [InlineKeyboardButton(text="📋 Список чатов", callback_data="list_chats")],
        [InlineKeyboardButton(text="⚙️ Настроить задержку", callback_data="chat_cooldown")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await callback.message.edit_text("💬 Управление чатами:", reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "chat_cooldown")
async def chat_cooldown(callback: types.CallbackQuery, state: FSMContext):
    chats = db.get_chats(only_groups=True)
    
    if not chats:
        await callback.message.edit_text("📭 Нет групп или каналов")
        await callback.answer()
        return
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{chat[2]} ({chat[7]}с)", callback_data=f"cd_{chat[0]}")]
        for chat in chats
    ])
    
    await callback.message.edit_text("Выберите чат для настройки задержки:", reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data.startswith("cd_"))
async def select_chat_for_cooldown(callback: types.CallbackQuery, state: FSMContext):
    chat_id = int(callback.data[3:])
    await state.update_data(chat_id=chat_id)
    
    await callback.message.edit_text("Введите новую задержку (сек):")
    await state.set_state(SetChatCooldown.cooldown)
    await callback.answer()

@dp.message(SetChatCooldown.cooldown)
async def set_chat_cooldown(message: types.Message, state: FSMContext):
    try:
        cooldown = int(message.text)
        if cooldown < 1:
            cooldown = 5
    except:
        cooldown = 5
    
    data = await state.get_data()
    db.update_chat_cooldown(data['chat_id'], cooldown)
    
    await message.answer(f"✅ Задержка обновлена на {cooldown}с")
    await state.clear()

# ========== РАССЫЛКИ ==========
@dp.message(F.text == "📨 Рассылки")
async def mailings_menu(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Создать рассылку", callback_data="create_mailing")],
        [InlineKeyboardButton(text="📋 Список рассылок", callback_data="list_mailings")],
        [InlineKeyboardButton(text="⏸️ Остановить рассылку", callback_data="stop_mailing_menu")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await message.answer("📨 Управление рассылками:", reply_markup=keyboard)

@dp.callback_query(F.data == "create_mailing")
async def create_mailing_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "📝 Введите текст сообщения для рассылки:"
    )
    await state.set_state(CreateMailing.message)
    await callback.answer()

@dp.message(CreateMailing.message)
async def mailing_message_input(message: types.Message, state: FSMContext):
    await state.update_data(text=message.text)
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Бесконечная", callback_data="mailing_type_infinite")],
        [InlineKeyboardButton(text="⏱️ Обычная (один круг)", callback_data="mailing_type_normal")]
    ])
    
    await message.answer(
        "Выберите тип рассылки:",
        reply_markup=keyboard
    )
    await state.set_state(CreateMailing.type)

@dp.callback_query(CreateMailing.type, F.data == "mailing_type_infinite")
async def mailing_type_infinite(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(is_infinite=True)
    await callback.message.edit_text(
        "⏱️ Введите задержку между сообщениями (сек):\n"
        "(по умолчанию 5)"
    )
    await state.set_state(CreateMailing.cooldown)
    await callback.answer()

@dp.callback_query(CreateMailing.type, F.data == "mailing_type_normal")
async def mailing_type_normal(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(is_infinite=False)
    await callback.message.edit_text(
        "⏱️ Введите задержку между сообщениями (сек):\n"
        "(по умолчанию 5)"
    )
    await state.set_state(CreateMailing.cooldown)
    await callback.answer()

@dp.message(CreateMailing.cooldown)
async def mailing_cooldown_input(message: types.Message, state: FSMContext):
    try:
        cooldown = int(message.text)
        if cooldown < 1:
            cooldown = 5
    except:
        cooldown = 5
    
    data = await state.get_data()
    is_infinite = data.get('is_infinite', False)
    
    mailing_id = db.create_mailing(data['text'], cooldown, is_infinite)
    
    mailing_type = "🔄 Бесконечная" if is_infinite else "⏱️ Обычная"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Запустить", callback_data=f"start_mailing_{mailing_id}")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data="main_menu")]
    ])
    
    await message.answer(
        f"✅ Рассылка #{mailing_id} создана!\n"
        f"Тип: {mailing_type}\n"
        f"Задержка: {cooldown} сек\n\n"
        f"Запустить сейчас?",
        reply_markup=keyboard
    )
    
    await state.clear()

@dp.callback_query(F.data.startswith("start_mailing_"))
async def start_mailing_callback(callback: types.CallbackQuery):
    mailing_id = int(callback.data.split("_")[2])
    
    db.start_mailing(mailing_id)
    
    await callback.message.edit_text(f"🚀 Запуск рассылки #{mailing_id}...")
    
    task = asyncio.create_task(run_mailing(mailing_id, callback.message.chat.id))
    mailing_tasks[mailing_id] = task
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏸️ Остановить рассылку", callback_data=f"stop_mailing_{mailing_id}")]
    ])
    
    await bot.send_message(
        callback.message.chat.id,
        f"📨 Рассылка #{mailing_id} запущена\n"
        f"Для остановки нажмите кнопку ниже:",
        reply_markup=keyboard
    )
    
    await callback.answer()

@dp.callback_query(F.data == "stop_mailing_menu")
async def stop_mailing_menu(callback: types.CallbackQuery):
    active_mailings = db.get_active_mailings()
    
    if not active_mailings:
        await callback.message.edit_text("📭 Нет активных рассылок")
        await callback.answer()
        return
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Рассылка #{m[0]}", callback_data=f"stop_mailing_{m[0]}")]
        for m in active_mailings
    ])
    
    await callback.message.edit_text("Выберите рассылку для остановки:", reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data.startswith("stop_mailing_"))
async def stop_mailing_callback(callback: types.CallbackQuery):
    mailing_id = int(callback.data.split("_")[2])
    
    if mailing_id in mailing_tasks:
        mailing_tasks[mailing_id].cancel()
        del mailing_tasks[mailing_id]
        logger.info(f"Задача рассылки #{mailing_id} остановлена")
    
    db.stop_mailing(mailing_id)
    
    await callback.message.edit_text(f"⏸️ Рассылка #{mailing_id} остановлена")
    await callback.answer()

async def run_mailing(mailing_id, chat_id):
    try:
        mailing = db.get_mailing(mailing_id)
        if not mailing:
            await bot.send_message(chat_id, "❌ Рассылка не найдена")
            return
        
        accounts = db.get_accounts()
        chats = db.get_chats(only_groups=True)
        
        if not accounts:
            await bot.send_message(chat_id, "❌ Нет аккаунтов")
            db.update_mailing_status(mailing_id, 'failed')
            return
        
        if not chats:
            await bot.send_message(chat_id, "❌ Нет групп или каналов для рассылки")
            db.update_mailing_status(mailing_id, 'failed')
            return
        
        message_text = mailing[1]
        default_cooldown = mailing[2]
        is_infinite = mailing[8]
        
        logger.info(f"Рассылка #{mailing_id}: аккаунтов {len(accounts)}, чатов {len(chats)}, бесконечная: {is_infinite}")
        
        for acc in accounts:
            await manager.get_client(acc[0], acc[2])
        
        total_sent = 0
        round_number = 0
        
        status_message = await bot.send_message(
            chat_id, 
            f"📨 Рассылка #{mailing_id} началась...\n"
            f"Тип: {'🔄 Бесконечная' if is_infinite else '⏱️ Обычная'}\n"
            f"Всего чатов: {len(chats)}"
        )
        
        while True:
            round_number += 1
            acc_index = 0
            
            current_chats = chats.copy()
            random.shuffle(current_chats)
            
            for i, chat in enumerate(current_chats):
                if db.is_mailing_stopped(mailing_id):
                    await bot.send_message(chat_id, f"⏸️ Рассылка #{mailing_id} остановлена пользователем")
                    return
                
                cooldown = chat[7] or default_cooldown
                account = accounts[acc_index % len(accounts)]
                acc_index += 1
                
                logger.info(f"Рассылка #{mailing_id}, круг {round_number}, чат {i+1}/{len(current_chats)}: {chat[2]}")
                
                ok, msg = await manager.send_message(account[0], chat[1], message_text)
                
                if ok:
                    db.add_sent(mailing_id, account[0], chat[0])
                    db.increment_sent(mailing_id)
                    total_sent += 1
                    
                    if total_sent % 5 == 0:
                        try:
                            await status_message.edit_text(
                                f"📨 Рассылка #{mailing_id}\n"
                                f"Круг: {round_number}\n"
                                f"Отправлено всего: {total_sent}\n"
                                f"Тип: {'🔄 Бесконечная' if is_infinite else '⏱️ Обычная'}"
                            )
                        except:
                            pass
                else:
                    logger.warning(f"Не удалось отправить в чат {chat[2]}: {msg}")
                    await bot.send_message(
                        chat_id,
                        f"⚠️ Не удалось отправить в чат {chat[2]}\n"
                        f"Причина: {msg}"
                    )
                
                await asyncio.sleep(cooldown)
            
            if not is_infinite:
                break
            
            await asyncio.sleep(5)
        
        db.update_mailing_status(mailing_id, 'completed')
        
        final_message = f"✅ Рассылка #{mailing_id} завершена!\n" \
                       f"Всего отправлено: {total_sent}"
        
        if is_infinite:
            final_message = f"⏸️ Бесконечная рассылка #{mailing_id} остановлена!\n" \
                           f"Всего отправлено за {round_number} кругов: {total_sent}"
        
        await bot.send_message(chat_id, final_message)
        
    except asyncio.CancelledError:
        logger.info(f"Рассылка #{mailing_id} отменена")
        db.stop_mailing(mailing_id)
        await bot.send_message(chat_id, f"⏸️ Рассылка #{mailing_id} остановлена")
    except Exception as e:
        logger.error(f"Ошибка в рассылке #{mailing_id}: {e}")
        db.update_mailing_status(mailing_id, 'failed')
        await bot.send_message(chat_id, f"❌ Ошибка в рассылке #{mailing_id}: {str(e)}")

@dp.callback_query(F.data == "list_mailings")
async def list_mailings(callback: types.CallbackQuery):
    db.cursor.execute('SELECT * FROM mailings ORDER BY id DESC')
    mailings = db.cursor.fetchall()
    
    if not mailings:
        await callback.message.edit_text("📭 Нет рассылок")
        await callback.answer()
        return
    
    text = "📋 Список рассылок:\n\n"
    for m in mailings:
        status_emoji = {
            'active': '🟢',
            'completed': '✅',
            'stopped': '⏸️',
            'failed': '❌',
            'pending': '⏳'
        }.get(m[3], '⚪')
        
        type_emoji = '🔄' if m[8] else '⏱️'
        
        text += f"{status_emoji} {type_emoji} ID: {m[0]}\n"
        text += f"Текст: {m[1][:50]}...\n"
        text += f"Статус: {m[3]}\n"
        text += f"Отправлено: {m[9]}\n"
        text += f"Создана: {m[6][:16]}\n"
        text += "-" * 20 + "\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="mailings_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "mailings_menu")
async def back_to_mailings_menu(callback: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Создать рассылку", callback_data="create_mailing")],
        [InlineKeyboardButton(text="📋 Список рассылок", callback_data="list_mailings")],
        [InlineKeyboardButton(text="⏸️ Остановить рассылку", callback_data="stop_mailing_menu")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await callback.message.edit_text("📨 Управление рассылками:", reply_markup=keyboard)
    await callback.answer()

# ========== АВТООТВЕТЫ ==========
@dp.message(F.text == "🤖 Автоответы")
async def autoreply_menu(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Настроить автоответ", callback_data="setup_autoreply")],
        [InlineKeyboardButton(text="📋 Список автоответов", callback_data="list_autoreplies")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await message.answer("🤖 Управление автоответами:", reply_markup=keyboard)

@dp.callback_query(F.data == "setup_autoreply")
async def setup_autoreply(callback: types.CallbackQuery, state: FSMContext):
    accounts = db.get_accounts()
    
    if not accounts:
        await callback.message.edit_text("❌ Нет аккаунтов")
        await callback.answer()
        return
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=acc[1], callback_data=f"autoreply_account_{acc[0]}")]
        for acc in accounts
    ])
    
    await callback.message.edit_text("Выберите аккаунт:", reply_markup=keyboard)
    await state.set_state(SetupAutoReply.account)
    await callback.answer()

@dp.callback_query(SetupAutoReply.account, F.data.startswith("autoreply_account_"))
async def select_autoreply_account(callback: types.CallbackQuery, state: FSMContext):
    account_id = int(callback.data.split("_")[2])
    await state.update_data(account_id=account_id)
    
    await callback.message.edit_text(
        "✍️ Введите текст автоответа (одно сообщение):"
    )
    await state.set_state(SetupAutoReply.text)
    await callback.answer()

@dp.message(SetupAutoReply.text)
async def autoreply_text_input(message: types.Message, state: FSMContext):
    text = message.text
    data = await state.get_data()
    
    db.set_auto_reply(data['account_id'], text)
    
    acc = db.get_account(data['account_id'])
    if acc:
        client = await manager.get_client(acc[0], acc[2])
        if client:
            await manager.start_auto_reply(acc[0])
            logger.info(f"Автоответчик запущен для аккаунта {acc[1]}")
    
    await message.answer("✅ Автоответ настроен! Аккаунт ответит только один раз каждому пользователю.")
    await state.clear()

@dp.callback_query(F.data == "list_autoreplies")
async def list_autoreplies(callback: types.CallbackQuery):
    replies = db.get_all_auto_replies()
    
    if not replies:
        await callback.message.edit_text("📭 Нет настроенных автоответов")
        await callback.answer()
        return
    
    text = "📋 Список автоответов:\n\n"
    for r in replies:
        text += f"Аккаунт: {r[1]}\n"
        text += f"Текст: {r[2][:50]}...\n"
        text += "-" * 20 + "\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="autoreply_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "autoreply_menu")
async def back_to_autoreply_menu(callback: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Настроить автоответ", callback_data="setup_autoreply")],
        [InlineKeyboardButton(text="📋 Список автоответов", callback_data="list_autoreplies")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await callback.message.edit_text("🤖 Управление автоответами:", reply_markup=keyboard)
    await callback.answer()

# ========== СТАТИСТИКА ==========
@dp.message(F.text == "📊 Статистика")
async def show_statistics(message: types.Message):
    stats = db.get_stats()
    
    text = "📊 **Статистика:**\n\n"
    text += f"📨 Отправлено сообщений: {stats['sent']}\n"
    text += f"💬 Получено ответов: {stats['replies']}\n"
    text += f"✅ Активных аккаунтов: {stats['accounts']}\n"
    text += f"📢 Всего чатов: {stats['chats']}\n"
    text += f"📋 Всего рассылок: {stats['mailings']}\n"
    text += f"✅ Завершено рассылок: {stats['completed']}\n"
    text += f"🟢 Активных рассылок: {stats['active']}\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="refresh_stats")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await message.answer(text, reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query(F.data == "refresh_stats")
async def refresh_statistics(callback: types.CallbackQuery):
    stats = db.get_stats()
    
    text = "📊 **Обновленная статистика:**\n\n"
    text += f"📨 Отправлено сообщений: {stats['sent']}\n"
    text += f"💬 Получено ответов: {stats['replies']}\n"
    text += f"✅ Активных аккаунтов: {stats['accounts']}\n"
    text += f"📢 Всего чатов: {stats['chats']}\n"
    text += f"📋 Всего рассылок: {stats['mailings']}\n"
    text += f"✅ Завершено рассылок: {stats['completed']}\n"
    text += f"🟢 Активных рассылок: {stats['active']}\n"
    
    await callback.message.edit_text(text, reply_markup=callback.message.reply_markup, parse_mode="Markdown")
    await callback.answer()

# ========== СПОНСОРЫ ==========
@dp.message(F.text == "📢 Спонсоры")
async def sponsors_menu(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить спонсора", callback_data="add_sponsor")],
        [InlineKeyboardButton(text="📋 Список спонсоров", callback_data="list_sponsors")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await message.answer("📢 Управление спонсорами:", reply_markup=keyboard)

@dp.callback_query(F.data == "add_sponsor")
async def add_sponsor_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "📢 Введите username канала:\n"
        "Пример: @sponsor_channel"
    )
    await state.set_state(AddSponsor.username)
    await callback.answer()

@dp.message(AddSponsor.username)
async def process_sponsor_input(message: types.Message, state: FSMContext):
    username = message.text.strip()
    if not username.startswith('@'):
        username = '@' + username
    
    db.add_sponsor(username)
    await message.answer(f"✅ Спонсор {username} добавлен!")
    await state.clear()

@dp.callback_query(F.data == "list_sponsors")
async def list_sponsors(callback: types.CallbackQuery):
    sponsors = db.get_sponsors()
    
    if not sponsors:
        await callback.message.edit_text("📭 Нет спонсоров")
        await callback.answer()
        return
    
    text = "📢 Список спонсоров:\n\n"
    for s in sponsors:
        text += f"{s}\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="sponsors_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "sponsors_menu")
async def back_to_sponsors_menu(callback: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить спонсора", callback_data="add_sponsor")],
        [InlineKeyboardButton(text="📋 Список спонсоров", callback_data="list_sponsors")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    
    await callback.message.edit_text("📢 Управление спонсорами:", reply_markup=keyboard)
    await callback.answer()

# ========== НАЗАД В ГЛАВНОЕ МЕНЮ ==========
@dp.callback_query(F.data == "main_menu")
async def back_to_main_menu(callback: types.CallbackQuery):
    keyboard = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📱 Аккаунты")],
            [KeyboardButton(text="💬 Чаты")],
            [KeyboardButton(text="📨 Рассылки")],
            [KeyboardButton(text="🤖 Автоответы")],
            [KeyboardButton(text="📊 Статистика")],
            [KeyboardButton(text="📢 Спонсоры")]
        ],
        resize_keyboard=True
    )
    
    await callback.message.delete()
    await callback.message.answer("👋 Главное меню:", reply_markup=keyboard)
    await callback.answer()

# ========== ЗАПУСК БОТА ==========
async def main():
    logger.info("🚀 Бот запускается...")
    
    try:
        me = await bot.get_me()
        logger.info(f"✅ Бот @{me.username} авторизован")
    except Exception as e:
        logger.error(f"❌ Ошибка авторизации бота: {e}")
        return
    
    accounts = db.get_accounts()
    for acc in accounts:
        if db.get_auto_reply(acc[0]):
            client = await manager.get_client(acc[0], acc[2])
            if client:
                await manager.start_auto_reply(acc[0])
                logger.info(f"✅ Автоответ запущен для {acc[1]}")
    
    logger.info("✅ Бот готов к работе!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        # Убеждаемся, что цикл событий создан
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        logger.info("⏸️ Бот остановлен")
    except Exception as e:
        logger.error(f"❌ Критическая ошибка: {e}")