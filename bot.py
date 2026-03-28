import os
import telebot
from telebot import types
import sqlite3
import time
import io
import fitz  # PyMuPDF
from PIL import Image
import pytesseract
import google.generativeai as genai
from docx2pdf import convert  # Word dan PDF ga o'tkazish uchun

# ================= SOZLAMALAR =================
TOKEN = '8789475236:AAEGloa9K88F8UZMjwmIKUumNwLYdj3-p-c'
ADMIN_ID = 5745296238
GEMINI_API_KEY = 'AIzaSyCiR_KHliLnlqHgPQ00osvkDdXJTssbFY4' 
# ===============================================

# --- GEMINI AI AVTOMATIK ULASH ---
genai.configure(api_key=GEMINI_API_KEY)
generation_config = {"temperature": 0.3, "top_p": 1, "top_k": 32, "max_output_tokens": 2048}
safety_settings = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
]

print("🔍 AI modellar qidirilmoqda...")
try:
    available_models = [m.name for m in genai.list_models() if 'generateContent' in m.supported_generation_methods]
    ishlaydigan_model = next((m for m in available_models if 'flash' in m.lower()), available_models[0])
    print(f"✅ Muvaffaqiyatli ulangan model: {ishlaydigan_model}")
    ai_model = genai.GenerativeModel(model_name=ishlaydigan_model, generation_config=generation_config, safety_settings=safety_settings)
except Exception as e:
    print(f"⚠️ AI xatosi: {e}")
    ai_model = None

bot = telebot.TeleBot(TOKEN)

# --- MA'LUMOTLAR BAZASI ---
conn = sqlite3.connect('bot_database.db', check_same_thread=False)
cursor = conn.cursor()
cursor.execute('''CREATE TABLE IF NOT EXISTS groups (chat_id INTEGER PRIMARY KEY)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS blocked_words (word TEXT PRIMARY KEY)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS warnings (user_id INTEGER, chat_id INTEGER, count INTEGER, penalty INTEGER, UNIQUE(user_id, chat_id))''')
cursor.execute('''CREATE TABLE IF NOT EXISTS channels (channel_username TEXT PRIMARY KEY)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)''')
cursor.execute('''INSERT OR IGNORE INTO settings (key, value) VALUES ('mandatory_sub', 'off')''')
conn.commit()

# --- YORDAMCHI FUNKSIYALAR ---
def get_setting(key):
    cursor.execute('SELECT value FROM settings WHERE key=?', (key,))
    row = cursor.fetchone()
    return row[0] if row else 'off'

def toggle_setting(key):
    current = get_setting(key)
    new_val = 'on' if current == 'off' else 'off'
    cursor.execute('UPDATE settings SET value=? WHERE key=?', (new_val, key))
    conn.commit()
    return new_val

def is_admin(chat_id, user_id):
    if user_id == ADMIN_ID: return True
    try:
        admins = bot.get_chat_administrators(chat_id)
        for admin in admins:
            if admin.user.id == user_id: return True
    except: pass
    return False

def check_subscription(user_id):
    cursor.execute('SELECT channel_username FROM channels')
    channels = cursor.fetchall()
    unsubscribed_channels = []
    for ch in channels:
        try:
            status = bot.get_chat_member(ch[0], user_id).status
            if status in ['left', 'kicked']: unsubscribed_channels.append(ch[0])
        except: pass
    return unsubscribed_channels

def add_warning_and_check(user_id, chat_id):
    cursor.execute('SELECT count FROM warnings WHERE user_id=? AND chat_id=?', (user_id, chat_id))
    row = cursor.fetchone()
    count = (row[0] + 1) if row else 1
    cursor.execute('INSERT OR REPLACE INTO warnings (user_id, chat_id, count, penalty) VALUES (?, ?, ?, 0)', (user_id, chat_id, count))
    conn.commit()
    return count

# --- ADMIN PANEL ---
def get_admin_keyboard():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    markup.add("➕ Taqiq so'z qo'shish", "➖ Taqiq so'zni o'chirish")
    markup.add("📜 Taqiq so'zlar ro'yxati", "📢 Xabar tarqatish")
    markup.add("➕ Kanal qo'shish (Obuna)", "➖ Kanalni o'chirish")
    markup.add("📋 Kanallar ro'yxati", "📊 Statistika")
    status = "🟢 YOQILGAN" if get_setting('mandatory_sub') == 'on' else "🔴 O'CHIRILGAN"
    markup.add(f"🔄 Majburiy obuna: {status}")
    return markup

@bot.message_handler(commands=['start', 'admin'])
def send_welcome(message):
    if message.chat.type == 'private':
        if message.from_user.id == ADMIN_ID:
            bot.send_message(message.chat.id, "👨‍💻 Asosiy Admin Paneliga xush kelibsiz!", reply_markup=get_admin_keyboard())
        else:
            if get_setting('mandatory_sub') == 'on':
                unsub_channels = check_subscription(message.from_user.id)
                if unsub_channels:
                    markup = types.InlineKeyboardMarkup()
                    for ch in unsub_channels: markup.add(types.InlineKeyboardButton("➕ A'zo bo'lish", url=f"https://t.me/{ch.replace('@', '')}"))
                    bot.send_message(message.chat.id, "🤖 Salom! Botdan foydalanish uchun kanallarga a'zo bo'ling:", reply_markup=markup)
                    return
            bot.send_message(message.chat.id, "Salom! Masalani yechish uchun 'savol:' deb yozing yoki Word fayl tashlab 'pdf qil' deng.")

# --- ADMIN TUGMALARI ISHLASHI ---
admin_states = {}

@bot.message_handler(func=lambda message: message.chat.type == 'private' and message.from_user.id == ADMIN_ID and (message.text in ["➕ Taqiq so'z qo'shish", "➖ Taqiq so'zni o'chirish", "📜 Taqiq so'zlar ro'yxati", "📢 Xabar tarqatish", "➕ Kanal qo'shish (Obuna)", "➖ Kanalni o'chirish", "📋 Kanallar ro'yxati", "📊 Statistika"] or (message.text and message.text.startswith("🔄 Majburiy obuna"))))
def admin_buttons(message):
    text = message.text

    if text.startswith("🔄 Majburiy obuna"):
        toggle_setting('mandatory_sub')
        bot.send_message(message.chat.id, "Majburiy obuna holati o'zgardi!", reply_markup=get_admin_keyboard())
    elif text == "➕ Taqiq so'z qo'shish":
        bot.send_message(message.chat.id, "Bloklanishi kerak bo'lgan so'zni yuboring:")
        admin_states[message.from_user.id] = 'waiting_for_word'
    elif text == "➖ Taqiq so'zni o'chirish":
        bot.send_message(message.chat.id, "O'chirilishi kerak bo'lgan so'zni yuboring:")
        admin_states[message.from_user.id] = 'waiting_for_remove_word'
    elif text == "📜 Taqiq so'zlar ro'yxati":
        cursor.execute('SELECT word FROM blocked_words')
        words = cursor.fetchall()
        word_list = "\n".join([f"• {w[0]}" for w in words]) if words else "Ro'yxat bo'sh."
        bot.send_message(message.chat.id, f"📋 *Taqiqlangan so'zlar:*\n\n{word_list}", parse_mode="Markdown")
    elif text == "📢 Xabar tarqatish":
        bot.send_message(message.chat.id, "Guruhlarga tarqatiladigan xabarni yuboring:")
        admin_states[message.from_user.id] = 'waiting_for_broadcast'
    elif text == "➕ Kanal qo'shish (Obuna)":
        bot.send_message(message.chat.id, "Kanal username'ini @ bilan yuboring (Masalan: @NegaFizika2011):")
        admin_states[message.from_user.id] = 'waiting_for_channel'
    elif text == "➖ Kanalni o'chirish":
        bot.send_message(message.chat.id, "O'chiriladigan kanal username'ini yuboring:")
        admin_states[message.from_user.id] = 'waiting_for_remove_channel'
    elif text == "📋 Kanallar ro'yxati":
        cursor.execute('SELECT channel_username FROM channels')
        channels = cursor.fetchall()
        ch_list = "\n".join([f"• {ch[0]}" for ch in channels]) if channels else "Ro'yxat bo'sh."
        bot.send_message(message.chat.id, f"📢 *Majburiy kanallar:*\n\n{ch_list}", parse_mode="Markdown")
    elif text == "📊 Statistika":
        cursor.execute('SELECT COUNT(*) FROM groups')
        bot.send_message(message.chat.id, f"📊 *Bot statistikasi:*\n\nNazorat qilinayotgan guruhlar: {cursor.fetchone()[0]} ta", parse_mode="Markdown")

@bot.message_handler(func=lambda message: message.chat.type == 'private' and message.from_user.id == ADMIN_ID and admin_states.get(message.from_user.id), content_types=['text', 'photo', 'video', 'document'])
def process_admin_input(message):
    state = admin_states.get(message.from_user.id)
    if state == 'waiting_for_word' and message.content_type == 'text':
        cursor.execute('INSERT OR IGNORE INTO blocked_words VALUES (?)', (message.text.lower().strip(),))
        conn.commit(); bot.send_message(message.chat.id, "✅ So'z qo'shildi!"); del admin_states[message.from_user.id]
    elif state == 'waiting_for_remove_word' and message.content_type == 'text':
        cursor.execute('DELETE FROM blocked_words WHERE word=?', (message.text.lower().strip(),))
        conn.commit(); bot.send_message(message.chat.id, "🗑 So'z o'chirildi."); del admin_states[message.from_user.id]
    elif state == 'waiting_for_channel' and message.content_type == 'text':
        cursor.execute('INSERT OR IGNORE INTO channels VALUES (?)', (message.text.strip(),))
        conn.commit(); bot.send_message(message.chat.id, "✅ Kanal qo'shildi! Botni u yerga admin qiling."); del admin_states[message.from_user.id]
    elif state == 'waiting_for_remove_channel' and message.content_type == 'text':
        cursor.execute('DELETE FROM channels WHERE channel_username=?', (message.text.strip(),))
        conn.commit(); bot.send_message(message.chat.id, "🗑 Kanal o'chirildi."); del admin_states[message.from_user.id]
    elif state == 'waiting_for_broadcast':
        cursor.execute('SELECT chat_id FROM groups')
        count = 0
        bot.send_message(message.chat.id, "⏳ Tarqatilmoqda...")
        for group in cursor.fetchall():
            try: bot.copy_message(chat_id=group[0], from_chat_id=message.chat.id, message_id=message.message_id); count += 1
            except: cursor.execute('DELETE FROM groups WHERE chat_id=?', (group[0],)); conn.commit()
        bot.send_message(message.chat.id, f"✅ Xabar {count} ta guruhga yuborildi."); del admin_states[message.from_user.id]

@bot.message_handler(content_types=['new_chat_members'])
def on_user_joins(message):
    for member in message.new_chat_members:
        if member.id == bot.get_me().id:
            cursor.execute('INSERT OR IGNORE INTO groups (chat_id) VALUES (?)', (message.chat.id,))
            conn.commit()
            bot.send_message(message.chat.id, "Assalomu alaykum! Bot to'liq ishlashi uchun To'liq Admin huquqini bering.")

# --- ASOSIY XABARLAR (AI, PDF QILISH VA REKLAMA) ---
@bot.message_handler(content_types=['text', 'photo', 'document'])
def check_messages(message):
    chat_type = message.chat.type
    chat_id = message.chat.id
    user_id = message.from_user.id
    
    caption = message.caption if message.caption else ""
    text_content = (message.text if message.text else caption).lower()

    replied = message.reply_to_message

    # ==========================================
    # 1. WORD FAYLNI PDF QILISH FUNKSIYASI
    # ==========================================
    if 'pdf qil' in text_content or 'pdf ga' in text_content:
        target_doc = message.document if message.document else (replied.document if replied else None)
        
        if target_doc and target_doc.file_name.endswith(('.docx', '.doc')):
            msg = bot.reply_to(message, "⏳ Word fayl PDF ga o'girilmoqda, kuting...")
            bot.send_chat_action(chat_id, 'upload_document')
            try:
                file_info = bot.get_file(target_doc.file_id)
                downloaded_file = bot.download_file(file_info.file_path)
                
                input_path = f"temp_{user_id}.docx"
                output_path = f"temp_{user_id}.pdf"
                
                with open(input_path, "wb") as f: f.write(downloaded_file)
                convert(input_path, output_path)
                
                with open(output_path, "rb") as f:
                    bot.send_document(chat_id, f, reply_to_message_id=message.message_id)
                
                bot.delete_message(chat_id, msg.message_id)
                os.remove(input_path); os.remove(output_path)
            except Exception as e:
                print(f"PDF xatosi: {e}")
                bot.edit_message_text(f"⚠️ PDF ga o'girishda xatolik! Kompyuterda Microsoft Word dasturi ochiq yoki o'rnatilgan bo'lishi kerak. Xato kodi: {e}", chat_id, msg.message_id)
            return

    # ==========================================
    # 2. AI YECHIM QISMI (Rasm, PDF, Matn)
    # ==========================================
    ai_triggers = ['savol:', '!yechim', 'javob ber', 'yechim kerak', 'bot yechib ber', 'yordam']
    
    if any(trigger in text_content for trigger in ai_triggers):
        if get_setting('mandatory_sub') == 'on' and user_id != ADMIN_ID:
            unsubs = check_subscription(user_id)
            if unsubs:
                markup = types.InlineKeyboardMarkup()
                for ch in unsubs: markup.add(types.InlineKeyboardButton("➕ A'zo bo'lish", url=f"https://t.me/{ch.replace('@', '')}"))
                bot.reply_to(message, "⚠️ **Yechim ko'rish uchun kanallarga a'zo bo'ling!**", reply_markup=markup, parse_mode="Markdown")
                return

        if ai_model is None:
            bot.reply_to(message, "⚠️ AI tizimi ulanmagan.")
            return

        bot.send_chat_action(chat_id, 'typing')
        qoida = "Sen 'Nega Fizika' yordamchisisan. O'TA QISQA yechim ber. LaTeX kodlarini mutlaqo ishlatma. Faqat matn qaytar: 1.Berilganlar 2.Formula 3.Yechim."

        target_photo = None
        target_doc = None

        # To'g'ridan-to'g'ri yoki reply orqali rasm/pdf borligini aniqlash
        if message.content_type == 'photo': target_photo = message.photo
        elif replied and replied.content_type == 'photo': target_photo = replied.photo

        if message.content_type == 'document': target_doc = message.document
        elif replied and replied.content_type == 'document': target_doc = replied.document

        try:
            # AGAR RASM BO'LSA
            if target_photo:
                file_info = bot.get_file(target_photo[-1].file_id)
                img = Image.open(io.BytesIO(bot.download_file(file_info.file_path))).convert('RGB')
                response = ai_model.generate_content([f"{qoida}\nSavol rasmda. Matnli qism: {text_content}", img])
            
            # AGAR PDF FAYL BO'LSA
            elif target_doc and target_doc.mime_type == 'application/pdf':
                file_info = bot.get_file(target_doc.file_id)
                pdf_doc = fitz.open(stream=io.BytesIO(bot.download_file(file_info.file_path)), filetype="pdf")
                pix = pdf_doc.load_page(0).get_pixmap(matrix=fitz.Matrix(2, 2))
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                response = ai_model.generate_content([f"{qoida}\nSavol PDF faylda. Matnli qism: {text_content}", img])
                pdf_doc.close()
            
            # FAQAT MATN BO'LSA
            else:
                response = ai_model.generate_content(f"{qoida}\nSavol: {text_content}")
            
            try: bot.reply_to(message, f"🤖 **Nega Fizika Yechimi:**\n\n{response.text}", parse_mode="Markdown")
            except: bot.reply_to(message, f"🤖 Nega Fizika Yechimi:\n\n{response.text}")

        except Exception as e:
            print(f"GEMINI XATOSI: {e}")
            # Xatolikning aniq sababini ko'rsatamiz
            bot.reply_to(message, f"⚠️ Kechirasiz, AI xatolik berdi:\n\n`{str(e)}`\n\nBu Google serverlaridagi API limit (kvota) tugagani yoki internetda uzilish bo'lganini bildiradi.")
        return 

    # ==========================================
    # 3. ANTI-REKLAMA (Faqat guruhda)
    # ==========================================
    if chat_type == 'private' or is_admin(chat_id, user_id): return

    is_bad = False
    if any(link in text_content for link in ['http', 't.me/', 'www.', '@', '.uz', '.com']):
        is_bad = True
    else:
        cursor.execute('SELECT word FROM blocked_words')
        if any(w[0] in text_content for w in cursor.fetchall()): is_bad = True

    if not is_bad and message.content_type == 'photo':
        try:
            file_info = bot.get_file(message.photo[-1].file_id)
            img = Image.open(io.BytesIO(bot.download_file(file_info.file_path))).convert('RGB')
            if any(l in pytesseract.image_to_string(img).lower() for l in ['http', 't.me/', 'www.', '@', '.uz', '.com']):
                is_bad = True
        except Exception: pass

    if is_bad:
        try: bot.delete_message(chat_id, message.message_id)
        except Exception: pass
        
        count = add_warning_and_check(user_id, chat_id)
        mention = f"@{message.from_user.username}" if message.from_user.username else f"[{message.from_user.first_name}](tg://user?id={user_id})"
        
        if count == 1: bot.send_message(chat_id, f"⚠️ {mention} Reklama tarqatmang!!", parse_mode="Markdown")
        elif count == 2:
            try: bot.restrict_chat_member(chat_id, user_id, until_date=int(time.time()) + 10800, can_send_messages=False); bot.send_message(chat_id, f"🚫 {mention} **3 soatga** bloklandi.", parse_mode="Markdown")
            except: pass
        elif count == 3:
            try: bot.restrict_chat_member(chat_id, user_id, until_date=int(time.time()) + 86400, can_send_messages=False); bot.send_message(chat_id, f"🚫 {mention} **1 kunga** bloklandi.", parse_mode="Markdown")
            except: pass
        elif count >= 4:
            try:
                bot.restrict_chat_member(chat_id, user_id, until_date=int(time.time()) + 259200, can_send_messages=False); bot.send_message(chat_id, f"🚫 {mention} **3 kunga** bloklandi.", parse_mode="Markdown")
                if count >= 5: cursor.execute('UPDATE warnings SET count=0 WHERE user_id=? AND chat_id=?', (user_id, chat_id)); conn.commit()
            except: pass

# --- BOTNI ISHGA TUSHIRISH ---
while True:
    try:
        print("🚀 Nega Fizika Boti tarmog'i ulandi. Ishga tushdi...")
        bot.polling(none_stop=True, timeout=60) 
    except Exception as e:
        print(f"Ulanishda xatolik: {e}. 5 soniyadan so'ng qayta ulanadi...")
        time.sleep(5)