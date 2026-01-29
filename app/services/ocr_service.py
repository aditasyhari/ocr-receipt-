# app/services/ocr_service.py
import os
import json
import logging
from typing import List, Optional

from pydantic import BaseModel, Field, ValidationError

from google import genai
from google.genai import types

logger = logging.getLogger(__name__)


# =========================
# Pydantic schema (MULTI)
# =========================
class ReceiptItem(BaseModel):
    name: str = Field(..., description="Nama barang")
    qty: int = Field(1, ge=1, description="Jumlah (default 1)")
    total_price: int = Field(..., ge=0, description="Harga total item (rupiah integer)")


class ReceiptResult(BaseModel):
    merchant: str = Field(..., description="Nama toko/merchant")
    date: Optional[str] = Field(None, description="Tanggal format YYYY-MM-DD atau null")
    items: List[ReceiptItem] = Field(default_factory=list)
    total: int = Field(0, ge=0, description="Total belanja (bukan tunai/bayar/kembalian)")


class MultiReceiptResult(BaseModel):
    receipts: List[ReceiptResult] = Field(default_factory=list)
    lines: Optional[List[str]] = Field(None, description="Debug: baris teks yang dibaca")
    warnings: Optional[List[str]] = Field(None, description="Debug: catatan jika ada keraguan")


# =========================
# Helpers
# =========================
def _guess_mime(image_bytes: bytes) -> str:
    if len(image_bytes) >= 2 and image_bytes[0] == 0xFF and image_bytes[1] == 0xD8:
        return "image/jpeg"
    if len(image_bytes) >= 4 and image_bytes[:4] == b"\x89PNG":
        return "image/png"
    return "image/jpeg"


def _strip_json_fences(text: str) -> str:
    if not text:
        return text
    t = text.strip()
    if t.startswith("```"):
        lines = t.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return t


def _safe_int(x, default=0) -> int:
    try:
        return int(x)
    except Exception:
        return default


# =========================
# OCR Service (Gemini)
# =========================
class OCRService:
    def __init__(self):
        self._client = None
        self.model_name = "gemini-2.5-flash"
        logger.info("OCRService initialized (multi-receipt). Client is lazy.")

    def _get_api_key(self) -> Optional[str]:
        # 1) dari settings (paling stabil)
        try:
            from app.core.config import settings
            if getattr(settings, "gemini_api_key", None):
                return str(settings.gemini_api_key).strip()
            if getattr(settings, "google_api_key", None):
                return str(settings.google_api_key).strip()
        except Exception:
            pass

        # 2) fallback env
        for k in ["GEMINI_API_KEY", "GOOGLE_API_KEY", "gemini_api_key", "google_api_key"]:
            v = os.getenv(k)
            if v and v.strip():
                return v.strip()
        return None

    def _client_or_raise(self):
        if self._client is not None:
            return self._client

        api_key = self._get_api_key()
        if not api_key:
            raise ValueError(
                "Gemini API key tidak ditemukan. Set env GEMINI_API_KEY atau GOOGLE_API_KEY."
            )
        self._client = genai.Client(api_key=api_key)
        return self._client

    def process_image(self, image_bytes: bytes):
        """
        Return dict:
        {
          "receipts": [
             {merchant,date,total,items:[{name,qty,total_price}]}
          ],
          "raw_json": "...",
          "debug_lines": [...],
          "debug_best_candidate": "gemini"
        }
        """
        mime = _guess_mime(image_bytes)

        prompt = """
Anda adalah sistem ekstraksi struk belanja Indonesia.
Satu gambar bisa berisi 1 atau LEBIH dari 1 struk.

Keluarkan JSON VALID sesuai schema:
{
  "receipts": [
    {
      "merchant": string,
      "date": "YYYY-MM-DD" | null,
      "items": [{"name": string, "qty": number, "total_price": number}],
      "total": number
    }
  ],
  "lines": [string],
  "warnings": [string]
}

Aturan:
- Jika hanya ada 1 struk, "receipts" tetap array berisi 1 objek.
- Pastikan item antar struk TIDAK tercampur.
- "total" adalah TOTAL BELANJA (bukan "Tunai", bukan "Total Bayar", bukan "Kembalian").
- qty default 1 jika tidak ada.
- total_price per item adalah harga total item (rupiah integer), bukan harga satuan.
- Angka harus integer rupiah (tanpa titik/koma).
- Jangan menulis penjelasan di luar JSON.
"""

        try:
            client = self._client_or_raise()

            response = client.models.generate_content(
                model=self.model_name,
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime),
                    prompt,
                ],
                config={
                    "response_mime_type": "application/json",
                    "response_schema": MultiReceiptResult,
                    "temperature": 0.2,
                },
            )

            parsed: Optional[MultiReceiptResult] = getattr(response, "parsed", None)

            if parsed is None:
                raw = _strip_json_fences(getattr(response, "text", "") or "")
                data = json.loads(raw)
                parsed = MultiReceiptResult.model_validate(data)

            receipts_out = []
            for r in parsed.receipts:
                items_out = []
                for it in r.items:
                    name = (it.name or "").strip()
                    if not name:
                        continue
                    items_out.append(
                        {
                            "name": name,
                            "qty": max(1, _safe_int(it.qty, 1)),
                            "total_price": max(0, _safe_int(it.total_price, 0)),
                        }
                    )

                receipts_out.append(
                    {
                        "merchant": (r.merchant or "Unknown").strip() or "Unknown",
                        "date": r.date,
                        "total": max(0, _safe_int(r.total, 0)),
                        "items": items_out,
                    }
                )

            # minimal sanity: kalau Gemini kosong, anggap gagal
            if not receipts_out:
                return {
                    "receipts": [],
                    "merchant": "Gagal Baca",
                    "date": None,
                    "total": 0,
                    "items": [],
                    "raw_json": json.dumps({"error": "no_receipts"}, ensure_ascii=False),
                    "debug_lines": (parsed.lines or [])[:200] if parsed else [],
                    "debug_best_candidate": "gemini",
                }

            debug_lines = parsed.lines or []
            raw_json = {
                "receipts": receipts_out,
                "warnings": parsed.warnings or [],
                "lines": debug_lines[:200],
            }

            return {
                "receipts": receipts_out,
                # backward compatible (ambil receipt pertama)
                "merchant": receipts_out[0].get("merchant"),
                "date": receipts_out[0].get("date"),
                "total": receipts_out[0].get("total"),
                "items": receipts_out[0].get("items"),
                "raw_json": json.dumps(raw_json, ensure_ascii=False)[:4000],
                "debug_lines": debug_lines[:200],
                "debug_best_candidate": "gemini",
            }

        except ValidationError as ve:
            logger.error(f"Gemini schema validation error: {ve}")
            return {
                "receipts": [],
                "merchant": "Gagal Baca",
                "date": None,
                "total": 0,
                "items": [],
                "raw_json": str(ve)[:1500],
                "debug_lines": [],
                "debug_best_candidate": "gemini",
            }
        except Exception as e:
            logger.error(f"Gemini OCR error: {e}", exc_info=True)
            return {
                "receipts": [],
                "merchant": "Gagal Baca",
                "date": None,
                "total": 0,
                "items": [],
                "raw_json": str(e)[:1500],
                "debug_lines": [],
                "debug_best_candidate": "gemini",
            }


ocr_service = OCRService()