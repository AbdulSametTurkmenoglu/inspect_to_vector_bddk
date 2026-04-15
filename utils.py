"""
BDDK Scraper - Utility Modülü

Logger, slugify, JSON helpers ve progress tracking fonksiyonları.
"""
import logging
import sys
import re
import time
import json
import asyncio
from collections import deque


# =============================================================================
# JSON İŞLEMLERİ
# =============================================================================


def json_dumps(obj):
    """JSON serialize."""
    if obj is None:
        return None
    try:
        return json.dumps(obj, ensure_ascii=False, indent=2)
    except (TypeError, ValueError) as e:
        logging.warning(f"JSON serialize hatasi: {e}")
        return None


def json_loads(data):
    """JSON parse."""
    if data is None:
        return None
    try:
        return json.loads(data)
    except json.JSONDecodeError as e:
        logging.warning(f"JSON parse hatasi: {e}")
        return None
    except (TypeError, ValueError) as e:
        logging.warning(f"JSON veri tipi hatasi: {e}")
        return None


# =============================================================================
# LOGGING
# =============================================================================

_loggers = {}


def get_logger(name):
    """Logger instance oluşturur veya cache'ten döndürür."""
    if name in _loggers:
        return _loggers[name]

    if not name:
        name = "unnamed"

    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        handler = logging.StreamHandler(sys.stdout)
        handler.setLevel(logging.INFO)
        try:
            import io
            handler.stream = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        except Exception:
            pass
        formatter = logging.Formatter(
            '%(asctime)s | %(levelname)-8s | %(message)s',
            datefmt='%H:%M:%S'
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.propagate = False

    _loggers[name] = logger
    return logger


# =============================================================================
# TEXT UTILITIES
# =============================================================================

# Pre-compiled regex for slugify
_SLUG_REPLACE = re.compile(r'[^\w\-]')
_SLUG_MULTI_UNDERSCORE = re.compile(r'_+')

# Character replacement map (Turkish + special chars)
_SLUG_CHARS = str.maketrans({
    ' ': '_', 'ı': 'i', 'ğ': 'g', 'ü': 'u', 'ş': 's', 'ö': 'o', 'ç': 'c',
    'İ': 'i', 'Ğ': 'g', 'Ü': 'u', 'Ş': 's', 'Ö': 'o', 'Ç': 'c',
    '.': '', ',': '', '(': '', ')': '', '/': '_', '\\': '_', ':': '',
    '"': '', "'": '', '<': '', '>': '', '|': '', '?': '', '*': ''
})


def slugify(text):
    """Metni dosya adı için uygun formata çevirir."""
    if not text:
        return "unknown"

    if not isinstance(text, str):
        try:
            text = str(text)
        except Exception:
            return "unknown"

    try:
        text = text.lower().translate(_SLUG_CHARS)
        text = _SLUG_REPLACE.sub('', text)
        text = _SLUG_MULTI_UNDERSCORE.sub('_', text)
        text = text.strip('_')
        return text if text else "unknown"
    except Exception:
        return "unknown"


# =============================================================================
# PROGRESS TRACKING
# =============================================================================


class ConcurrentIstatistik:
    """Concurrent request yapısı için istatistik sınıfı."""

    def __init__(self, max_workers, toplam_is, logger=None):
        self.logger = logger
        self.max_workers = max_workers
        self.toplam_is = toplam_is

        self._lock = asyncio.Lock()
        self._start_time = time.time()
        self._last_log_time = 0

        # Sayaçlar
        self.aktif_thread = 0
        self.bekleyen = toplam_is
        self.tamamlanan = 0
        self.basarili = 0
        self.hatali = 0

        # Throughput hesabı için
        self._son_tamamlanma_zamanlari = deque(maxlen=100)
        self._request_sureleri = deque(maxlen=1000)

        self._baslik_yazdir()

    def _baslik_yazdir(self):
        """Başlangıç bilgilerini yazdırır."""
        self.logger.info("")
        self.logger.info("=" * 70)
        self.logger.info("              BDDK SCRAPER - CONCURRENT MONITOR")
        self.logger.info("=" * 70)
        self.logger.info(f"  Max Workers        : {self.max_workers}")
        self.logger.info(f"  Toplam Is          : {self.toplam_is:,}")
        self.logger.info(f"  Baslangic          : {time.strftime('%H:%M:%S')}")
        self.logger.info("=" * 70)
        self.logger.info("")

    async def thread_basladi(self, thread_id=None):
        """Bir task iş almaya başladığında."""
        async with self._lock:
            self.aktif_thread += 1
            self.bekleyen = max(0, self.bekleyen - 1)

    async def thread_bitti(self, thread_id=None, basarili=True, sure=0):
        """Bir task işini bitirdiğinde."""
        async with self._lock:
            self.aktif_thread = max(0, self.aktif_thread - 1)
            self.tamamlanan += 1

            if basarili:
                self.basarili += 1
            else:
                self.hatali += 1

            if sure > 0:
                self._request_sureleri.append(sure)

            self._son_tamamlanma_zamanlari.append(time.time())

        self._ilerleme_yazdir()

    def _hesapla_throughput(self):
        """Son 100 request'e göre anlık throughput hesaplar."""
        if len(self._son_tamamlanma_zamanlari) < 2:
            return 0

        zamanlar = list(self._son_tamamlanma_zamanlari)
        sure = zamanlar[-1] - zamanlar[0]
        if sure > 0:
            return (len(zamanlar) - 1) / sure
        return 0

    def _ilerleme_yazdir(self):
        """İlerleme durumunu yazdırır."""
        now = time.time()

        if now - self._last_log_time < 1.0:
            return

        self._last_log_time = now

        elapsed = now - self._start_time
        yuzde = (self.tamamlanan / self.toplam_is * 100) if self.toplam_is > 0 else 0
        throughput = self._hesapla_throughput()

        kalan = self.toplam_is - self.tamamlanan
        eta = kalan / throughput if throughput > 0 else 0

        bar_len = 40
        filled = int(bar_len * yuzde / 100)
        bar = "#" * filled + "-" * (bar_len - filled)

        self.logger.info(
            f"[{bar}] {yuzde:5.1f}% | "
            f"Done: {self.tamamlanan:,}/{self.toplam_is:,} | "
            f"Active: {self.aktif_thread}/{self.max_workers} | "
            f"Speed: {throughput:.1f} req/s | "
            f"ETA: {self._sure_formatla(eta)}"
        )

    def _sure_formatla(self, saniye):
        """Süreyi formatlar."""
        if saniye < 60:
            return f"{saniye:.0f}s"
        elif saniye < 3600:
            return f"{int(saniye // 60)}m {int(saniye % 60)}s"
        else:
            return f"{int(saniye // 3600)}h {int((saniye % 3600) // 60)}m"

    async def ozet(self):
        """Final özet raporu."""
        elapsed = time.time() - self._start_time
        avg_throughput = self.tamamlanan / elapsed if elapsed > 0 else 0

        if self._request_sureleri:
            sureler = list(self._request_sureleri)
            avg_sure = sum(sureler) / len(sureler)
        else:
            avg_sure = 0

        self.logger.info("")
        self.logger.info("=" * 70)
        self.logger.info("              BDDK SCRAPER - ÖZET RAPORU")
        self.logger.info("=" * 70)
        self.logger.info(f"  Toplam Süre        : {self._sure_formatla(elapsed)}")
        self.logger.info(f"  Tamamlanan         : {self.tamamlanan:,}")
        self.logger.info(f"  Başarılı           : {self.basarili:,}")
        self.logger.info(f"  Hatalı             : {self.hatali:,}")
        self.logger.info(f"  Ort. Throughput    : {avg_throughput:.1f} request/saniye")
        self.logger.info(f"  Ort. Request Süresi: {avg_sure * 1000:.0f} ms")
        self.logger.info("=" * 70)
