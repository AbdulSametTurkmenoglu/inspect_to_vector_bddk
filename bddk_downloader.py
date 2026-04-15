"""
BDDK Icerik Indirme ve Format Donusturme Modulu

TASARIM:
========
ornek2/downloader.py pattern'ini takip eder:
1. Metadata JSON'lardaki kayitlari okur
2. Icerik indirir (duyuru HTML, mevzuat PDF)
3. Base64'e cevirir
4. tr_content (temizlenmis Turkce metin) olusturur
5. Her kaydi ayri UUID.json dosyasina kaydeder

VERI FORMATI:
=============
{
  "documentId": "2152",
  "itemType": {"name": "BDDKDUYURU", "description": "BDDK Duyurusu"},
  "birimId": 39,
  "birimAdi": "Basin Duyurulari",
  "baslik": "...",
  "tarih": "2026-02-13T00:00:00.000+00:00",
  "tarihStr": "13.02.2026",
  "url": "...",
  "base64_content": "...",
  "tr_content": "temizlenmis duz metin..."
}

KULLANIM:
=========
>>> python bddk_download_main.py             # Tum duyurular + mevzuatlar
>>> python bddk_download_main.py --duyuru    # Sadece duyurular
>>> python bddk_download_main.py --mevzuat   # Sadece mevzuatlar
"""
import os
import json
import base64
import uuid
import re
import asyncio
import hashlib
import time
import aiohttp
from datetime import datetime

from utils import get_logger, ConcurrentIstatistik

logger = get_logger("bddk_downloader")

# =============================================================================
# YAPILANDIRMA
# =============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Girdi klasorleri (scraper ciktilari)
DUYURU_METADATA_DIR = os.path.join(BASE_DIR, "bddk_duyurular")
MEVZUAT_METADATA_DIR = os.path.join(BASE_DIR, "bddk_mevzuat")

# Cikti klasorleri (donusturulmus veriler)
DUYURU_CONTENT_DIR = os.path.join(BASE_DIR, "bddk_duyurular_icerik")
MEVZUAT_CONTENT_DIR = os.path.join(BASE_DIR, "bddk_mevzuat_icerik")

DOWNLOADER_CONCURRENCY = 10
DOWNLOAD_TIMEOUT = 300  # 5 dakika - buyuk PDF'ler icin
CONNECT_TIMEOUT = 30
BEKLEME_SURESI = 0.5
MAX_RETRY = 5

# HTTP Headers
BDDK_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.7",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
}

MEVZUAT_GOV_HEADERS = {
    "Accept": "application/pdf,application/msword,*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.7",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
}


# =============================================================================
# YARDIMCI FONKSIYONLAR
# =============================================================================

def temizle_html(html_text):
    """HTML'den temiz Turkce metin cikarir."""
    if not html_text:
        return ""

    # Script ve style kaldir
    text = re.sub(r'<script[^>]*>.*?</script>', '', html_text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL | re.IGNORECASE)

    # HTML etiketlerini kaldir
    text = re.sub(r'<[^>]+>', ' ', text)

    # HTML entity decode
    text = text.replace('&amp;', '&')
    text = text.replace('&lt;', '<')
    text = text.replace('&gt;', '>')
    text = text.replace('&quot;', '"')
    text = text.replace('&#39;', "'")
    text = text.replace('&nbsp;', ' ')
    text = text.replace('&#252;', 'ü')
    text = text.replace('&#220;', 'Ü')
    text = text.replace('&#246;', 'ö')
    text = text.replace('&#214;', 'Ö')
    text = text.replace('&#231;', 'ç')
    text = text.replace('&#199;', 'Ç')
    text = text.replace('&#351;', 'ş')
    text = text.replace('&#350;', 'Ş')
    text = text.replace('&#287;', 'ğ')
    text = text.replace('&#286;', 'Ğ')
    text = text.replace('&#305;', 'ı')
    text = text.replace('&#304;', 'İ')

    # Coklu bosluk ve satir sonu temizle
    text = re.sub(r'\s+', ' ', text)
    text = text.strip()

    return text


def tarih_donustur(tarih_str):
    """DD.MM.YYYY -> ISO format."""
    if not tarih_str:
        return None
    try:
        parts = tarih_str.strip().split('.')
        if len(parts) == 3:
            gun, ay, yil = parts
            dt = datetime(int(yil), int(ay), int(gun))
            return dt.strftime('%Y-%m-%dT00:00:00.000+00:00')
    except (ValueError, IndexError):
        pass
    return None


def get_record_id(kayit, kayit_turu="duyuru"):
    """Kayittan unique ID olusturur."""
    if kayit_turu == "duyuru":
        return str(kayit.get("duyuru_id", ""))
    else:
        # Mevzuat icin baslik + url hash
        baslik = kayit.get("baslik", "")
        url = kayit.get("url", "")
        key = f"{baslik}_{url}"
        return hashlib.md5(key.encode("utf-8")).hexdigest()


# =============================================================================
# RESUME / INDEX YONETIMI
# =============================================================================

def load_downloaded_index(hedef_klasor):
    """Daha once indirilmis kayit ID'lerini yukler."""
    downloaded = set()
    index_file = os.path.join(hedef_klasor, ".downloaded_index")

    if os.path.exists(index_file):
        try:
            with open(index_file, 'r', encoding='utf-8') as f:
                content = f.read()
                downloaded = set(content.strip().split('\n')) if content.strip() else set()
                if downloaded:
                    logger.info(f"Resume: {len(downloaded)} kayit index'ten yuklendi")
        except Exception as e:
            logger.warning(f"Index okunamadi: {e}")

    return downloaded


def save_downloaded_index(hedef_klasor, downloaded_ids):
    """Downloaded ID index'ini kaydeder."""
    if not downloaded_ids:
        return
    index_file = os.path.join(hedef_klasor, ".downloaded_index")
    try:
        with open(index_file, 'w', encoding='utf-8') as f:
            f.write('\n'.join(downloaded_ids))
    except Exception as e:
        logger.warning(f"Index kaydedilemedi: {e}")


# =============================================================================
# ASYNC HTTP CLIENT (basit, host-agnostic)
# =============================================================================

class DownloadClient:
    """Basit async HTTP client - farkli host'lara istek atabilir."""

    def __init__(self, max_concurrent=DOWNLOADER_CONCURRENCY):
        self.session = None
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.max_concurrent = max_concurrent

    async def create_session(self):
        connector = aiohttp.TCPConnector(
            limit=self.max_concurrent + 5,
            ttl_dns_cache=300,
            ssl=False
        )
        timeout = aiohttp.ClientTimeout(
            total=DOWNLOAD_TIMEOUT,
            connect=CONNECT_TIMEOUT
        )
        self.session = aiohttp.ClientSession(
            connector=connector,
            timeout=timeout
        )

    async def close(self):
        if self.session:
            await self.session.close()
            self.session = None

    async def download_bytes(self, url, headers=None, retries=MAX_RETRY):
        """URL'den binary content indirir."""
        if not url:
            return None, None

        async with self.semaphore:
            for deneme in range(retries):
                try:
                    async with self.session.get(url, headers=headers or BDDK_HEADERS) as response:
                        if response.status == 200:
                            content = await response.read()
                            content_type = response.headers.get('Content-Type', '')
                            return content, content_type
                        elif response.status >= 500:
                            wait = min(BEKLEME_SURESI * (2 ** deneme), 30)
                            await asyncio.sleep(wait)
                        else:
                            logger.debug(f"HTTP {response.status}: {url}")
                            return None, None
                except Exception as e:
                    logger.debug(f"Download retry {deneme+1}/{retries}: {e}")
                    await asyncio.sleep(BEKLEME_SURESI * (2 ** deneme))

            logger.warning(f"Download basarisiz ({retries}x): {url[:80]}")
            return None, None

    async def download_text(self, url, headers=None, retries=MAX_RETRY):
        """URL'den text content indirir."""
        if not url:
            return None

        async with self.semaphore:
            for deneme in range(retries):
                try:
                    async with self.session.get(url, headers=headers or BDDK_HEADERS) as response:
                        if response.status == 200:
                            try:
                                return await response.text(encoding='utf-8')
                            except UnicodeDecodeError:
                                return await response.text(encoding='latin-1')
                        elif response.status >= 500:
                            await asyncio.sleep(BEKLEME_SURESI * (2 ** deneme))
                        else:
                            return None
                except Exception as e:
                    logger.debug(f"Text download retry {deneme+1}/{retries}: {e}")
                    await asyncio.sleep(BEKLEME_SURESI * (2 ** deneme))
            return None


# =============================================================================
# DUYURU DONUSTURUCU
# =============================================================================

class DuyuruConverter:
    """Duyuru kayitlarini standart formata donusturur ve dosya indirir."""

    def __init__(self, client):
        self.client = client

    async def convert_and_save(self, kayit, hedef_klasor, downloaded_ids, istatistik, semaphore):
        """Tek bir duyuru kaydini isler: icerik al, donustur, kaydet."""
        if semaphore:
            await semaphore.acquire()

        task_id = f"duyuru-{kayit.get('duyuru_id', 0)}"
        baslangic = time.time()

        if istatistik:
            await istatistik.thread_basladi(task_id)

        try:
            record_id = get_record_id(kayit, "duyuru")

            # Resume kontrolu
            if record_id in downloaded_ids:
                if istatistik:
                    await istatistik.thread_bitti(task_id, basarili=True, sure=time.time() - baslangic)
                return True, record_id

            # Icerik al
            icerik_html = kayit.get("icerik_html", "")
            icerik_text = kayit.get("icerik_text", "")

            # base64_content: HTML icerik
            if icerik_html:
                base64_content = base64.b64encode(icerik_html.encode("utf-8")).decode("utf-8")
            else:
                base64_content = ""

            # tr_content: temizlenmis metin
            if icerik_text:
                tr_content = icerik_text.strip()
            else:
                tr_content = temizle_html(icerik_html)

            # Ek dosyalari indir ve base64 yap
            ekler_base64 = []
            for ek in kayit.get("ekler", []):
                ek_url = ek.get("url", "")
                if ek_url:
                    # Tam URL
                    if ek_url.startswith("/"):
                        ek_url = "https://www.bddk.org.tr" + ek_url

                    ek_bytes, ek_ct = await self.client.download_bytes(ek_url, headers=BDDK_HEADERS)
                    if ek_bytes:
                        ekler_base64.append({
                            "ad": ek.get("ad", ""),
                            "url": ek_url,
                            "content_type": ek_ct or "",
                            "base64_content": base64.b64encode(ek_bytes).decode("utf-8"),
                            "boyut": len(ek_bytes)
                        })

            # Standart formata donustur
            yeni_veri = {
                "documentId": str(kayit.get("duyuru_id", "")),
                "itemType": {
                    "name": "BDDKDUYURU",
                    "description": "BDDK Duyurusu"
                },
                "birimId": kayit.get("kategori_id"),
                "birimAdi": kayit.get("kategori", ""),
                "baslik": kayit.get("baslik", ""),
                "tarih": tarih_donustur(kayit.get("tarih", "")),
                "tarihStr": kayit.get("tarih", ""),
                "url": kayit.get("url", ""),
                "base64_content": base64_content,
                "tr_content": tr_content,
                "ekler": ekler_base64
            }

            # Dosyaya kaydet
            dosya_id = str(uuid.uuid4())
            dosya_yolu = os.path.join(hedef_klasor, f"{dosya_id}.json")

            with open(dosya_yolu, "w", encoding="utf-8") as f:
                json.dump(yeni_veri, f, ensure_ascii=False, indent=2)

            if istatistik:
                await istatistik.thread_bitti(task_id, basarili=True, sure=time.time() - baslangic)
            return True, record_id

        except Exception as e:
            logger.error(f"Duyuru donusturme hatasi: {e}")
            if istatistik:
                await istatistik.thread_bitti(task_id, basarili=False, sure=time.time() - baslangic)
            return False, None
        finally:
            if semaphore:
                semaphore.release()


# =============================================================================
# MEVZUAT DONUSTURUCU
# =============================================================================

class MevzuatConverter:
    """Mevzuat kayitlarini standart formata donusturur ve PDF/DOC indirir."""

    def __init__(self, client):
        self.client = client

    def _extract_text_from_pdf(self, pdf_bytes):
        """PDF'den metin cikarir (PyPDF2 veya fallback)."""
        try:
            import PyPDF2
            import io
            reader = PyPDF2.PdfReader(io.BytesIO(pdf_bytes))
            texts = []
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    texts.append(page_text)
            return "\n".join(texts).strip()
        except ImportError:
            logger.debug("PyPDF2 yuklu degil, PDF metin cikarma atlandi.")
            return ""
        except Exception as e:
            logger.debug(f"PDF metin cikarma hatasi: {e}")
            return ""

    async def convert_and_save(self, kayit, hedef_klasor, downloaded_ids, istatistik, semaphore):
        """Tek bir mevzuat kaydini isler: PDF/DOC indir, donustur, kaydet."""
        if semaphore:
            await semaphore.acquire()

        task_id = f"mevzuat-{kayit.get('baslik', '')[:30]}"
        baslangic = time.time()

        if istatistik:
            await istatistik.thread_basladi(task_id)

        try:
            record_id = get_record_id(kayit, "mevzuat")

            # Resume kontrolu
            if record_id in downloaded_ids:
                if istatistik:
                    await istatistik.thread_bitti(task_id, basarili=True, sure=time.time() - baslangic)
                return True, record_id

            base64_content = ""
            tr_content = ""
            indirilen_dosya_turu = ""

            # 0. Oncelik: Mevzuat.gov.tr /File/GeneratePdf ile dogrudan PDF olusturma (En saglam yontem)
            ana_url = kayit.get("url", "")
            if ana_url and "mevzuat.gov.tr" in ana_url:
                import urllib.parse as uparse
                parsed = uparse.urlparse(ana_url)
                qs = uparse.parse_qs(parsed.query)
                gen_pdf_url = ""

                # mevuat?MevzuatNo=42628&MevzuatTur=7&MevzuatTertip=5
                if "MevzuatNo" in qs and "MevzuatTur" in qs and "MevzuatTertip" in qs:
                    gen_pdf_url = f"https://www.mevzuat.gov.tr/File/GeneratePdf?mevzuatNo={qs['MevzuatNo'][0]}&mevzuatTur={qs['MevzuatTur'][0]}&mevzuatTertip={qs['MevzuatTertip'][0]}"
                
                # Metin.Aspx?MevzuatKod=7.5.10746
                elif "MevzuatKod" in qs:
                    mkod_parts = qs["MevzuatKod"][0].split('.')
                    if len(mkod_parts) >= 3:
                        # MevzuatTur.MevzuatTertip.MevzuatNo
                        gen_pdf_url = f"https://www.mevzuat.gov.tr/File/GeneratePdf?mevzuatNo={mkod_parts[2]}&mevzuatTur={mkod_parts[0]}&mevzuatTertip={mkod_parts[1]}"
                
                if gen_pdf_url:
                    gen_bytes, ct = await self.client.download_bytes(gen_pdf_url, headers=MEVZUAT_GOV_HEADERS)
                    if gen_bytes and gen_bytes.startswith(b'%PDF'):
                        base64_content = base64.b64encode(gen_bytes).decode("utf-8")
                        tr_content = self._extract_text_from_pdf(gen_bytes)
                        indirilen_dosya_turu = "pdf"

            # 1. Eger GeneratePdf calismadiysa eski PDF url'sini dene
            if not base64_content:
                pdf_url = kayit.get("pdf_url", "")
                if pdf_url:
                    pdf_bytes, ct = await self.client.download_bytes(pdf_url, headers=MEVZUAT_GOV_HEADERS)
                    if pdf_bytes:
                        if b'<html' in pdf_bytes[:500].lower() or b'<!doc' in pdf_bytes[:500].lower():
                            logger.debug(f"PDF linkinden HTML geldi (Soft 404): {pdf_url}")
                            pdf_bytes = None
                        elif pdf_bytes.startswith(b'%PDF'):
                            base64_content = base64.b64encode(pdf_bytes).decode("utf-8")
                            tr_content = self._extract_text_from_pdf(pdf_bytes)
                            indirilen_dosya_turu = "pdf"

            # 2. Hala yoksa DOC dene
            if not base64_content:
                doc_url = kayit.get("doc_url", "")
                if doc_url:
                    doc_bytes, ct = await self.client.download_bytes(doc_url, headers=MEVZUAT_GOV_HEADERS)
                    if doc_bytes and not (b'<html' in doc_bytes[:500].lower() or b'<!doc' in doc_bytes[:500].lower()):
                        base64_content = base64.b64encode(doc_bytes).decode("utf-8")
                        indirilen_dosya_turu = "doc"

            # 3. Hala icerik yoksa, ana URL'den HTML metnini cek (Mevzuat.gov.tr text iframe fallback)
            if not tr_content:
                if ana_url and "mevzuat.gov.tr" in ana_url:
                    ana_html = await self.client.download_text(ana_url, headers=MEVZUAT_GOV_HEADERS)
                    if ana_html:
                        import re
                        iframe_match = re.search(r'<iframe[^>]+src=[\"\'](.*?)[\"\']', ana_html, re.I)
                        if iframe_match:
                            iframe_src = iframe_match.group(1)
                            if iframe_src.startswith('/'):
                                iframe_src = "https://www.mevzuat.gov.tr" + iframe_src
                            elif not iframe_src.startswith('http'):
                                iframe_src = "https://www.mevzuat.gov.tr/" + iframe_src
                                
                            iframe_html = await self.client.download_text(iframe_src, headers=MEVZUAT_GOV_HEADERS)
                            if iframe_html:
                                tr_content = temizle_html(iframe_html)
                                if not base64_content:
                                    base64_content = base64.b64encode(iframe_html.encode("utf-8")).decode("utf-8")
                                    indirilen_dosya_turu = "html"
                        else:
                            tr_content = temizle_html(ana_html)
                            if not base64_content:
                                base64_content = base64.b64encode(ana_html.encode("utf-8")).decode("utf-8")
                                indirilen_dosya_turu = "html"

            # 4. Hala base64 yoksa ek linkleri dene
            if not base64_content:
                for ek in kayit.get("ek_linkler", []):
                    ek_url = ek.get("url", "")
                    if ek_url and "bddk.org.tr" in ek_url:
                        ek_bytes, ct = await self.client.download_bytes(ek_url, headers=BDDK_HEADERS)
                        if ek_bytes:
                            base64_content = base64.b64encode(ek_bytes).decode("utf-8")
                            indirilen_dosya_turu = ek.get("tur", "ek")
                            if b'<html' in ek_bytes[:500].lower():
                                tr_content = temizle_html(ek_bytes.decode('utf-8', errors='ignore'))
                            elif ek_bytes.startswith(b'%PDF'):
                                tr_content = self._extract_text_from_pdf(ek_bytes)
                                indirilen_dosya_turu = "pdf"
                            break

            # 4. Hic indiremediyse bile kaydet (metadata)
            # Standart formata donustur
            yeni_veri = {
                "documentId": record_id,
                "itemType": {
                    "name": "BDDKMEVZUAT",
                    "description": "BDDK Mevzuati"
                },
                "birimId": kayit.get("kategori_id"),
                "birimAdi": kayit.get("kategori", ""),
                "altKategori": kayit.get("alt_kategori", ""),
                "baslik": kayit.get("baslik", ""),
                "url": kayit.get("url", ""),
                "detayTuru": kayit.get("detay_turu", ""),
                "dosyaTuru": indirilen_dosya_turu,
                "base64_content": base64_content,
                "tr_content": tr_content,
            }

            # Dosyaya kaydet
            dosya_id = str(uuid.uuid4())
            dosya_yolu = os.path.join(hedef_klasor, f"{dosya_id}.json")

            with open(dosya_yolu, "w", encoding="utf-8") as f:
                json.dump(yeni_veri, f, ensure_ascii=False, indent=2)

            basarili = bool(base64_content)
            if istatistik:
                await istatistik.thread_bitti(task_id, basarili=basarili, sure=time.time() - baslangic)
            return basarili, record_id

        except Exception as e:
            logger.error(f"Mevzuat donusturme hatasi: {e}")
            if istatistik:
                await istatistik.thread_bitti(task_id, basarili=False, sure=time.time() - baslangic)
            return False, None
        finally:
            if semaphore:
                semaphore.release()


# =============================================================================
# ANA DOWNLOADER SINIFI
# =============================================================================

class BddkContentDownloader:
    """
    BDDK icerik indirici ve donusturucu.

    ornek2/downloader.py pattern'ini takip eder:
    - Metadata JSON oku
    - Icerik indir (HTML/PDF/DOC)
    - base64_content + tr_content olustur
    - Her kaydi ayri UUID.json olarak kaydet
    - Resume destegi (.downloaded_index)
    """

    def __init__(self, max_concurrent=DOWNLOADER_CONCURRENCY):
        self.client = None
        self.max_concurrent = max_concurrent

    async def __aenter__(self):
        self.client = DownloadClient(max_concurrent=self.max_concurrent)
        await self.client.create_session()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.client:
            await self.client.close()
        return False

    async def _process_file(self, json_dosya_yolu, hedef_klasor, converter_cls, kayit_turu):
        """Tek bir metadata JSON dosyasini isler."""
        dosya_adi = os.path.basename(json_dosya_yolu)
        kategori_klasor = os.path.join(hedef_klasor, os.path.splitext(dosya_adi)[0])
        os.makedirs(kategori_klasor, exist_ok=True)

        logger.info(f"\n--- {dosya_adi} isleniyor ---")

        try:
            with open(json_dosya_yolu, 'r', encoding='utf-8') as f:
                kayitlar = json.load(f)

            if not isinstance(kayitlar, list):
                logger.warning(f"  Gecersiz format: {dosya_adi}")
                return {"total": 0, "success": 0, "failed": 0, "skipped": 0}

            # Resume
            downloaded_ids = load_downloaded_index(kategori_klasor)
            onceden = len(downloaded_ids)

            # Filtreleme
            indirilecekler = []
            for k in kayitlar:
                rid = get_record_id(k, kayit_turu)
                if rid and rid not in downloaded_ids:
                    indirilecekler.append(k)

            if not indirilecekler:
                logger.info(f"  Tumu zaten indirilmis ({onceden} kayit)")
                return {"total": len(kayitlar), "success": onceden, "failed": 0, "skipped": onceden}

            logger.info(f"  {len(indirilecekler)} indirilecek ({onceden} atlanacak)")

            # Converter
            converter = converter_cls(self.client)
            semaphore = asyncio.Semaphore(self.max_concurrent)

            istatistik = ConcurrentIstatistik(
                max_workers=self.max_concurrent,
                toplam_is=len(indirilecekler),
                logger=logger
            )

            # Paralel indirme
            tasks = [
                converter.convert_and_save(k, kategori_klasor, downloaded_ids, istatistik, semaphore)
                for k in indirilecekler
            ]

            results = await asyncio.gather(*tasks, return_exceptions=True)

            basarili = 0
            hatali = 0
            yeni_ids = set()

            for result in results:
                if isinstance(result, Exception):
                    hatali += 1
                elif isinstance(result, tuple):
                    success, rid = result
                    if success:
                        basarili += 1
                        if rid:
                            yeni_ids.add(rid)
                    else:
                        hatali += 1
                else:
                    hatali += 1

            await istatistik.ozet()

            # Index guncelle
            all_ids = downloaded_ids | yeni_ids
            save_downloaded_index(kategori_klasor, all_ids)

            logger.info(f"  {basarili} yeni, {onceden} onceden, {hatali} hatali")
            return {
                "total": len(kayitlar),
                "success": basarili + onceden,
                "failed": hatali,
                "skipped": onceden
            }

        except Exception as e:
            logger.error(f"Dosya islenirken hata ({dosya_adi}): {e}")
            return {"total": 0, "success": 0, "failed": 0, "skipped": 0}

    async def run_duyurular(self):
        """Tum duyuru JSON dosyalarini isler."""
        logger.info("=" * 70)
        logger.info("BDDK DUYURU ICERIK INDIRICI VE DONUSTURUCU")
        logger.info(f"Concurrency: {self.max_concurrent} | Resume: Aktif")
        logger.info("=" * 70)

        if not os.path.exists(DUYURU_METADATA_DIR):
            logger.error(f"Duyuru metadata klasoru bulunamadi: {DUYURU_METADATA_DIR}")
            return {"total": 0, "success": 0, "failed": 0, "skipped": 0}

        json_dosyalar = [
            os.path.join(DUYURU_METADATA_DIR, f)
            for f in os.listdir(DUYURU_METADATA_DIR)
            if f.endswith('.json')
        ]

        if not json_dosyalar:
            logger.warning("Duyuru JSON dosyasi bulunamadi.")
            return {"total": 0, "success": 0, "failed": 0, "skipped": 0}

        logger.info(f"Islenecek dosya: {len(json_dosyalar)}")

        total = {"total": 0, "success": 0, "failed": 0, "skipped": 0}
        for dosya in json_dosyalar:
            stats = await self._process_file(dosya, DUYURU_CONTENT_DIR, DuyuruConverter, "duyuru")
            for k in total:
                total[k] += stats[k]

        logger.info(f"\nDUYURU TOPLAM: {total['total']} | OK: {total['success']} | Hata: {total['failed']} | Atlanan: {total['skipped']}")
        return total

    async def run_mevzuatlar(self):
        """Tum mevzuat JSON dosyalarini isler."""
        logger.info("=" * 70)
        logger.info("BDDK MEVZUAT ICERIK INDIRICI VE DONUSTURUCU")
        logger.info(f"Concurrency: {self.max_concurrent} | Resume: Aktif")
        logger.info("=" * 70)

        if not os.path.exists(MEVZUAT_METADATA_DIR):
            logger.error(f"Mevzuat metadata klasoru bulunamadi: {MEVZUAT_METADATA_DIR}")
            return {"total": 0, "success": 0, "failed": 0, "skipped": 0}

        json_dosyalar = [
            os.path.join(MEVZUAT_METADATA_DIR, f)
            for f in os.listdir(MEVZUAT_METADATA_DIR)
            if f.endswith('.json')
        ]

        if not json_dosyalar:
            logger.warning("Mevzuat JSON dosyasi bulunamadi.")
            return {"total": 0, "success": 0, "failed": 0, "skipped": 0}

        logger.info(f"Islenecek dosya: {len(json_dosyalar)}")

        total = {"total": 0, "success": 0, "failed": 0, "skipped": 0}
        for dosya in json_dosyalar:
            stats = await self._process_file(dosya, MEVZUAT_CONTENT_DIR, MevzuatConverter, "mevzuat")
            for k in total:
                total[k] += stats[k]

        logger.info(f"\nMEVZUAT TOPLAM: {total['total']} | OK: {total['success']} | Hata: {total['failed']} | Atlanan: {total['skipped']}")
        return total

    async def run(self, sadece_duyuru=False, sadece_mevzuat=False):
        """Ana calistirma metodu."""
        duyuru_stats = {"total": 0, "success": 0, "failed": 0, "skipped": 0}
        mevzuat_stats = {"total": 0, "success": 0, "failed": 0, "skipped": 0}

        if not sadece_mevzuat:
            duyuru_stats = await self.run_duyurular()

        if not sadece_duyuru:
            mevzuat_stats = await self.run_mevzuatlar()

        # Genel ozet
        logger.info("\n" + "=" * 70)
        logger.info("GENEL OZET")
        logger.info(f"Duyuru : {duyuru_stats['success']}/{duyuru_stats['total']} basarili")
        logger.info(f"Mevzuat: {mevzuat_stats['success']}/{mevzuat_stats['total']} basarili")
        logger.info("=" * 70)

        return {"duyuru": duyuru_stats, "mevzuat": mevzuat_stats}


# =============================================================================
# ENTRY POINTS
# =============================================================================

async def async_run(sadece_duyuru=False, sadece_mevzuat=False):
    async with BddkContentDownloader() as downloader:
        return await downloader.run(
            sadece_duyuru=sadece_duyuru,
            sadece_mevzuat=sadece_mevzuat
        )


def run(sadece_duyuru=False, sadece_mevzuat=False):
    return asyncio.run(async_run(sadece_duyuru, sadece_mevzuat))
