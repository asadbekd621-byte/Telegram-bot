import logging
import os
from collections import defaultdict, deque

import requests
from flask import Flask, abort, request

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
# Ixtiyoriy so'z (faqat lotin harflari, raqam, _ yoki -). Webhook'ni himoyalaydi.
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]
# Faqat shu chat botdan foydalana oladi
ALLOWED_CHAT_ID = int(os.environ.get("ALLOWED_CHAT_ID", "8517638937"))
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
# Render bu o'zgaruvchini o'zi beradi
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")

TG = f"https://api.telegram.org/bot{BOT_TOKEN}"
GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

SYSTEM_PROMPT = (
    "Sen SMM mutaxassisining shaxsiy tahlilchi yordamchisisan. "
    "Doim o'zbek tilida, qisqa va aniq javob ber. Telegramda o'qiladi, "
    "shuning uchun uzun matn va murakkab formatlashdan qoch. "
    "Tahlil so'ralsa: avval xulosa, keyin 3-5 ta asosiy punkt, oxirida aniq tavsiyalar."
)

MAX_HISTORY = 20
history = defaultdict(list)
seen_updates = deque(maxlen=200)

app = Flask(__name__)


def send(chat_id, text):
    for i in range(0, len(text), 4000):
        requests.post(
            f"{TG}/sendMessage",
            json={"chat_id": chat_id, "text": text[i : i + 4000]},
            timeout=20,
        )


def ask_gemini(chat_id):
    msgs = history[chat_id]
    del msgs[:-MAX_HISTORY]
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)

    r = requests.post(
        GEMINI_URL,
        headers={"x-goog-api-key": GEMINI_API_KEY},
        json={
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": msgs,
        },
        timeout=60,
    )
    if r.status_code == 429:
        return None, "Gemini'ning bepul limiti hozircha tugadi. Birozdan keyin urinib ko'ring."
    if not r.ok:
        logging.error("Gemini %s: %s", r.status_code, r.text[:500])
        return None, f"Gemini xatosi {r.status_code} (model: {MODEL}): {r.text[:300]}"
    data = r.json()
    parts = data["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts).strip()
    return text, None


def set_webhook():
    if not BASE_URL:
        logging.warning("RENDER_EXTERNAL_URL yo'q, webhook o'rnatilmadi")
        return
    try:
        r = requests.post(
            f"{TG}/setWebhook",
            json={"url": f"{BASE_URL}/webhook", "secret_token": WEBHOOK_SECRET},
            timeout=20,
        )
        logging.info("setWebhook: %s", r.text)
    except Exception:
        logging.exception("setWebhook xatosi")


@app.get("/")
def health():
    return "ok"


@app.post("/webhook")
def webhook():
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        abort(403)

    update = request.get_json(silent=True) or {}
    uid = update.get("update_id")
    if uid in seen_updates:
        return "ok"
    seen_updates.append(uid)

    msg = update.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    text = msg.get("text")
    if chat_id != ALLOWED_CHAT_ID or not text:
        return "ok"

    if text.startswith("/start"):
        send(chat_id, "Salom! Tahlil topshirig'ini yozing, men javob beraman. /reset - suhbatni tozalash.")
        return "ok"
    if text.startswith("/reset"):
        history[chat_id].clear()
        send(chat_id, "Suhbat tozalandi.")
        return "ok"

    history[chat_id].append({"role": "user", "parts": [{"text": text}]})
    requests.post(f"{TG}/sendChatAction", json={"chat_id": chat_id, "action": "typing"}, timeout=10)

    try:
        answer, error = ask_gemini(chat_id)
    except Exception as e:
        logging.exception("Gemini xatosi")
        history[chat_id].pop()
        send(chat_id, f"Xatolik yuz berdi: {type(e).__name__}: {str(e)[:200]}")
        return "ok"

    if error:
        history[chat_id].pop()
        send(chat_id, error)
        return "ok"

    if not answer:
        history[chat_id].pop()
        send(chat_id, "Javob bo'sh chiqdi, savolni boshqacha yozib ko'ring.")
        return "ok"

    history[chat_id].append({"role": "model", "parts": [{"text": answer}]})
    send(chat_id, answer)
    return "ok"


set_webhook()
