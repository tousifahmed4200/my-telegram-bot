#!/usr/bin/env python3
# coding: utf-8

import logging
import sqlite3
import io
import csv
import random
import re
import time
from typing import List, Tuple, Dict
from datetime import datetime

import pytz
from openpyxl import load_workbook
import pyotp

from aiogram import Bot, Dispatcher, executor, types
from aiogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton
)
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import State, StatesGroup

# ---------------- CONFIG ----------------
API_TOKEN = "8341129151:AAG9QLec9Y_UAB965EO7Muu1hsdTRMrfTdE"    # <<< set your bot token
ADMIN_IDS = [7776075490]                  # <<< set admin user ids (ints)
OTP_GROUP_URL = "https://t.me/+gP3w294WM_42YWM1"  # <<< set your OTP group link
DB_FILE = "bot_data.db"
BD_TZ = pytz.timezone("Asia/Dhaka")

# ---------------- Logging ----------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------------- Bot & Dispatcher ----------------
storage = MemoryStorage()
bot = Bot(token=API_TOKEN, parse_mode="HTML")
dp = Dispatcher(bot, storage=storage)

# ---------------- Countries & Flags ----------------
GET_NUMBER_PAGE1: List[Tuple[str,str,str]] = [
    ("iran", "Iran", "🇮🇷"),
    ("tanzania", "Tanzania", "🇹🇿"),
    ("palestine", "Palestine", "🇵🇸"),
    ("bolivia", "Bolivia", "🇧🇴"),
]

GET_NUMBER_PAGE2: List[Tuple[str,str,str]] = [
    ("algeria", "Algeria", "🇩🇿"),
    ("yemen", "Yemen", "🇾🇪"),
    ("nepal", "Nepal", "🇳🇵"),
    ("ethiopia", "Ethiopia", "🇪🇹"),
]

GET_NUMBER_PAGE3: List[Tuple[str,str,str]] = [
    ("uzbekistan", "Uzbekistan", "🇺🇿"),
    ("madagascar", "Madagascar", "🇲🇬"),
    ("ivorycoast", "Ivory Coast", "🇨🇮"),
    ("benin", "Benin", "🇧🇯"),
]

# Fake name countries — includes Vietnam & Kosovo
FAKE_NAME_COUNTRIES: List[Tuple[str,str,str]] = [
    ("usa", "United States", "🇺🇸"),
    ("bangladesh", "Bangladesh", "🇧🇩"),
    ("vietnam", "Vietnam", "🇻🇳"),
    ("kosovo", "Kosovo", "🇽🇰"),
]

MASTER_COUNTRIES: List[Tuple[str,str,str]] = GET_NUMBER_PAGE1 + GET_NUMBER_PAGE2 + GET_NUMBER_PAGE3 + FAKE_NAME_COUNTRIES

# ---------------- DB init ----------------
def init_db():
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            last_active INTEGER,
            numbers_taken INTEGER DEFAULT 0,
            names_taken INTEGER DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS numbers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            country TEXT,
            number TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS fake_names (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            country TEXT,
            name TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS name_assigned (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            country TEXT,
            name TEXT,
            assigned_at INTEGER
        )
    """)
    # settings table to store support username etc.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    con.commit()
    con.close()

init_db()

# ---------------- FSM ----------------
class UploadState(StatesGroup):
    waiting_for_file = State()

class BroadcastState(StatesGroup):
    waiting_for_text = State()

# ---------------- Helpers ----------------
def now_ts() -> int:
    return int(datetime.now().timestamp())

def dhaka_time_str(ts: int) -> str:
    if not ts:
        return "Never"
    return datetime.fromtimestamp(ts, BD_TZ).strftime("%I:%M %p, %d-%b-%Y")

def register_user(user: types.User):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    ts = now_ts()
    cur.execute("INSERT OR IGNORE INTO users(user_id, username, first_name, last_active) VALUES(?,?,?,?)",
                (user.id, user.username or "", user.first_name or "", ts))
    cur.execute("UPDATE users SET username=?, first_name=?, last_active=? WHERE user_id=?",
                (user.username or "", user.first_name or "", ts, user.id))
    con.commit()
    con.close()

def all_user_ids() -> List[int]:
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT user_id FROM users")
    rows = cur.fetchall()
    con.close()
    return [r[0] for r in rows]

def add_numbers_bulk(country: str, items: List[str]) -> int:
    rows = [(country, s.strip()) for s in items if s and s.strip()]
    if not rows:
        return 0
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.executemany("INSERT INTO numbers(country, number) VALUES(?,?)", rows)
    con.commit()
    added = cur.rowcount
    con.close()
    return added

def add_names_bulk(country: str, items: List[str]) -> int:
    rows = [(country, s.strip()) for s in items if s and s.strip()]
    if not rows:
        return 0
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.executemany("INSERT INTO fake_names(country, name) VALUES(?,?)", rows)
    con.commit()
    added = cur.rowcount
    con.close()
    return added

def counts_numbers() -> Dict[str,int]:
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT country, COUNT(*) FROM numbers GROUP BY country")
    rows = cur.fetchall()
    con.close()
    return {r[0]: r[1] for r in rows}

def counts_names() -> Dict[str,int]:
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT country, COUNT(*) FROM fake_names GROUP BY country")
    rows = cur.fetchall()
    con.close()
    return {r[0]: r[1] for r in rows}

def get_one_number(country: str):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT id, number FROM numbers WHERE country=? ORDER BY id LIMIT 1", (country,))
    row = cur.fetchone()
    con.close()
    return row

def delete_number_by_id(num_id: int):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("DELETE FROM numbers WHERE id=?", (num_id,))
    con.commit()
    con.close()

def increment_user_number(user_id: int):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    ts = now_ts()
    cur.execute("UPDATE users SET numbers_taken = numbers_taken + 1, last_active=? WHERE user_id=?", (ts, user_id))
    con.commit()
    con.close()

def increment_user_name(user_id: int):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    ts = now_ts()
    cur.execute("UPDATE users SET names_taken = names_taken + 1, last_active=? WHERE user_id=?", (ts, user_id))
    con.commit()
    con.close()

def get_unassigned_name_for_user(country: str, user_id: int):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT COUNT(*) FROM fake_names WHERE country=?", (country,))
    total = cur.fetchone()[0]
    if total == 0:
        con.close()
        return None

    cur.execute("SELECT name FROM name_assigned WHERE user_id=? AND country=?", (user_id, country))
    used = set(r[0] for r in cur.fetchall())

    cur.execute("SELECT name FROM fake_names WHERE country=?", (country,))
    all_names = [r[0] for r in cur.fetchall()]

    available = [n for n in all_names if n not in used]
    if not available:
        cur.execute("DELETE FROM name_assigned WHERE user_id=? AND country=?", (user_id, country))
        con.commit()
        available = all_names[:]

    name = random.choice(available)
    ts = now_ts()
    cur.execute("INSERT INTO name_assigned(user_id, country, name, assigned_at) VALUES(?,?,?,?)", (user_id, country, name, ts))
    con.commit()
    con.close()
    return name

# ---------------- Settings (support) helpers ----------------
def set_setting(key: str, value: str):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (key, value))
    con.commit()
    con.close()

def get_setting(key: str) -> str:
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT value FROM settings WHERE key=?", (key,))
    row = cur.fetchone()
    con.close()
    return row[0] if row else ""

def get_support_username() -> str:
    # stored like @username or username (we normalize to without @ for link)
    val = get_setting("support_username") or ""
    if val.startswith("@"):
        return val[1:]
    return val

# ---------------- Keyboards ----------------
def main_menu(is_admin=False):
    # layout as requested:
    # first line: ☎️ Get Number | 👤 Get Name
    # second line: 🔑 Get 2FA Code
    # third line: 🆘 Support
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    if is_admin:
        # Admin button row on top (so admin sees it above other buttons)
        kb.row(KeyboardButton("⚙️ Admin Panel ⚙️"))
    kb.row(KeyboardButton("📞 Get Number"), KeyboardButton("👤 Get Name"))
    kb.row(KeyboardButton("🔑 Get 2FA Code"))
    kb.row(KeyboardButton("🆘 Support"))
    return kb

def build_get_number_page(page:int):
    if page == 1:
        countries = GET_NUMBER_PAGE1
    elif page == 2:
        countries = GET_NUMBER_PAGE2
    else:
        countries = GET_NUMBER_PAGE3
    counts = counts_numbers()
    kb = InlineKeyboardMarkup()
    for code, name, flag in countries:
        cnt = counts.get(code, 0)
        label = f"{flag} {name} — {cnt}"
        kb.add(InlineKeyboardButton(label, callback_data=f"get_{code}"))
    # navigation
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("⬅️ Back", callback_data=f"get_page_{page-1}"))
    if page < 3:
        nav.append(InlineKeyboardButton("➡️ Next", callback_data=f"get_page_{page+1}"))
    if nav:
        kb.row(*nav)
    return kb

def build_fake_name_kb():
    counts = counts_names()
    kb = InlineKeyboardMarkup()
    for code, name, flag in FAKE_NAME_COUNTRIES:
        cnt = counts.get(code, 0)
        label = f"{flag} {name} — {cnt}"
        kb.add(InlineKeyboardButton(label, callback_data=f"fake_{code}"))
    return kb

def number_reply_kb(country_code: str):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("🔄 Change Number", callback_data=f"change_{country_code}"))
    kb.add(InlineKeyboardButton("🔑 OTP Group", url=OTP_GROUP_URL))
    return kb

def name_reply_kb():
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("⬅️ Back to Main Menu", callback_data="main"))
    return kb

def admin_panel_kb():
    # Vertical inline buttons (one per line) as requested
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("📊 Bot Statistics", callback_data="stats"))
    kb.add(InlineKeyboardButton("👤 User Statistics", callback_data="users"))
    kb.add(InlineKeyboardButton("📤 Upload Numbers", callback_data="upload_numbers"))
    kb.add(InlineKeyboardButton("📤 Upload Fake Names", callback_data="upload_names"))
    kb.add(InlineKeyboardButton("🗑 Remove Numbers", callback_data="remove_numbers"))
    kb.add(InlineKeyboardButton("🗑 Remove Fake Names", callback_data="remove_names"))
    kb.add(InlineKeyboardButton("📩 Broadcast", callback_data="broadcast"))
    kb.add(InlineKeyboardButton("⚙️ Set Support", callback_data="set_support"))
    kb.add(InlineKeyboardButton("⬅️ Back", callback_data="main"))
    return kb

# ---------------- 2FA Helpers ----------------
BASE32_RE = re.compile(r"^[A-Z2-7]+$")

def normalize_secret(text: str) -> str:
    secret = (text or "").strip().replace(" ", "").upper()
    if secret.lower().startswith("otpauth://"):
        m = re.search(r"secret=([A-Z2-7]+)", secret, re.IGNORECASE)
        if m:
            secret = m.group(1).upper()
    return secret

# ---------------- Handlers ----------------
@dp.message_handler(commands=["start"])
async def cmd_start(msg: types.Message):
    register_user(msg.from_user)
    is_admin = msg.from_user.id in ADMIN_IDS
    welcome = ("Welcome ! 👋\n\n"
               "নিচের বাটনগুলো থেকে চয়েস করুন —\n\n"
               "☎️ Get Number  —  নাম্বার নিতে\n"
               "👤 Get Name   —  ফেক নাম পেতে\n"
               "🔑 Get 2FA Code —  2FA কোড জেনারেটর\n"
               "🆘 Support    —  সাপোর্ট\n")
    await msg.reply(welcome, reply_markup=main_menu(is_admin))

# --- Support button handler (keyboard) ---
@dp.message_handler(lambda m: m.text == "🆘 Support")
async def on_support_request(m: types.Message):
    register_user(m.from_user)
    support_user = get_support_username()
    text = "আপনি যদি কোনো সমস্যায় পড়েন বা সরাসরি সাপোর্ট চান, নিচের বাটনে ক্লিক করুন"
    if support_user:
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton("Contact Support", url=f"https://t.me/{support_user}"))
        await m.reply(text, reply_markup=kb)
    else:
        # no support set
        kb = InlineKeyboardMarkup()
        # show a callback that informs user support not set
        kb.add(InlineKeyboardButton("Contact Support", callback_data="no_support"))
        await m.reply(text + "\n\n(এখনও সাপোর্ট সেট করা হয়নি।)", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data == "no_support")
async def cb_no_support(call: types.CallbackQuery):
    await call.answer("Support এখনও সেট করা নেই। অ্যাডমিনকে জানান।", show_alert=True)

# --- Get Number (pages) ---
@dp.message_handler(lambda m: m.text == "📞 Get Number")
async def on_get_number(m: types.Message):
    register_user(m.from_user)
    await m.reply("🌍 Select a country (Page 1):", reply_markup=build_get_number_page(1))

@dp.callback_query_handler(lambda c: c.data.startswith("get_page_"))
async def cb_get_page(call: types.CallbackQuery):
    page = int(call.data.split("_")[-1])
    await call.message.edit_text("🌍 Select a country:", reply_markup=build_get_number_page(page))
    await call.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("get_") and not c.data.startswith("get_page_"))
async def cb_get_country(call: types.CallbackQuery):
    code = call.data.split("_",1)[1]
    register_user(call.from_user)
    row = get_one_number(code)
    if not row:
        await call.message.reply("❌ এই দেশে কোন নাম্বার পাওয়া যায়নি!", reply_markup=main_menu(call.from_user.id in ADMIN_IDS))
        await call.answer()
        return

    num_id, number = row
    # remove from DB (delivered)
    delete_number_by_id(num_id)
    increment_user_number(call.from_user.id)

    display = next((f"{f} {n}" for cd,n,f in MASTER_COUNTRIES if cd==code), code)

    text = f"❝\n📞 Number ➜ <code>{number}</code>\n\n🌍 Country ➜ {display}\n❞\n\n❗ যদি এই নাম্বার এর কোড এখানে না পেয়ে থাকেন নিচে দেওয়া OTP Group Button এ Click করে চেক করবেন।"
    kb = number_reply_kb(code)
    await call.message.reply(text, reply_markup=kb)
    await call.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("change_"))
async def cb_change(call: types.CallbackQuery):
    code = call.data.split("_",1)[1]
    row = get_one_number(code)
    if not row:
        await call.message.reply("❌ এই দেশে আর নাম্বার নেই!", reply_markup=main_menu(call.from_user.id in ADMIN_IDS))
        await call.answer()
        return
    num_id, number = row
    delete_number_by_id(num_id)
    increment_user_number(call.from_user.id)
    display = next((f"{f} {n}" for cd,n,f in MASTER_COUNTRIES if cd==code), code)
    text = f"❝\n📞 Number ➜ <code>{number}</code>\n\n🌍 Country ➜ {display}\n❞"
    kb = number_reply_kb(code)
    await call.message.reply(text, reply_markup=kb)
    await call.answer()

# --- Get Name ---
@dp.message_handler(lambda m: m.text == "👤 Get Name")
async def on_get_name(m: types.Message):
    register_user(m.from_user)
    kb = build_fake_name_kb()
    await m.reply("👤 Fake Name Generator\n\n🌍 Please choose a country:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data.startswith("fake_"))
async def cb_fake(call: types.CallbackQuery):
    code = call.data.split("_",1)[1]
    register_user(call.from_user)
    name = get_unassigned_name_for_user(code, call.from_user.id)
    if not name:
        await call.message.reply("❌ এই দেশের কোনো নাম পাওয়া যায়নি! অ্যাডমিনকে বলুন নাম আপলোড করতে।", reply_markup=main_menu(call.from_user.id in ADMIN_IDS))
        await call.answer()
        return

    increment_user_name(call.from_user.id)

    display = next((f"{f} {n}" for cd,n,f in MASTER_COUNTRIES if cd==code), code)
    text = (
        "❝\n👤 Fake Name Generated!\n\n"
        f"📝 Name: <code>{name}</code>\n\n"
        "💡 Tip: নামের উপর ট্যাপ করে কপি করুন।\n"
        f"🌍 Country: {display}\n❞"
    )
    kb = name_reply_kb()
    await call.message.reply(text, reply_markup=kb)
    await call.answer()

# --- Admin Panel ---
@dp.message_handler(lambda m: m.text == "⚙️ Admin Panel ⚙️")
async def open_admin(m: types.Message):
    if m.from_user.id not in ADMIN_IDS:
        await m.reply("❌ আপনি অ্যাডমিন নন।")
        return
    # Send admin panel (inline vertical) — appears as a separate message, so it's above the main menu in chat
    await m.reply("⚙️ Admin Panel ⚙️:", reply_markup=admin_panel_kb())

# Stats & Users
@dp.callback_query_handler(lambda c: c.data == "stats")
async def cb_stats(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    con = sqlite3.connect(DB_FILE); cur = con.cursor()
    cur.execute("SELECT COUNT(*) FROM users"); total_users = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM numbers"); total_numbers = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM fake_names"); total_names = cur.fetchone()[0]
    lines = [
        "📊 Bot Statistics:",
        f"👥 Total Users: {total_users}",
        f"📞 Total Numbers: {total_numbers}",
        f"👤 Total Fake Names: {total_names}",
        "",
        "📌 Country Wise (Numbers):"
    ]
    num_counts = counts_numbers()
    for cd, nm, fl in GET_NUMBER_PAGE1 + GET_NUMBER_PAGE2 + GET_NUMBER_PAGE3:
        lines.append(f"{fl} {nm} — {num_counts.get(cd,0)}")
    await call.message.reply("\n".join(lines), reply_markup=admin_panel_kb())
    await call.answer()

@dp.callback_query_handler(lambda c: c.data == "users")
async def cb_users(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    con = sqlite3.connect(DB_FILE); cur = con.cursor()
    cur.execute("SELECT user_id, username, first_name, numbers_taken, names_taken, last_active FROM users ORDER BY last_active DESC LIMIT 50")
    rows = cur.fetchall()
    con.close()
    lines = ["👤 User Statistics (last 50):", ""]
    for uid, uname, fname, nt, mt, last in rows:
        uname_disp = f"@{uname}" if uname else "(no username)"
        last_str = dhaka_time_str(last) if last else "Never"
        lines.append(f"• {fname or '-'} ({uname_disp}) — Numbers: {nt} Names: {mt} — Last: {last_str}")
    await call.message.reply("\n".join(lines), reply_markup=admin_panel_kb())
    await call.answer()

# --- Upload Numbers flows ---
@dp.callback_query_handler(lambda c: c.data == "upload_numbers")
async def cb_upload_numbers(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    kb = InlineKeyboardMarkup()
    for cd, nm, fl in GET_NUMBER_PAGE1 + GET_NUMBER_PAGE2 + GET_NUMBER_PAGE3:
        kb.add(InlineKeyboardButton(f"{fl} {nm}", callback_data=f"uploadnum_{cd}"))
    kb.add(InlineKeyboardButton("⬅️ Back", callback_data="main"))
    await call.message.reply("📤 Select country to upload numbers:", reply_markup=kb)
    await call.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("uploadnum_"))
async def cb_uploadnum_choose(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    cd = call.data.split("_",1)[1]
    await state.update_data(upload_type="numbers", country=cd)
    await UploadState.waiting_for_file.set()
    await call.message.reply(f"📤 Send file (.txt/.csv/.xlsx) with numbers for {cd} (one per line or first column).", reply_markup=admin_panel_kb())
    await call.answer()

# --- Upload Names flows ---
@dp.callback_query_handler(lambda c: c.data == "upload_names")
async def cb_upload_names(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    kb = InlineKeyboardMarkup()
    for cd, nm, fl in FAKE_NAME_COUNTRIES:
        kb.add(InlineKeyboardButton(f"{fl} {nm}", callback_data=f"uploadname_{cd}"))
    kb.add(InlineKeyboardButton("⬅️ Back", callback_data="main"))
    await call.message.reply("📤 Select country to upload fake names:", reply_markup=kb)
    await call.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("uploadname_"))
async def cb_uploadname_choose(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    cd = call.data.split("_",1)[1]
    await state.update_data(upload_type="names", country=cd)
    await UploadState.waiting_for_file.set()
    await call.message.reply(f"📤 Send file (.txt/.csv/.xlsx) with fake names for {cd} (one per line or first column).", reply_markup=admin_panel_kb())
    await call.answer()

@dp.message_handler(content_types=["document"], state=UploadState.waiting_for_file)
async def handle_upload_file(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await message.reply("Not allowed"); await state.finish(); return
    data = await state.get_data()
    country = data.get("country")
    utype = data.get("upload_type")
    if not country or not utype:
        await message.reply("Upload cancelled (no country/type)."); await state.finish(); return

    bio = io.BytesIO()
    await message.document.download(destination=bio)
    bio.seek(0)
    fname = message.document.file_name.lower()

    try:
        if fname.endswith(".txt"):
            text = bio.read().decode(errors="ignore")
            items = [ln.strip() for ln in text.splitlines() if ln.strip()]
        elif fname.endswith(".csv"):
            text = bio.read().decode(errors="ignore")
            reader = csv.reader(io.StringIO(text))
            items = [r[0].strip() for r in reader if r and r[0].strip()]
        elif fname.endswith(".xlsx") or fname.endswith(".xls"):
            bio.seek(0)
            wb = load_workbook(bio, read_only=True)
            ws = wb.active
            items = []
            for row in ws.iter_rows(values_only=True):
                if row and row[0]:
                    items.append(str(row[0]).strip())
        else:
            await message.reply("Unsupported file type. Use .txt/.csv/.xlsx"); await state.finish(); return
    except Exception as e:
        logger.exception("Upload parse error: %s", e)
        await message.reply("Failed to parse file."); await state.finish(); return

    added = 0
    if utype == "numbers":
        added = add_numbers_bulk(country, items)
    else:
        added = add_names_bulk(country, items)

    await state.finish()

    # admin summary (Bangla)
    if utype == "numbers":
        counts = counts_numbers()
        title = "Upload Number ✅"
        header = "নাম্বারগুলো দেশ অনুযায়ী Upload করা হয়েছে"
        total_text = f"মোট যোগ করা number: {added} টি"
    else:
        counts = counts_names()
        title = "Upload Fake Names ✅"
        header = "নামগুলো দেশ অনুযায়ী Upload করা হয়েছে"
        total_text = f"মোট যোগ করা name: {added} টি"

    country_lines = []
    for cd, nm, fl in MASTER_COUNTRIES:
        cnt = counts.get(cd, 0)
        if cnt > 0 or cd == country:
            country_lines.append(f"{fl} {nm}: {cnt} টি")

    admin_msg = f"{title}\n\n{header}\n{total_text}\n\nCountry Wise:\n" + "\n".join(country_lines)
    await message.reply(admin_msg, reply_markup=admin_panel_kb())

    # notify users
    if utype == "numbers":
        notify_text = f"🎉 নতুন নাম্বার যোগ হয়েছে!\n\n{country.upper()} এ {added} টি নাম্বার যোগ করা হয়েছে।\nএখন আপনি 📞 Get Number থেকে নাম নিতে পারেন।"
    else:
        notify_text = f"🎉 নতুন নাম যোগ হয়েছে!\n\n{country.upper()} এ {added} টি fake name যোগ করা হয়েছে।\nএখন আপনি 👤 Get Name থেকে নাম নিতে পারেন।"
    uids = all_user_ids()
    for uid in uids:
        try:
            await bot.send_message(uid, notify_text)
        except Exception:
            pass

# --- Remove Numbers / Names ---
@dp.callback_query_handler(lambda c: c.data == "remove_numbers")
async def cb_remove_numbers(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    kb = InlineKeyboardMarkup()
    for cd, nm, fl in GET_NUMBER_PAGE1 + GET_NUMBER_PAGE2 + GET_NUMBER_PAGE3:
        kb.add(InlineKeyboardButton(f"{fl} {nm}", callback_data=f"remnum_{cd}"))
    kb.add(InlineKeyboardButton("⬅️ Back", callback_data="main"))
    await call.message.reply("🗑 Select country to remove ALL numbers:", reply_markup=kb)
    await call.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("remnum_"))
async def cb_remnum(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    cd = call.data.split("_",1)[1]
    con = sqlite3.connect(DB_FILE); cur = con.cursor()
    cur.execute("DELETE FROM numbers WHERE country=?", (cd,))
    con.commit(); con.close()
    await call.message.reply(f"🗑 All numbers for {cd.upper()} removed!", reply_markup=admin_panel_kb())
    await call.answer()

@dp.callback_query_handler(lambda c: c.data == "remove_names")
async def cb_remove_names(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    kb = InlineKeyboardMarkup()
    for cd, nm, fl in FAKE_NAME_COUNTRIES:
        kb.add(InlineKeyboardButton(f"{fl} {nm}", callback_data=f"remname_{cd}"))
    kb.add(InlineKeyboardButton("⬅️ Back", callback_data="main"))
    await call.message.reply("🗑 Select country to remove ALL fake names:", reply_markup=kb)
    await call.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("remname_"))
async def cb_remname(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    cd = call.data.split("_",1)[1]
    con = sqlite3.connect(DB_FILE); cur = con.cursor()
    cur.execute("DELETE FROM fake_names WHERE country=?", (cd,))
    con.commit(); con.close()
    await call.message.reply(f"🗑 All fake names for {cd.upper()} removed!", reply_markup=admin_panel_kb())
    await call.answer()

# --- Broadcast ---
@dp.callback_query_handler(lambda c: c.data == "broadcast")
async def cb_broadcast(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    await BroadcastState.waiting_for_text.set()
    await call.message.reply("📩 Send the message to broadcast to all users (text only).", reply_markup=admin_panel_kb())

@dp.message_handler(state=BroadcastState.waiting_for_text, content_types=types.ContentTypes.TEXT)
async def cb_broadcast_send(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await message.reply("Not allowed"); await state.finish(); return
    text = message.text
    uids = all_user_ids()
    sent = 0
    for uid in uids:
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception:
            pass
    await message.reply(f"✅ Broadcast sent to {sent} users.", reply_markup=admin_panel_kb())
    await state.finish()

# --- Set Support (admin) flow ---
@dp.callback_query_handler(lambda c: c.data == "set_support")
async def cb_set_support(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Not allowed", show_alert=True); return
    await call.message.reply("Send command: /setsupport @username  (উদাহরণ: /setsupport @support_bot )", reply_markup=admin_panel_kb())
    await call.answer()

@dp.message_handler(commands=["setsupport"])
async def cmd_set_support(m: types.Message):
    if m.from_user.id not in ADMIN_IDS:
        await m.reply("Not allowed"); return
    # expect: /setsupport @username  OR /setsupport username
    parts = (m.text or "").strip().split()
    if len(parts) < 2:
        await m.reply("ব্যবহার: /setsupport @username\nউদাহরণ: /setsupport @my_support")
        return
    username = parts[1].strip()
    # normalize
    if username.startswith("@"):
        username = username[1:]
    # basic validation: username allowed chars
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        await m.reply("Invalid username format. শুধুমাত্র @username (5-32 chars, letters/digits/underscore)।")
        return
    set_setting("support_username", username)
    await m.reply(f"Support username সেট করা হল: @{username}", reply_markup=admin_panel_kb())

# --- Main/back fallback ---
@dp.callback_query_handler(lambda c: c.data == "main")
async def cb_main(call: types.CallbackQuery):
    await call.message.reply("🏠 Main Menu", reply_markup=main_menu(call.from_user.id in ADMIN_IDS))
    await call.answer()

# ---------------- 2FA Handlers ----------------
@dp.message_handler(lambda m: m.text == "🔑 Get 2FA Code")
async def ask_2fa_secret(m: types.Message):
    register_user(m.from_user)
    await m.reply("🔐 আপনার 2FA Secret পাঠান (উদাহরণ: NX4P TK4I MJN3 5V7T 2BQL ...). আপনি সরাসরি secret paste করলেও হবে।")

@dp.message_handler(lambda m: bool(re.fullmatch(r"[A-Za-z2-7\s]{16,64}", (m.text or "").strip())))
async def handle_2fa_secret(m: types.Message):
    # try to treat this as a Base32 secret
    secret_raw = m.text or ""
    secret = normalize_secret(secret_raw)
    if not secret or not BASE32_RE.fullmatch(secret) or not (16 <= len(secret) <= 64):
        # not a valid secret — ignore and let fallback handle
        return
    try:
        totp = pyotp.TOTP(secret)
        code = totp.now()
        period = getattr(totp, "interval", 30)
        remaining = int(period - (time.time() % period))
        spaced = " ".join([secret[i:i+4] for i in range(0, len(secret), 4)])
        msg = (
            "🔐 2FA কোড জেনারেট হয়েছে!\n\n"
            f"📱 কোড: <code>{code}</code>\n"
            f"⏰ মেয়াদ: {remaining} সেকেন্ড\n\n"
            "💡 Google Authenticator এ এই কোড ব্যবহার করুন।\n\n"
            f"ℹ️ Secret Key: <code>{spaced}</code>"
        )
        await m.reply(msg, parse_mode="HTML")
    except Exception as e:
        logger.exception("TOTP error: %s", e)
        await m.reply("❌ Invalid 2FA secret। দয়া করে সঠিক secret পাঠান।")

# Generic fallback (keeps bot friendly)
@dp.message_handler()
async def fallback(message: types.Message):
    register_user(message.from_user)
    await message.reply("Use the menu buttons.", reply_markup=main_menu(message.from_user.id in ADMIN_IDS))

# ---------------- Run ----------------
if __name__ == "__main__":
    logger.info("Starting bot...")
    executor.start_polling(dp, skip_updates=True)
