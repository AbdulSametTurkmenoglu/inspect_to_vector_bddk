"""
BDDK Duyuru Ek Dosya İndirici

Duyuru eklerini (PDF, DOC vb.) indirir ve kategoriye göre organize eder.
"""
import os
import asyncio
import re
from config import (
    CONTENT_DIR, OUTPUT_DIR, DOWNLOADER_CONCURRENCY, BEKLEME_SURESI
)
from utils import get_logger, json_loads, slugify, ConcurrentIstatistik
from client import AsyncApiClient

logger = get_logger("bddk_downloader")


class BddkDownloader:
    """
    Duyuru eklerini indiren sınıf.

    JSON dosyalarından ek linklerini okur ve dosyaları indirir.
    """

    def __init__(self):
        self.client = None
        self._ensure_content_dir()

    def _ensure_content_dir(self):
        """İçerik klasörünü oluşturur."""
        try:
            os.makedirs(CONTENT_DIR, exist_ok=True)
        except (PermissionError, OSError) as e:
            logger.error(f"İçerik klasörü oluşturulamadı: {e}")

    async def __aenter__(self):
        self.client = AsyncApiClient(max_concurrent=DOWNLOADER_CONCURRENCY)
        await self.client.create_session()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.client:
            await self.client.close()
        return False

    def _get_extension(self, content_type, filename=None):
        """Content-Type veya dosya adından uzantı belirler."""
        if filename:
            _, ext = os.path.splitext(filename)
            if ext:
                return ext

        content_type_map = {
            'application/pdf': '.pdf',
            'application/msword': '.doc',
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
            'application/vnd.ms-excel': '.xls',
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
            'application/zip': '.zip',
            'image/jpeg': '.jpg',
            'image/png': '.png',
            'text/html': '.html',
        }

        for ct, ext in content_type_map.items():
            if ct in (content_type or ''):
                return ext

        return '.bin'

    async def _download_ek(self, duyuru_id, ek, kategori_klasor, concurrent_ist):
        """Tek bir eki indirir."""
        import time
        baslangic = time.time()
        await concurrent_ist.thread_basladi(f"ek-{duyuru_id}")

        url = ek.get('url', '')
        ad = ek.get('ad', f'ek_{duyuru_id}')

        if not url:
            await concurrent_ist.thread_bitti(f"ek-{duyuru_id}", basarili=False, sure=0)
            return False

        try:
            content, content_type, filename = await self.client.download(url)

            if content:
                ext = self._get_extension(content_type, filename)
                safe_name = slugify(ad)[:80]
                dosya_adi = f"{duyuru_id}_{safe_name}{ext}"
                dosya_yolu = os.path.join(kategori_klasor, dosya_adi)

                # Zaten var mı kontrol
                if os.path.exists(dosya_yolu):
                    sure = time.time() - baslangic
                    await concurrent_ist.thread_bitti(f"ek-{duyuru_id}", basarili=True, sure=sure)
                    return True

                with open(dosya_yolu, 'wb') as f:
                    f.write(content)

                sure = time.time() - baslangic
                await concurrent_ist.thread_bitti(f"ek-{duyuru_id}", basarili=True, sure=sure)
                return True
            else:
                sure = time.time() - baslangic
                await concurrent_ist.thread_bitti(f"ek-{duyuru_id}", basarili=False, sure=sure)
                return False

        except Exception as e:
            sure = time.time() - baslangic
            await concurrent_ist.thread_bitti(f"ek-{duyuru_id}", basarili=False, sure=sure)
            logger.error(f"Ek indirme hatası (ID: {duyuru_id}): {e}")
            return False

    async def run(self):
        """Tüm JSON dosyalarından ekleri indirir."""
        logger.info("=" * 70)
        logger.info("BDDK EK DOSYA İNDİRİCİ")
        logger.info("=" * 70)

        if not os.path.exists(OUTPUT_DIR):
            logger.error(f"Duyuru klasörü bulunamadı: {OUTPUT_DIR}")
            logger.error("Önce scraper'ı çalıştırın: python main.py")
            return 0

        # JSON dosyalarını bul
        json_dosyalar = [f for f in os.listdir(OUTPUT_DIR) if f.endswith('.json')]

        if not json_dosyalar:
            logger.warning("İndirilecek duyuru dosyası bulunamadı.")
            return 0

        toplam_indirilen = 0

        for json_dosya in json_dosyalar:
            dosya_yolu = os.path.join(OUTPUT_DIR, json_dosya)
            logger.info(f"\n--- {json_dosya} inceleniyor ---")

            try:
                with open(dosya_yolu, 'r', encoding='utf-8') as f:
                    kayitlar = json_loads(f.read())

                if not kayitlar or not isinstance(kayitlar, list):
                    continue

                # Eki olan duyuruları filtrele
                ekli_kayitlar = [k for k in kayitlar if k.get('ekler')]

                if not ekli_kayitlar:
                    logger.info(f"  Ek bulunamadı, atlanıyor.")
                    continue

                # Toplam ek sayısı
                toplam_ek = sum(len(k['ekler']) for k in ekli_kayitlar)
                logger.info(f"  {len(ekli_kayitlar)} duyuruda {toplam_ek} ek bulundu.")

                # Kategori klasörü oluştur
                kategori_slug = json_dosya.replace('.json', '')
                kategori_klasor = os.path.join(CONTENT_DIR, kategori_slug)
                os.makedirs(kategori_klasor, exist_ok=True)

                # Progress tracking
                concurrent_ist = ConcurrentIstatistik(
                    max_workers=DOWNLOADER_CONCURRENCY,
                    toplam_is=toplam_ek,
                    logger=logger
                )

                # Tüm ekleri async indir
                tasks = []
                for kayit in ekli_kayitlar:
                    duyuru_id = kayit.get('duyuru_id', 0)
                    for ek in kayit.get('ekler', []):
                        tasks.append(
                            self._download_ek(duyuru_id, ek, kategori_klasor, concurrent_ist)
                        )

                results = await asyncio.gather(*tasks, return_exceptions=True)
                basarili = sum(1 for r in results if r is True)
                toplam_indirilen += basarili

                await concurrent_ist.ozet()
                logger.info(f"  İndirilen: {basarili}/{toplam_ek}")

                # Kategoriler arası bekleme
                await asyncio.sleep(BEKLEME_SURESI)

            except Exception as e:
                logger.error(f"Dosya işleme hatası ({json_dosya}): {e}")

        logger.info("\n" + "=" * 70)
        logger.info(f"TOPLAM İNDİRİLEN EK: {toplam_indirilen}")
        logger.info("=" * 70)

        return toplam_indirilen


async def async_run_downloader():
    """Async entry point."""
    async with BddkDownloader() as downloader:
        return await downloader.run()


def run_downloader():
    """Sync entry point."""
    return asyncio.run(async_run_downloader())
