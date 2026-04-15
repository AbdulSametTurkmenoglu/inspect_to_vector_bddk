"""
BDDK Mevzuat Scraper Modulu

BDDK web sitesinden mevzuat bilgilerini asenkron olarak ceker ve JSON dosyalarina kaydeder.

YAPI:
=====
Mevzuat liste sayfalari (/Mevzuat/Liste/{id}) iki turlu yapi icerir:

1. DUZGUN TABLO (accordion olmadan):
   .accordionBody > table.table > tbody > tr > td > a.mevzuatBaslik.baslikContainer

2. ACCORDION (3. seviye alt kategoriler ile):
   #accordion > div.card > .card-header > h5 > button (accordion baslik)
   #accordion > div.card > .accordionBody > ul > li > a.baslikContainer (liste)
   #accordion > div.card > .accordionBody > table > tbody > tr > td > a.baslikContainer (tablo)

Her mevzuat item'i icin:
- baslik: Mevzuat adi
- url: Dis link (mevzuat.gov.tr) veya ic link
- detay_turu: webLink, pdfLink, vb.
- alt_kategori: Accordion baslik (varsa)
- pdf_url: Mevzuat.gov.tr'den PDF link (varsa)
- doc_url: Mevzuat.gov.tr'den DOC link (varsa)
"""
import os
import asyncio
import re
import time
from bs4 import BeautifulSoup

from mevzuat_config import (
    BASE_URL, MEVZUAT_LISTE_URL,
    MEVZUAT_KATEGORILER, MEVZUAT_OUTPUT_DIR, SCRAPER_CONCURRENCY, BEKLEME_SURESI
)
from utils import get_logger, slugify, json_dumps, json_loads, ConcurrentIstatistik
from client import AsyncApiClient

logger = get_logger("bddk_mevzuat")


class MevzuatScraperError(Exception):
    """Mevzuat Scraper icin ozel hata sinifi."""
    pass


class BddkMevzuatScraper:
    """
    Asenkron BDDK Mevzuat Scraper.

    BDDK web sitesinden (www.bddk.org.tr/Mevzuat) tum mevzuat kategorilerindeki
    yasal duzenleme bilgilerini asenkron olarak ceker.
    """

    def __init__(self):
        self.client = None
        self._ensure_output_dir()

    def _ensure_output_dir(self):
        """Output klasorunu olusturur."""
        try:
            os.makedirs(MEVZUAT_OUTPUT_DIR, exist_ok=True)
        except (PermissionError, OSError) as e:
            raise MevzuatScraperError(f"Klasor olusturulamadi: {e}")

    async def __aenter__(self):
        self.client = AsyncApiClient(max_concurrent=SCRAPER_CONCURRENCY)
        await self.client.create_session()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.client:
            await self.client.close()
        return False

    # =========================================================================
    # JSON ISLEMLERI
    # =========================================================================

    def _write_json(self, dosya_yolu, kayitlar):
        """JSON dosyasina yazar."""
        if not dosya_yolu or not kayitlar:
            return False
        try:
            with open(dosya_yolu, "w", encoding="utf-8") as f:
                json_str = json_dumps(kayitlar)
                f.write(json_str if json_str else "[]")
            return True
        except Exception as e:
            logger.error(f"Dosya yazma hatasi: {e}")
            return False

    def _load_existing_data(self, dosya_yolu):
        """Mevcut JSON dosyasini yukler."""
        if not os.path.exists(dosya_yolu):
            return []
        try:
            with open(dosya_yolu, 'r', encoding='utf-8') as f:
                data = json_loads(f.read())
                if isinstance(data, list):
                    return data
        except Exception as e:
            logger.warning(f"Mevcut veri yuklenemedi: {e}")
        return []

    # =========================================================================
    # HTML PARSE ISLEMLERI
    # =========================================================================

    def _parse_mevzuat_liste(self, html, kategori_id, kategori_adi):
        """
        Mevzuat liste sayfasindan item'leri parse eder.

        Iki yapiyi destekler:
        1. Accordion ile gruplu liste (div.card > .accordionBody)
        2. Dogrudan tablo (.accordionBody > table)

        Returns:
            list: [{"baslik": str, "url": str, "detay_turu": str, ...}, ...]
        """
        if not html:
            return []

        soup = BeautifulSoup(html, 'html.parser')
        mevzuatlar = []

        # content-container icindeki accordion'i bul
        content = soup.find('div', id='content-container')
        if not content:
            content = soup

        accordion = content.find('div', id='accordion')

        if accordion:
            # Accordion var mi kontrol et (div.card varsa accordion yapisi)
            cards = accordion.find_all('div', class_='card')

            if cards:
                # ACCORDION YAPISI: Her card bir alt kategori
                for card in cards:
                    # Alt kategori basligi
                    header_btn = card.find('button')
                    if header_btn:
                        # small etiketi sayi iceriyor, onu cikar
                        small = header_btn.find('small')
                        sayi_text = small.get_text(strip=True) if small else ""
                        alt_kategori = header_btn.get_text(strip=True)
                        if sayi_text and alt_kategori.endswith(sayi_text):
                            alt_kategori = alt_kategori[:-len(sayi_text)].strip()
                    else:
                        alt_kategori = ""

                    # Accordion body icindeki mevzuat kayitlarini cek
                    body = card.find('div', class_='accordionBody')
                    if body:
                        items = self._parse_accordion_body(body, alt_kategori)
                        mevzuatlar.extend(items)
            else:
                # ACCORDION YOK: Dogrudan accordionBody icindeki tablo/liste
                body = accordion.find('div', class_='accordionBody')
                if body:
                    items = self._parse_accordion_body(body, "")
                    mevzuatlar.extend(items)
        else:
            # Accordion yok, dogrudan accordionBody ara
            body = content.find('div', class_='accordionBody')
            if body:
                items = self._parse_accordion_body(body, "")
                mevzuatlar.extend(items)

        # Kategori bilgisi ekle
        for m in mevzuatlar:
            m['kategori'] = kategori_adi
            m['kategori_id'] = kategori_id

        return mevzuatlar

    def _parse_accordion_body(self, body, alt_kategori):
        """
        Bir accordionBody icindeki mevzuat kayitlarini parse eder.

        - table > tbody > tr > td > a.baslikContainer (tablo yapisi)
        - ul > li > a.baslikContainer (liste yapisi)
        """
        items = []

        # 1. Tablo yapisi
        tables = body.find_all('table')
        for table in tables:
            rows = table.find_all('tr')
            for row in rows:
                tds = row.find_all('td')
                if not tds:
                    continue

                # Baslik linki
                baslik_link = tds[0].find('a', class_='baslikContainer')
                if not baslik_link:
                    baslik_link = tds[0].find('a', class_='mevzuatBaslik')
                if not baslik_link:
                    baslik_link = tds[0].find('a')

                if not baslik_link:
                    continue

                baslik = baslik_link.get_text(strip=True)
                href = baslik_link.get('href', '')
                detay_turu = baslik_link.get('data-detayturu', baslik_link.get('data-detayTuru', ''))

                # Tam URL olustur
                if href.startswith('/'):
                    url = BASE_URL + href
                else:
                    url = href

                # Ek butonlari (PDF, DOC, webLink ikonlari)
                ek_linkler = []
                for td in tds[1:]:
                    btn = td.find('a', class_='detayliGor')
                    if btn:
                        btn_href = btn.get('href', '')
                        btn_turu = btn.get('data-detayturu', btn.get('data-detayTuru', ''))
                        if btn_href:
                            ek_url = BASE_URL + btn_href if btn_href.startswith('/') else btn_href
                            ek_linkler.append({
                                "url": ek_url,
                                "tur": btn_turu
                            })

                    # Ek dosya linkleri (EkGetir)
                    ek_btn = td.find('a', href=re.compile(r'/Mevzuat/EkGetir/'))
                    if ek_btn:
                        ek_href = ek_btn.get('href', '')
                        ek_url = BASE_URL + ek_href if ek_href.startswith('/') else ek_href
                        ek_linkler.append({
                            "url": ek_url,
                            "tur": "ekDosya"
                        })

                item = {
                    "baslik": baslik,
                    "url": url,
                    "detay_turu": detay_turu,
                    "alt_kategori": alt_kategori,
                    "ek_linkler": ek_linkler
                }

                # Mevzuat.gov.tr linkleri icin PDF/DOC URL'leri cikar
                if 'mevzuat.gov.tr' in url:
                    pdf_doc = self._extract_mevzuat_gov_links(url)
                    item.update(pdf_doc)

                items.append(item)

        # 2. Liste yapisi (ul > li)
        uls = body.find_all('ul', recursive=False)
        for ul in uls:
            lis = ul.find_all('li', recursive=False)
            for li in lis:
                baslik_link = li.find('a', class_='baslikContainer')
                if not baslik_link:
                    baslik_link = li.find('a')
                if not baslik_link:
                    continue

                baslik = baslik_link.get_text(strip=True)
                href = baslik_link.get('href', '')
                detay_turu = baslik_link.get('data-detayturu', baslik_link.get('data-detayTuru', ''))

                if href.startswith('/'):
                    url = BASE_URL + href
                else:
                    url = href

                item = {
                    "baslik": baslik,
                    "url": url,
                    "detay_turu": detay_turu,
                    "alt_kategori": alt_kategori,
                    "ek_linkler": []
                }

                # Mevzuat.gov.tr linkleri icin PDF/DOC
                if 'mevzuat.gov.tr' in url:
                    pdf_doc = self._extract_mevzuat_gov_links(url)
                    item.update(pdf_doc)

                items.append(item)

        return items

    def _extract_mevzuat_gov_links(self, url):
        """
        Mevzuat.gov.tr URL'sinden PDF ve DOC download linklerini olusturur.

        Ornek:
        URL: http://www.mevzuat.gov.tr/Metin1.Aspx?MevzuatKod=1.5.5411&...
        PDF: https://www.mevzuat.gov.tr/MevzuatMetin/1.5.5411.pdf
        DOC: https://www.mevzuat.gov.tr/MevzuatMetin/1.5.5411.doc
        """
        result = {"pdf_url": "", "doc_url": ""}

        # MevzuatKod parametresini cikar
        match = re.search(r'MevzuatKod=([^&]+)', url)
        if match:
            kod = match.group(1)
            result["pdf_url"] = f"https://www.mevzuat.gov.tr/MevzuatMetin/{kod}.pdf"
            result["doc_url"] = f"https://www.mevzuat.gov.tr/MevzuatMetin/{kod}.doc"
            return result

        # Yeni format: /mevzuat?MevzuatNo=5411&MevzuatTur=1&MevzuatTertip=5
        no_match = re.search(r'MevzuatNo=(\d+)', url)
        tur_match = re.search(r'MevzuatTur=(\d+)', url)
        tertip_match = re.search(r'MevzuatTertip=(\d+)', url)

        if no_match and tur_match and tertip_match:
            kod = f"{tur_match.group(1)}.{tertip_match.group(1)}.{no_match.group(1)}"
            result["pdf_url"] = f"https://www.mevzuat.gov.tr/MevzuatMetin/{kod}.pdf"
            result["doc_url"] = f"https://www.mevzuat.gov.tr/MevzuatMetin/{kod}.doc"

        return result

    # =========================================================================
    # KATEGORI BAZLI VERI CEKME
    # =========================================================================

    async def kategori_cek(self, kategori_id, kategori_adi):
        """
        Bir kategori icin tum mevzuatlari ceker.

        Returns:
            int: Cekilen toplam mevzuat sayisi
        """
        dosya_adi = f"mevzuat_{slugify(kategori_adi)}.json"
        tam_dosya_yolu = os.path.join(MEVZUAT_OUTPUT_DIR, dosya_adi)

        logger.info(f"\n--- '{kategori_adi}' (ID: {kategori_id}) icin veri cekme baslatiliyor ---")

        # Liste sayfasini cek
        liste_url = MEVZUAT_LISTE_URL.format(kategori_id=kategori_id)
        logger.info(f"Liste sayfasi cekiliyor: {liste_url}")

        html = await self.client.get(liste_url)
        if not html:
            logger.warning(f"'{kategori_adi}' icin liste sayfasi cekilemedi.")
            return 0

        # Mevzuat kayitlarini parse et
        mevzuatlar = self._parse_mevzuat_liste(html, kategori_id, kategori_adi)
        if not mevzuatlar:
            logger.warning(f"'{kategori_adi}' icin mevzuat bulunamadi.")
            return 0

        logger.info(f"[OK] {len(mevzuatlar)} mevzuat bulundu.")

        # Alt kategori ozeti
        alt_kategoriler = set(m.get('alt_kategori', '') for m in mevzuatlar if m.get('alt_kategori'))
        if alt_kategoriler:
            logger.info(f"  Alt kategoriler: {', '.join(alt_kategoriler)}")

        # Kaydet
        logger.info(f"Dosyaya yaziliyor: {len(mevzuatlar):,} kayit...")
        self._write_json(tam_dosya_yolu, mevzuatlar)

        logger.info(f"  Toplam kayit: {len(mevzuatlar):,}")
        return len(mevzuatlar)

    # =========================================================================
    # ANA CALISTIRMA
    # =========================================================================

    async def run(self):
        """Ana calistirma metodu - tum mevzuat kategorilerini ceker."""
        logger.info("=" * 70)
        logger.info("BDDK MEVZUAT SCRAPER (ASYNC)")
        logger.info(f"Kategori Sayisi: {len(MEVZUAT_KATEGORILER)} | Concurrency: {SCRAPER_CONCURRENCY}")
        logger.info("=" * 70)

        toplam_genel = 0
        basarili_kategoriler = 0
        hatali_kategoriler = 0

        for kategori_id, kategori_adi in MEVZUAT_KATEGORILER.items():
            try:
                logger.info(f"\n{'=' * 50}")
                logger.info(f">>> Kategori: {kategori_adi} (ID: {kategori_id}) <<<")
                logger.info(f"{'=' * 50}")

                toplam = await self.kategori_cek(kategori_id, kategori_adi)
                toplam_genel += toplam
                basarili_kategoriler += 1

                # Kategoriler arasi bekleme
                await asyncio.sleep(BEKLEME_SURESI)

            except Exception as e:
                logger.error(f"Kategori hatasi ({kategori_adi}): {e}")
                hatali_kategoriler += 1

        # Ozet
        logger.info("\n" + "=" * 70)
        logger.info("ISLEM TAMAMLANDI")
        logger.info(f"Toplam Mevzuat: {toplam_genel:,}")
        logger.info(f"Basarili Kategoriler: {basarili_kategoriler} | Hatali: {hatali_kategoriler}")
        logger.info("=" * 70)

        return toplam_genel


# =============================================================================
# ENTRY POINTS
# =============================================================================

async def async_run_mevzuat_scraper():
    """Async entry point."""
    async with BddkMevzuatScraper() as scraper:
        return await scraper.run()


def run_mevzuat_scraper():
    """Sync entry point."""
    return asyncio.run(async_run_mevzuat_scraper())
