# app/services/ocr_service.py
import io
import re
import cv2
import numpy as np
import logging
from datetime import datetime
from PIL import Image
from paddleocr import PaddleOCR

logging.getLogger("ppocr").setLevel(logging.ERROR)
logger = logging.getLogger(__name__)

PAYMENT_WORDS = ["BAYAR", "TUNAI", "KEMBALI", "KEMBALIAN", "CASH", "DEBIT", "QRIS"]
TOTAL_WORDS = ["TOTAL", "SUBTOTAL", "JUMLAH", "TAGIHAN", "GRAND", "GRAND TOTAL", "HARGA JUAL"]

BLACKLIST_META = [
    r"JL\.?", r"JALAN", r"TELP", r"FAX", r"CALL", r"SMS", r"NPWP",
    r"KEC\.?", r"KAB\.?", r"KOTA", r"POS", r"KASIR", r"MEMBER",
    r"NO\.?\s*TRX", r"NO\.?\s*REF", r"NO\s*NOTA", r"NOTA",
    r"DPP", r"PPN", r"PAJAK", r"DICETAK", r"TERBAYAR", r"WAKTU",
]

MONTH_MAP = {
    # EN
    "JAN": "01", "FEB": "02", "MAR": "03", "APR": "04", "MAY": "05", "JUN": "06",
    "JUL": "07", "AUG": "08", "SEP": "09", "OCT": "10", "NOV": "11", "DEC": "12",
    # ID (optional)
    "JANUARI": "01", "FEBRUARI": "02", "MARET": "03", "APRIL": "04", "MEI": "05", "JUNI": "06",
    "JULI": "07", "AGUSTUS": "08", "SEPTEMBER": "09", "OKTOBER": "10", "NOVEMBER": "11", "DESEMBER": "12",
}

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()

def fix_ocr_digits(s: str) -> str:
    if not s:
        return s
    return (
        s.replace("O", "0").replace("o", "0")
         .replace("I", "1").replace("l", "1").replace("|", "1")
         .replace("S", "5").replace("s", "5")
         .replace("B", "8")
    )

def parse_rupiah_number(text: str):
    """
    Support: 35,000 / 35.000 / Rp 35,000 / 35000 / 100000
    """
    if not text:
        return None
    t = fix_ocr_digits(text).upper().replace("RP", " ").replace("R P", " ")
    m = re.search(r"(\d{1,3}(?:[.,]\d{3})+|\d{4,})", t)
    if not m:
        return None
    digits = re.sub(r"[^\d]", "", m.group(1))
    if not digits:
        return None
    try:
        v = int(digits)
        if 0 < v < 100_000_000:
            return v
    except:
        return None
    return None

def is_noise_line(text: str) -> bool:
    """
    Deteksi baris garbage seperti: EATEXXTtaSsTTSTxZIIy*TII
    - banyak karakter aneh (*, dll)
    - rasio huruf vokal sangat kecil
    - terlalu random (campur upper/lower tanpa spasi)
    """
    t = _norm(text)
    if not t:
        return True

    # karakter aneh -> skip sebagai merchant/nama
    if re.search(r"[*`~^<>|{}\[\]\\]", t):
        return True

    # jika kebanyakan bukan huruf/angka/spasi/tanda baca ringan, anggap noise
    if re.search(r"[^A-Za-z0-9\s.,:/()\-@]", t):
        return True

    up = t.upper()
    letters = len(re.findall(r"[A-Z]", up))
    if letters == 0:
        return False

    vowels = len(re.findall(r"[AEIOU]", up))
    # kalau huruf banyak tapi vokal sangat sedikit, sering noise OCR
    if letters >= 10 and vowels <= 1:
        return True

    return False

class OCRService:
    def __init__(self):
        print("⏳ Loading PaddleOCR Model...")
        self.ocr = PaddleOCR(use_angle_cls=True, lang="en")  # cukup stabil untuk struk
        print("✅ PaddleOCR Ready!")

    # -------- decode (cv2 + PIL fallback) --------
    def _decode_image(self, image_bytes: bytes):
        nparr = np.frombuffer(image_bytes, np.uint8)
        img_bgr = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if img_bgr is None:
            try:
                pil_img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
                img_rgb = np.array(pil_img)
                img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)
            except Exception as e:
                logger.error(f"Decode failed (cv2+PIL): {e}")
                return None

        return img_bgr

    # -------- enhance for OCR --------
    def _enhance(self, img_bgr: np.ndarray):
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        gray = cv2.bilateralFilter(gray, 9, 75, 75)

        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)

        blur = cv2.GaussianBlur(gray, (0, 0), 1.2)
        sharp = cv2.addWeighted(gray, 1.6, blur, -0.6, 0)

        thr = cv2.adaptiveThreshold(
            sharp, 255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            31, 9
        )
        return cv2.cvtColor(thr, cv2.COLOR_GRAY2BGR)

    # -------- recursive raw text extractor --------
    def _recursive_find_text(self, data, out=None):
        if out is None:
            out = []
        if isinstance(data, dict):
            for v in data.values():
                self._recursive_find_text(v, out)
        elif isinstance(data, list):
            for item in data:
                self._recursive_find_text(item, out)
        elif isinstance(data, tuple):
            for item in data:
                self._recursive_find_text(item, out)
        elif isinstance(data, str):
            s = _norm(data)
            if s and s.lower() not in ["nan", "input_path"]:
                out.append(s)
        return out

    # -------- run OCR --------
    def _run_ocr_raw(self, img_bgr: np.ndarray):
        logger.info(f"OCR input shape: {img_bgr.shape} dtype={img_bgr.dtype}")
        try:
            return self.ocr.ocr(img_bgr)
        except Exception as e:
            logger.error(f"OCR error: {e}")
            return None

    # -------- parse tokens from common PaddleOCR structure --------
    def _parse_tokens(self, result):
        if not result:
            return []

        entries = result
        if isinstance(result, list) and len(result) == 1 and isinstance(result[0], list):
            entries = result[0]

        tokens = []
        for entry in entries:
            try:
                if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                    continue

                box = entry[0]
                meta = entry[1]

                text = None
                if isinstance(meta, (list, tuple)):
                    if len(meta) >= 1 and isinstance(meta[0], str):
                        text = meta[0]
                    elif len(meta) == 1 and isinstance(meta[0], (list, tuple)) and len(meta[0]) >= 1 and isinstance(meta[0][0], str):
                        text = meta[0][0]

                if not text:
                    continue

                clean = _norm(text)
                if not clean:
                    continue

                if not isinstance(box, (list, tuple)) or len(box) < 4:
                    continue

                xs = [p[0] for p in box if isinstance(p, (list, tuple)) and len(p) >= 2]
                ys = [p[1] for p in box if isinstance(p, (list, tuple)) and len(p) >= 2]
                if not xs or not ys:
                    continue

                x_min = min(xs)
                x_max = max(xs)
                y_center = (min(ys) + max(ys)) / 2.0

                tokens.append({"text": clean, "x_min": x_min, "x_max": x_max, "y_center": y_center})
            except Exception:
                continue

        tokens.sort(key=lambda t: (t["y_center"], t["x_min"]))
        return tokens

    # -------- group tokens to lines --------
    def _group_tokens_to_lines(self, tokens, y_thresh=14):
        if not tokens:
            return []

        lines = []
        cur = [tokens[0]]
        cur_y = tokens[0]["y_center"]

        def flush(group):
            group.sort(key=lambda t: t["x_min"])
            text = _norm(" ".join(t["text"] for t in group))
            if len(text) >= 2:
                lines.append(text)

        for tok in tokens[1:]:
            if abs(tok["y_center"] - cur_y) <= y_thresh:
                cur.append(tok)
                cur_y = (cur_y * (len(cur) - 1) + tok["y_center"]) / len(cur)
            else:
                flush(cur)
                cur = [tok]
                cur_y = tok["y_center"]

        flush(cur)
        return lines

    # -------------------- EXTRACTORS --------------------
    def _extract_merchant(self, lines):
        top = lines[:20]

        # 1) prefer: gabungkan "BAKOEL" + "PEDESAN" kalau terpisah baris
        for i in range(len(top) - 1):
            a = _norm(top[i]).upper()
            b = _norm(top[i + 1]).upper()
            if a == "BAKOEL" and b == "PEDESAN":
                return "BAKOEL PEDESAN"

        # 2) kalau ada baris lengkap (contoh: "Bakul pedesan genteng") ambil itu
        for ln in top:
            t = _norm(ln)
            up = t.upper()
            if "BAKOEL" in up or "PEDESAN" in up:
                if not is_noise_line(t) and len(t) >= 6:
                    # hindari "min", "general"
                    if t.lower() not in ["min", "general"]:
                        return t

        # 3) scoring kandidat terbaik
        best = None
        best_score = -10
        for ln in top:
            t = _norm(ln)
            if not t or is_noise_line(t):
                continue
            if t.lower() in ["min", "general"]:
                continue
            up = t.upper()
            if any(re.search(p, up) for p in BLACKLIST_META):
                continue
            if len(t) < 6:
                continue

            letters = len(re.findall(r"[A-Z]", up))
            digits = len(re.findall(r"\d", up))
            score = letters - digits

            if score > best_score:
                best_score = score
                best = t

        return best or "Unknown"

    def _extract_date(self, lines):
        """
        Fix tanggal:
        - Prioritas: baris yang mengandung 'TERBAYAR' (paling akurat di struk contohmu)
        - Fallback: baris yang mengandung 'WAKTU'
        - Output distandarkan ke dd/mm/YYYY
        """
        def normalize_dd_mon_yy(match):
            dd = match.group(1).zfill(2)
            mon = match.group(2).upper()
            yy = match.group(3)
            if len(yy) == 2:
                yy = "20" + yy
            mm = MONTH_MAP.get(mon)
            if not mm:
                return None
            return f"{dd}/{mm}/{yy}"

        def extract_from_text(txt: str):
            txt = fix_ocr_digits(_norm(txt))

            # dd/mm/yy or dd-mm-yyyy
            m = re.search(r"(\d{2})[./-](\d{2})[./-](\d{2,4})", txt)
            if m:
                dd, mm, yy = m.group(1), m.group(2), m.group(3)
                if len(yy) == 2:
                    yy = "20" + yy
                return f"{dd}/{mm}/{yy}"

            # dd Mon yy (opsional jam)
            m2 = re.search(r"(\d{1,2})\s+([A-Za-z]{3,})\s+(\d{2,4})", txt)
            if m2:
                return normalize_dd_mon_yy(m2)

            return None

        # 1) PRIORITAS: TERBAYAR
        for ln in lines[:200]:
            up = fix_ocr_digits(_norm(ln)).upper()
            if "TERBAYAR" in up:
                dt = extract_from_text(ln)
                if dt:
                    return dt

        # 2) FALLBACK: WAKTU
        for ln in lines[:200]:
            up = fix_ocr_digits(_norm(ln)).upper()
            if "WAKTU" in up:
                dt = extract_from_text(ln)
                if dt:
                    return dt

        # 3) LAST RESORT: ambil tanggal pertama yang ketemu
        for ln in lines[:200]:
            dt = extract_from_text(ln)
            if dt:
                return dt

        return None

    def _extract_total(self, lines):
        """
        RULE BARU (lebih ketat):
        - Total belanja HARUS diambil dari baris 'Total' / 'Subtotal' (bukan Tunai/Bayar/Kembalian).
        - Jika 'Total' ada, ambil angka di baris setelahnya (atau di baris yang sama).
        - Tidak ada fallback "angka terbesar" supaya tidak ketipu 100,000.
        """
        def last_number_in_line(s: str):
            s2 = fix_ocr_digits(s)
            m = re.search(r"(\d{1,3}(?:[.,]\d{3})+|\d{4,})\s*$", s2)
            return parse_rupiah_number(m.group(1)) if m else None

        # cari indeks baris "Total" yang bukan "Total Bayar"
        for i, ln in enumerate(lines):
            up = fix_ocr_digits(_norm(ln)).upper()

            if "TOTAL" in up and "BAYAR" not in up and "TUNAI" not in up and "KEMBALI" not in up:
                # angka di baris yang sama?
                v = last_number_in_line(ln)
                if v:
                    return v
                # angka biasanya di baris berikutnya
                for j in range(i + 1, min(i + 4, len(lines))):
                    up2 = fix_ocr_digits(_norm(lines[j])).upper()
                    # stop jika masuk payment block
                    if any(p in up2 for p in ["TUNAI", "TOTAL BAYAR", "BAYAR", "KEMBALI", "KEMBALIAN"]):
                        break
                    v2 = last_number_in_line(lines[j])
                    if v2:
                        return v2

        # fallback kedua: "Subtotal" (kadang total tidak muncul)
        for i, ln in enumerate(lines):
            up = fix_ocr_digits(_norm(ln)).upper()
            if "SUBTOTAL" in up:
                v = last_number_in_line(ln)
                if v:
                    return v
                for j in range(i + 1, min(i + 4, len(lines))):
                    up2 = fix_ocr_digits(_norm(lines[j])).upper()
                    if any(p in up2 for p in ["TUNAI", "TOTAL BAYAR", "BAYAR", "KEMBALI", "KEMBALIAN"]):
                        break
                    v2 = last_number_in_line(lines[j])
                    if v2:
                        return v2

        return 0

    def _extract_items(self, lines):
        """
        FIX:
        - Qty selalu terisi (default 1).
        - Support pola: nama -> "1x 016,000" -> (angka-only) 16,000
        - Support pola: nama -> (angka-only) 19,000 (kalau qty line kepisah/hilang)
        """

        items = []

        def is_meta_or_footer(up: str) -> bool:
            if any(re.search(p, up) for p in BLACKLIST_META):
                return True
            if any(k in up for k in ["SUBTOTAL", "TOTAL", "TOTAL BAYAR", "TUNAI", "BAYAR", "KEMBALI", "KEMBALIAN", "PPN", "DPP", "PAJAK"]):
                return True
            return False

        def looks_like_name(s: str) -> bool:
            s = _norm(s)
            if not s or is_noise_line(s):
                return False
            up = fix_ocr_digits(s).upper()
            if is_meta_or_footer(up):
                return False
            if not re.search(r"[A-Z]", up):
                return False
            if re.fullmatch(r"[\d\sXx@.,\-]+", s):
                return False
            return len(s) >= 4

        def clean_name(s: str) -> str:
            s = _norm(s)
            s = re.sub(r"^\d{4,}\s+", "", s)
            return s

        # "1x 016,000" atau "1x @16,000"
        qty_line_pat = re.compile(r"^\s*(\d+)\s*[xX]\s*@?\s*(\d[\d.,]*)\s*$")
        number_only_pat = re.compile(r"^\s*(\d{1,3}(?:[.,]\d{3})+|\d{4,})\s*$")

        pending_name = None
        pending_queue = []  # list of {"name","qty","total_price"}

        for i, ln in enumerate(lines):
            line = _norm(ln)
            if not line:
                continue

            up = fix_ocr_digits(line).upper()

            # stop area footer/meta
            if is_meta_or_footer(up):
                continue

            # angka-only: isi total_price untuk pending item tertua
            if number_only_pat.match(fix_ocr_digits(line)):
                price = parse_rupiah_number(line)
                if price and pending_queue:
                    pending_queue[0]["total_price"] = price
                    items.append(pending_queue.pop(0))
                continue

            # qty line
            mqty = qty_line_pat.match(fix_ocr_digits(line))
            if mqty:
                qty = int(mqty.group(1))
                # unit price tidak kita pakai untuk total, total diisi dari angka-only setelahnya
                # tapi kalau nanti angka-only tidak muncul, kita bisa fallback ke unit price
                unit_price = parse_rupiah_number(mqty.group(2)) or 0

                name = pending_name
                if not name:
                    for k in (i - 1, i - 2):
                        if k >= 0 and looks_like_name(lines[k]):
                            name = lines[k]
                            break

                if name:
                    pending_queue.append({
                        "name": clean_name(name),
                        "qty": qty if qty > 0 else 1,
                        "total_price": 0,
                        "_unit_price": unit_price,
                    })
                pending_name = None
                continue

            # nama item
            if looks_like_name(line):
                pending_name = line
                continue

            # fallback: satu baris ada harga di ujung
            m1 = re.search(r"^(?P<name>.+?)\s+(?P<price>\d[\d.,]{2,})\s*$", fix_ocr_digits(line))
            if m1:
                nm = clean_name(m1.group("name"))
                pr = parse_rupiah_number(m1.group("price"))
                if pr and looks_like_name(nm):
                    items.append({"name": nm, "qty": 1, "total_price": pr})
                    pending_name = None

        # Finalize pending: kalau masih ada pending tapi total_price kosong,
        # pakai unit price sebagai total_price (lebih baik daripada hilang)
        for it in pending_queue:
            if it.get("total_price", 0) <= 0 and it.get("_unit_price", 0) > 0:
                it["total_price"] = it["_unit_price"]
            it.pop("_unit_price", None)
            if it.get("total_price", 0) > 0:
                if not it.get("qty"):
                    it["qty"] = 1
                items.append(it)

        # Dedup
        dedup, seen = [], set()
        for it in items:
            it["qty"] = int(it.get("qty") or 1)
            it["total_price"] = int(it.get("total_price") or 0)

            key = (it["name"].upper(), it["qty"], it["total_price"])
            if key not in seen:
                seen.add(key)
                dedup.append(it)

        return dedup

    # -------------------- MAIN --------------------
    def process_image(self, image_bytes: bytes):
        img = self._decode_image(image_bytes)
        if img is None:
            return None

        enhanced = self._enhance(img)

        candidates = [
            ("original", img),
            ("enhanced", enhanced),
        ]

        best = {"name": None, "raw_texts": [], "lines": []}

        for name, im in candidates:
            result = self._run_ocr_raw(im)
            raw_texts = self._recursive_find_text(result, [])
            raw_texts = [_norm(t) for t in raw_texts if _norm(t)]
            raw_texts = [t for t in raw_texts if len(t) >= 2 and not re.fullmatch(r"[\W_]+", t)]

            tokens = self._parse_tokens(result)
            lines = self._group_tokens_to_lines(tokens)

            score = max(len(lines), len(raw_texts))
            logger.info(f"OCR candidate={name} raw_texts={len(raw_texts)} lines={len(lines)}")

            if score > max(len(best["lines"]), len(best["raw_texts"])):
                best = {"name": name, "raw_texts": raw_texts, "lines": lines}

        debug_lines = best["lines"] if best["lines"] else best["raw_texts"]
        if not debug_lines:
            return {
                "merchant": "Gagal Baca",
                "date": None,
                "total": 0,
                "items": [],
                "raw_json": "",
                "debug_lines": [],
                "debug_best_candidate": best["name"],
            }

        logger.info(f"===== OCR LINES best={best['name']} =====")
        for idx, ln in enumerate(debug_lines[:160]):
            logger.info(f"[{idx:02d}] {ln}")

        merchant = self._extract_merchant(debug_lines)
        date_str = self._extract_date(debug_lines)
        total = self._extract_total(debug_lines)
        items = self._extract_items(debug_lines)

        # fallback total dari items kalau total belum kebaca
        if (not total or total == 0) and items:
            total = sum(int(it["total_price"]) for it in items if it.get("total_price"))

        raw_json = " | ".join(best["raw_texts"][:400])[:2000]

        return {
            "merchant": merchant,
            "date": date_str,              # format dd/mm/YYYY
            "total": int(total or 0),
            "items": items,
            "raw_json": raw_json,
            "debug_lines": debug_lines[:150],
            "debug_best_candidate": best["name"],
        }

ocr_service = OCRService()