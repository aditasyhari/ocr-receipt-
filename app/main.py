import sys
import os

# --- FIX: Tambahkan Root Project ke Python Path ---
# Ini wajib ada di paling atas agar Python bisa menemukan module 'app'
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# --------------------------------------------------

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response
from app.db.session import engine, Base
from app.bot.handler import start_telegram_webhook, stop_telegram_webhook, process_telegram_update

# 1. Create Tables (Membuat tabel otomatis jika belum ada)
Base.metadata.create_all(bind=engine)

# 2. Lifecycle Manager (Mengatur Bot Start/Stop)
@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- Saat Server Nyala ---
    print("🚀 Starting Telegram Webhook...")
    await start_telegram_webhook() 
    yield
    # --- Saat Server Mati ---
    print("🛑 Stopping Telegram Webhook...")
    await stop_telegram_webhook()

# 3. Init FastAPI
app = FastAPI(title="OCR Expense System", lifespan=lifespan)

@app.get("/")
def root():
    return {"status": "Webhook Mode Running", "service": "OCR Receipt Bot"}

# 4. ENDPOINT WEBHOOK
@app.post("/webhook")
async def telegram_webhook(request: Request):
    """
    Menerima update JSON dari Telegram dan meneruskannya ke Bot Logic
    """
    try:
        await process_telegram_update(request)
    except Exception as e:
        print(f"Error handling webhook: {e}")
    
    return Response(status_code=200) # Wajib balas 200 OK agar Telegram tidak kirim ulang