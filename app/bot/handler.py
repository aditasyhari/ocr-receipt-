# app/bot/handler.py
import logging
import asyncio
from datetime import datetime
from fastapi import Request
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)
from telegram.request import HTTPXRequest
from telegram.error import TimedOut, NetworkError

from app.core.config import settings
from app.services.ocr_service import ocr_service
from app.db.session import SessionLocal
from app.models.user import User
from app.models.transaction import Transaction
from app.models.transaction_item import TransactionItem

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Timeout besar biar tidak sering TimedOut
ptb_request = HTTPXRequest(
    connect_timeout=60,
    read_timeout=180,
    write_timeout=180,
    pool_timeout=180,
)

ptb_app = (
    Application.builder()
    .token(settings.TELEGRAM_BOT_TOKEN)
    .request(ptb_request)
    .build()
)


# -------------------------
# Helpers
# -------------------------
def parse_date_string(date_str: str):
    if not date_str:
        return None
    formats = [
        "%Y-%m-%d",  # Gemini target utama
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d.%m.%y",
        "%d %b %Y",
        "%d %B %Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt).date()
        except ValueError:
            continue
    return None


def safe_format_rupiah(amount: int) -> str:
    try:
        return f"Rp {int(amount):,}"
    except Exception:
        return "Rp 0"


def _normalize_receipts(result: dict):
    """
    Backward compatible:
    - Jika result punya 'receipts' (multi) -> pakai itu
    - Jika tidak, buat list 1 receipt dari merchant/date/total/items
    """
    receipts = result.get("receipts")
    if isinstance(receipts, list) and receipts:
        cleaned = []
        for r in receipts:
            merchant = (r.get("merchant") or "").strip()
            total = int(r.get("total") or 0)
            items = r.get("items") or []
            if merchant or total > 0 or len(items) > 0:
                cleaned.append(r)
        return cleaned

    # single fallback
    merchant = (result.get("merchant") or "").strip()
    total = int(result.get("total") or 0)
    items = result.get("items") or []
    date = result.get("date")
    if merchant or total > 0 or len(items) > 0:
        return [{"merchant": merchant or "Unknown", "date": date, "total": total, "items": items}]
    return []


async def _safe_send(update: Update, text: str, parse_mode=ParseMode.HTML):
    try:
        return await update.message.reply_text(text, parse_mode=parse_mode)
    except (TimedOut, NetworkError) as e:
        logger.error(f"Telegram send timeout/network: {e}")
        return None


# -------------------------
# Bot Handlers
# -------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_name = update.effective_user.first_name
    await _safe_send(
        update,
        f"👋 Halo {user_name}!\n\n"
        "Saya adalah asisten pencatat pengeluaran otomatis.\n"
        "📸 <b>Kirimkan foto struk</b>, saya akan simpan ke database.\n\n"
        "✅ 1 foto boleh berisi beberapa struk.",
    )


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Status awal (tanpa edit_text agar lebih stabil)
    status = await _safe_send(update, "⏳ Sedang membaca struk... Mohon tunggu.")
    if status is None:
        return

    db = SessionLocal()
    try:
        # Download foto
        try:
            photo_file = await update.message.photo[-1].get_file()
            file_bytes = await photo_file.download_as_bytearray()
        except (TimedOut, NetworkError) as e:
            logger.error(f"Telegram download photo timeout/network: {e}")
            await _safe_send(update, "⚠️ Gagal download foto (timeout). Coba kirim ulang ya.")
            return

        # OCR (Gemini)
        result = ocr_service.process_image(bytes(file_bytes)) or {}
        receipts = _normalize_receipts(result)

        if not receipts:
            await _safe_send(
                update,
                "❌ <b>Gagal Membaca Struk</b>\n\n"
                "Saya tidak menemukan data struk yang valid pada foto ini.\n"
                "<i>Data <b>TIDAK</b> disimpan.</i>\n\n"
                "Tips:\n"
                "1) Foto terang & fokus\n"
                "2) Struk tidak terlipat\n"
                "3) Foto tegak lurus",
            )
            return

        tg_user = update.effective_user

        # Upsert user
        user = db.query(User).filter(User.telegram_id == tg_user.id).first()
        if not user:
            user = User(
                telegram_id=tg_user.id,
                username=tg_user.username,
                full_name=tg_user.full_name,
            )
            db.add(user)
            db.commit()
            db.refresh(user)

        saved_ids = []
        summaries = []

        # Simpan semua struk
        for idx, r in enumerate(receipts, start=1):
            merchant = (r.get("merchant") or "Unknown").strip() or "Unknown"
            parsed_date = parse_date_string(r.get("date"))
            total = int(r.get("total") or 0)
            items = r.get("items") or []

            # Simpan transaksi
            new_trx = Transaction(
                user_id=user.id,
                merchant_name=merchant,
                transaction_date=parsed_date,
                total_amount=total,
                ocr_raw_data=result.get("raw_json"),
                confidence_score=0.0,
            )
            db.add(new_trx)
            db.commit()
            db.refresh(new_trx)

            # Simpan item
            if items:
                db_items = []
                for it in items:
                    name = (it.get("name") or "").strip() or "Unknown"
                    qty = int(it.get("qty") or 1)
                    if qty <= 0:
                        qty = 1
                    price = int(it.get("total_price") or 0)
                    if price < 0:
                        price = 0

                    db_items.append(
                        TransactionItem(
                            transaction_id=new_trx.id,
                            item_name=name,
                            quantity=qty,
                            total_price=price,
                        )
                    )
                db.add_all(db_items)
                db.commit()

            saved_ids.append(new_trx.id)
            summaries.append(
                {
                    "idx": idx,
                    "trx_id": new_trx.id,
                    "merchant": merchant,
                    "date": parsed_date.strftime("%d %B %Y") if parsed_date else "-",
                    "total": total,
                    "items": items,
                }
            )

        # Build reply yang rapi (tanpa debug)
        grand_total = sum(int(s["total"] or 0) for s in summaries)

        header = (
            f"✅ <b>{len(saved_ids)} struk tersimpan</b>\n"
            f"💵 <b>Total gabungan:</b> <code>{safe_format_rupiah(grand_total)}</code>\n\n"
        )

        sep = "━━━━━━━━━━━━━━━━━━━━\n"
        body = ""

        # tampilkan max 5 struk agar tidak kepanjangan
        for s in summaries[:5]:
            body += (
                f"🧾 <b>Struk #{s['idx']}</b> <i>(ID: #{s['trx_id']})</i>\n"
                f"🏢 <b>{s['merchant']}</b>\n"
                f"📅 {s['date']}\n"
                f"💰 <b>{safe_format_rupiah(s['total'])}</b>\n"
            )

            items = s["items"] or []
            if items:
                for it in items[:8]:
                    nm = (it.get("name") or "-").strip()
                    qty = int(it.get("qty") or 1)
                    pr = int(it.get("total_price") or 0)
                    body += f"▫️ {nm} <i>x{qty}</i> — <code>{safe_format_rupiah(pr)}</code>\n"
                if len(items) > 8:
                    body += f"<i>…dan {len(items)-8} item lainnya</i>\n"
            else:
                body += "<i>(Item tidak terdeteksi)</i>\n"

            body += sep

        if len(summaries) > 5:
            body += f"<i>Catatan: {len(summaries)-5} struk lain tersimpan juga (tidak ditampilkan agar ringkas).</i>\n"

        await _safe_send(update, header + body)

    except Exception as e:
        db.rollback()
        logger.error(f"[handle_photo] Error: {e}", exc_info=True)
        await _safe_send(update, f"⚠️ Terjadi kesalahan sistem: {str(e)}")

    finally:
        db.close()


# Register handlers
ptb_app.add_handler(CommandHandler("start", start))
ptb_app.add_handler(MessageHandler(filters.PHOTO, handle_photo))


# -------------------------
# Webhook integration
# -------------------------
async def start_telegram_webhook():
    webhook_url = f"{settings.WEBHOOK_URL}/webhook"
    logger.info(f"🚀 Initializing Telegram Bot with Webhook: {webhook_url}")

    await ptb_app.initialize()
    await ptb_app.start()
    await ptb_app.bot.set_webhook(url=webhook_url)


async def stop_telegram_webhook():
    logger.info("🛑 Stopping Telegram Bot...")
    await ptb_app.stop()
    await ptb_app.shutdown()


async def process_telegram_update(request: Request):
    """
    Webhook harus cepat balas 200.
    Kita proses update lewat background task agar request webhook tidak menggantung.
    """
    try:
        req_json = await request.json()
        update = Update.de_json(req_json, ptb_app.bot)
        if update:
            asyncio.create_task(ptb_app.process_update(update))
    except Exception as e:
        logger.error(f"Error processing update: {e}", exc_info=True)