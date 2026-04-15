"""
BDDK Duyuru Scraper Modülü

BDDK web sitesinden duyuruları asenkron olarak çeker ve JSON dosyalarına kaydeder.

VERİ AKIŞI:
===========
1. Her kategori için liste sayfası çek (/Duyuru/Liste/{id})
2. HTML'den duyuru linklerini parse et (BeautifulSoup)
3. Her duyuru detay sayfasını çek (/Duyuru/Detay/{id})
4. İçerik + ek dosya linklerini parse et
5. Kategori bazında JSON dosyalarına kaydet

ÇIKTI FORMAT:
=============
Her duyuru için:
{
    "duyuru_id": 2152,
    "baslik": "Dolandırıcılık Hakkında Basın Duyurusu",
    "tarih": "13.02.2026",
    "kategori": "Basın Duyuruları",
    "kategori_id": 39,
    "url": "https://www.bddk.org.tr/Duyuru/Detay/2152",
    "icerik_html": "<div>...</div>",
    "icerik_text": "...",
    "ekler": [
        {
            "ad": "Basın Duyurusu",
            "url": "https://www.bddk.org.tr/Duyuru/EkGetir/2152?ekId=888"
        }
    ]
}
"""
import os
import asyncio
import datetime
import time
import re
from bs4 import BeautifulSoup

from config import (
    BASE_URL, LISTE_URL, DETAY_URL,
    KATEGORILER, OUTPUT_DIR, SCRAPER_CONCURRENCY, BEKLEME_SURESI
)
from utils import get_logger, slugify, json_dumps, json_loads, ConcurrentIstatistik
from client import AsyncApiClient

logger = get_logger("bddk_scraper")

# Checkpoint klasörü
CHECKPOINT_DIR = os.path.join(OUTPUT_DIR, ".checkpoints")


class ScraperError(Exception):
    """Scraper için özel hata sınıfı."""
    pass


class BddkScraper:
    """
    Asenkron BDDK Duyuru Scraper.

    BDDK web sitesinden (www.bddk.org.tr) tüm duyuru kategorilerindeki
    duyuruları asenkron olarak çeker.
    """

    def __init__(self):
        self.client = None
        self._ensure_output_dir()
        self._ensure_checkpoint_dir()

    def _ensure_output_dir(self):
        """Output klasörünü oluşturur."""
        try:
            os.makedirs(OUTPUT_DIR, exist_ok=True)
        except (PermissionError, OSError) as e:
            raise ScraperError(f"Klasör oluşturulamadı: {e}")

    def _ensure_checkpoint_dir(self):
        """Checkpoint klasörünü oluşturur."""
        try:
            os.makedirs(CHECKPOINT_DIR, exist_ok=True)
        except Exception as e:
            logger.warning(f"Checkpoint klasörü oluşturulamadı: {e}")

    async def __aenter__(self):
        self.client = AsyncApiClient(max_concurrent=SCRAPER_CONCURRENCY)
        await self.client.create_session()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.client:
            await self.client.close()
        return False

    # =========================================================================
    # CHECKPOINT İŞLEMLERİ
    # =========================================================================

    def _get_checkpoint_path(self, dosya_adi):
        """Checkpoint dosya yolunu döndürür."""
        checkpoint_name = dosya_adi.replace(".json", ".checkpoint")
        return os.path.join(CHECKPOINT_DIR, checkpoint_name)

    def _load_checkpoint(self, dosya_adi):
        """Checkpoint yükler."""
        checkpoint_path = self._get_checkpoint_path(dosya_adi)
        if not os.path.exists(checkpoint_path):
            return None
        try:
            with open(checkpoint_path, 'r', encoding='utf-8') as f:
                checkpoint = json_loads(f.read())
                if checkpoint:
                    logger.info(f"  CHECKPOINT BULUNDU! Çekilen: {len(checkpoint.get('cekilen_ids', []))} duyuru")
                return checkpoint
        except Exception as e:
            logger.warning(f"Checkpoint yüklenemedi: {e}")
            return None

    def _save_checkpoint(self, dosya_adi, cekilen_ids, kayitlar):
        """Checkpoint kaydeder."""
        checkpoint_path = self._get_checkpoint_path(dosya_adi)
        checkpoint = {
            'cekilen_ids': list(cekilen_ids),
            'kayit_sayisi': len(kayitlar),
            'timestamp': datetime.datetime.now().isoformat()
        }
        try:
            with open(checkpoint_path, 'w', encoding='utf-8') as f:
                f.write(json_dumps(checkpoint))
        except Exception as e:
            logger.warning(f"Checkpoint kaydedilemedi: {e}")

    def _delete_checkpoint(self, dosya_adi):
        """Checkpoint dosyasını siler."""
        checkpoint_path = self._get_checkpoint_path(dosya_adi)
        try:
            if os.path.exists(checkpoint_path):
                os.remove(checkpoint_path)
        except Exception as e:
            logger.warning(f"Checkpoint silinemedi: {e}")

    # =========================================================================
    # JSON İŞLEMLERİ
    # =========================================================================

    def _write_json(self, dosya_yolu, kayitlar):
        """JSON dosyasına yazar."""
        if not dosya_yolu or not kayitlar:
            return False
        try:
            with open(dosya_yolu, "w", encoding="utf-8") as f:
                json_str = json_dumps(kayitlar)
                f.write(json_str if json_str else "[]")
            return True
        except Exception as e:
            logger.error(f"Dosya yazma hatası: {e}")
            return False

    def _load_existing_data(self, dosya_yolu):
        """Mevcut JSON dosyasını yükler."""
        if not os.path.exists(dosya_yolu):
            return []
        try:
            with open(dosya_yolu, 'r', encoding='utf-8') as f:
                data = json_loads(f.read())
                if isinstance(data, list):
                    return data
        except Exception as e:
            logger.warning(f"Mevcut veri yüklenemedi: {e}")
        return []

    # =========================================================================
    # HTML PARSE İŞLEMLERİ
    # =========================================================================

    def _parse_liste_sayfasi(self, html, kategori_id):
        """
        Liste sayfasından duyuru linklerini parse eder.

        Args:
            html: Sayfa HTML içeriği
            kategori_id: Kategori ID'si

        Returns:
            list: [{"duyuru_id": int, "baslik": str, "tarih": str, "url": str}, ...]
        """
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        duyurular = []

        # .kategoriList ul li a[href*="/Duyuru/Detay/"]
        liste_container = soup.find('div', class_='kategoriList')
        if not liste_container:
            # Fallback: tüm sayfada ara
            liste_container = soup

        links = liste_container.find_all('a', href=re.compile(r'/Duyuru/Detay/\d+'))

        for link in links:
            href = link.get('href', '')
            # URL'den duyuru ID'sini çıkar
            match = re.search(r'/Duyuru/Detay/(\d+)', href)
            if not match:
                continue

            duyuru_id = int(match.group(1))

            # Başlık
            text_span = link.find('span', class_='text')
            if text_span:
                # Tarih span'ını bul
                tarih_span = text_span.find('span', class_='gorunenTarih')
                tarih = tarih_span.get_text(strip=True) if tarih_span else ""

                # Başlığı al (tarih hariç)
                baslik_text = text_span.get_text(strip=True)
                if tarih and baslik_text.startswith(tarih):
                    baslik = baslik_text[len(tarih):].strip()
                else:
                    baslik = baslik_text
            else:
                baslik = link.get_text(strip=True)
                tarih = ""

            full_url = BASE_URL + href if href.startswith('/') else href

            duyurular.append({
                "duyuru_id": duyuru_id,
                "baslik": baslik,
                "tarih": tarih,
                "url": full_url
            })

        return duyurular

    def _parse_detay_sayfasi(self, html, duyuru_id):
        """
        Detay sayfasından içerik ve ekleri parse eder.

        Returns:
            dict: {"icerik_html": str, "icerik_text": str, "ekler": list}
        """
        if not html:
            return {"icerik_html": "", "icerik_text": "", "ekler": []}

        soup = BeautifulSoup(html, 'html.parser')

        # İçerik alanı - #content-container veya .detayContainer
        content_div = soup.find('div', id='content-container')
        if not content_div:
            content_div = soup.find('div', class_='detayContainer')
        if not content_div:
            content_div = soup.find('div', id='inner-container')

        icerik_html = ""
        icerik_text = ""

        if content_div:
            # Menü ve navigasyon elemanlarini kaldır
            for nav in content_div.find_all(['nav', 'header', 'footer']):
                nav.decompose()

            icerik_html = str(content_div)
            icerik_text = content_div.get_text(separator='\n', strip=True)

        # Ek dosya linklerini bul
        ekler = []
        ek_links = soup.find_all('a', href=re.compile(r'/Duyuru/EkGetir/'))
        for ek_link in ek_links:
            ek_href = ek_link.get('href', '')
            ek_ad = ek_link.get_text(strip=True)
            ek_url = BASE_URL + ek_href if ek_href.startswith('/') else ek_href

            # Tekrar eden linkleri filtrele
            if not any(e['url'] == ek_url for e in ekler):
                ekler.append({
                    "ad": ek_ad if ek_ad else f"Ek_{duyuru_id}",
                    "url": ek_url
                })

        return {
            "icerik_html": icerik_html,
            "icerik_text": icerik_text,
            "ekler": ekler
        }

    # =========================================================================
    # DETAY ÇEKME
    # =========================================================================

    async def _fetch_detay(self, duyuru, concurrent_ist):
        """Tek bir duyurunun detay sayfasını çeker."""
        duyuru_id = duyuru["duyuru_id"]
        url = duyuru["url"]

        baslangic = time.time()
        await concurrent_ist.thread_basladi(f"detay-{duyuru_id}")

        try:
            html = await self.client.get(url)
            if html:
                detay = self._parse_detay_sayfasi(html, duyuru_id)
                sure = time.time() - baslangic
                await concurrent_ist.thread_bitti(f"detay-{duyuru_id}", basarili=True, sure=sure)

                # Duyuru bilgilerini birleştir
                return {
                    **duyuru,
                    "icerik_html": detay["icerik_html"],
                    "icerik_text": detay["icerik_text"],
                    "ekler": detay["ekler"]
                }
            else:
                sure = time.time() - baslangic
                await concurrent_ist.thread_bitti(f"detay-{duyuru_id}", basarili=False, sure=sure)
                return {**duyuru, "icerik_html": "", "icerik_text": "", "ekler": []}

        except Exception as e:
            sure = time.time() - baslangic
            await concurrent_ist.thread_bitti(f"detay-{duyuru_id}", basarili=False, sure=sure)
            logger.error(f"Detay çekme hatası (ID: {duyuru_id}): {e}")
            return {**duyuru, "icerik_html": "", "icerik_text": "", "ekler": []}

    # =========================================================================
    # KATEGORİ BAZLI VERİ ÇEKME
    # =========================================================================

    async def kategori_cek(self, kategori_id, kategori_adi):
        """
        Bir kategori için tüm duyuruları çeker.

        Args:
            kategori_id: Kategori numarası
            kategori_adi: Kategori adı

        Returns:
            int: Çekilen toplam duyuru sayısı
        """
        dosya_adi = f"bddk_{slugify(kategori_adi)}.json"
        tam_dosya_yolu = os.path.join(OUTPUT_DIR, dosya_adi)

        logger.info(f"\n--- '{kategori_adi}' (ID: {kategori_id}) için veri çekme başlatılıyor ---")

        # 1. Liste sayfasını çek
        liste_url = LISTE_URL.format(kategori_id=kategori_id)
        logger.info(f"Liste sayfası çekiliyor: {liste_url}")

        html = await self.client.get(liste_url)
        if not html:
            logger.warning(f"'{kategori_adi}' için liste sayfası çekilemedi.")
            return 0

        # 2. Duyuru linklerini parse et
        duyurular = self._parse_liste_sayfasi(html, kategori_id)
        if not duyurular:
            logger.warning(f"'{kategori_adi}' için duyuru bulunamadı.")
            return 0

        logger.info(f"[OK] {len(duyurular)} duyuru bulundu.")

        # 3. Mevcut veriler & checkpoint kontrolü
        mevcut_kayitlar = self._load_existing_data(tam_dosya_yolu)
        mevcut_ids = set(k.get('duyuru_id') for k in mevcut_kayitlar if k.get('duyuru_id'))

        checkpoint = self._load_checkpoint(dosya_adi)
        checkpoint_ids = set()
        if checkpoint:
            checkpoint_ids = set(checkpoint.get('cekilen_ids', []))
            mevcut_ids.update(checkpoint_ids)

        # Eksik duyuruları bul
        eksik_duyurular = [d for d in duyurular if d['duyuru_id'] not in mevcut_ids]

        if not eksik_duyurular:
            logger.info(f"  [ATLANIYOR] Tüm duyurular zaten mevcut! ({len(mevcut_kayitlar)} kayıt)")
            return len(mevcut_kayitlar)

        logger.info(f"  Mevcut: {len(mevcut_ids)} | Eksik: {len(eksik_duyurular)} | Toplam: {len(duyurular)}")

        # 4. Detay sayfalarını çek (async concurrent)
        concurrent_ist = ConcurrentIstatistik(
            max_workers=SCRAPER_CONCURRENCY,
            toplam_is=len(eksik_duyurular),
            logger=logger
        )

        # Tüm detay sayfalarını async task olarak oluştur
        tasks = [
            self._fetch_detay(duyuru, concurrent_ist)
            for duyuru in eksik_duyurular
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # 5. Sonuçları işle
        yeni_kayitlar = []
        for result in results:
            if isinstance(result, Exception):
                logger.error(f"Task hatası: {result}")
                continue

            if result and result.get('duyuru_id'):
                # Kategori bilgisi ekle
                result['kategori'] = kategori_adi
                result['kategori_id'] = kategori_id
                yeni_kayitlar.append(result)

        # Concurrent özet
        await concurrent_ist.ozet()

        # 6. Kaydet (mevcut + yeni)
        tum_kayitlar = mevcut_kayitlar + yeni_kayitlar

        if tum_kayitlar:
            logger.info(f"\nDosyaya yazılıyor: {len(tum_kayitlar):,} kayıt...")
            self._write_json(tam_dosya_yolu, tum_kayitlar)
            self._delete_checkpoint(dosya_adi)

        logger.info(f"  Yeni çekilen: {len(yeni_kayitlar):,}")
        logger.info(f"  Toplam kayıt: {len(tum_kayitlar):,}")

        return len(tum_kayitlar)

    # =========================================================================
    # ANA ÇALIŞTIRMA
    # =========================================================================

    async def run(self):
        """Ana çalıştırma metodu - tüm kategorileri çeker."""
        logger.info("=" * 70)
        logger.info("BDDK DUYURU SCRAPER (ASYNC)")
        logger.info(f"Kategori Sayısı: {len(KATEGORILER)} | Concurrency: {SCRAPER_CONCURRENCY}")
        logger.info(f"Bekleme Süresi: {BEKLEME_SURESI}s")
        logger.info("=" * 70)

        toplam_genel = 0
        basarili_kategoriler = 0
        hatali_kategoriler = 0

        for kategori_id, kategori_adi in KATEGORILER.items():
            try:
                logger.info(f"\n{'=' * 50}")
                logger.info(f">>> Kategori: {kategori_adi} (ID: {kategori_id}) <<<")
                logger.info(f"{'=' * 50}")

                toplam = await self.kategori_cek(kategori_id, kategori_adi)
                toplam_genel += toplam
                basarili_kategoriler += 1

                # Kategoriler arası bekleme (rate limiting)
                logger.debug(f"Kategori arası bekleme ({BEKLEME_SURESI}s)...")
                await asyncio.sleep(BEKLEME_SURESI)

            except Exception as e:
                logger.error(f"Kategori hatası ({kategori_adi}): {e}")
                hatali_kategoriler += 1

        # Özet
        logger.info("\n" + "=" * 70)
        logger.info("İŞLEM TAMAMLANDI")
        logger.info(f"Toplam Duyuru: {toplam_genel:,}")
        logger.info(f"Başarılı Kategoriler: {basarili_kategoriler} | Hatalı: {hatali_kategoriler}")
        logger.info("=" * 70)

        return toplam_genel


# =============================================================================
# ENTRY POINTS
# =============================================================================

async def async_run_scraper():
    """Async entry point."""
    async with BddkScraper() as scraper:
        return await scraper.run()


def run_scraper():
    """Sync entry point - asyncio.run ile çalıştırır."""
    return asyncio.run(async_run_scraper())
