import os

# =============================================================================
# BASE URL
# =============================================================================

BASE_URL = "https://www.bddk.org.tr"

# Mevzuat liste URL pattern'i
MEVZUAT_LISTE_URL = BASE_URL + "/Mevzuat/Liste/{kategori_id}"

# =============================================================================
# MEVZUAT KATEGORİLERİ
# =============================================================================
# /Mevzuat sayfasındaki kategori linkleri

MEVZUAT_KATEGORILER = {
    49: "Kanunlar",
    50: "Bankacılık Kanununa İlişkin Düzenlemeler",
    51: "Banka Kartları ve Kredi Kartları Kanununa İlişkin Düzenlemeler",
    52: "Finansal Kiralama, Faktoring, Finansman ve Tasarruf Finansman Şirketleri Kanununa İlişkin Düzenlemeler",
    54: "Bankacılık Düzenleme ve Denetleme Kurumuna İlişkin Düzenlemeler",
    55: "Resmi Gazetede Yayımlanan Kurul Kararları",
    56: "Resmi Gazetede Yayımlanmayan Kurul Kararları",
    58: "Düzenleme Taslakları",
    63: "Mülga Düzenlemeler",
}

# =============================================================================
# PERFORMANS AYARLARI
# =============================================================================

BEKLEME_SURESI = 1.0
TIMEOUT = 60
CONNECT_TIMEOUT = 30
MAX_RETRY = 5
SCRAPER_CONCURRENCY = 5  # Mevzuat sayfaları az, düşük tutuyoruz

# =============================================================================
# DOSYA YOLLARI
# =============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEVZUAT_OUTPUT_DIR = os.path.join(BASE_DIR, "bddk_mevzuat")

# =============================================================================
# HTTP HEADERS
# =============================================================================

HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "Accept-Encoding": "gzip, deflate, br, zstd",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Connection": "keep-alive",
    "Host": "www.bddk.org.tr",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
    "sec-ch-ua": '"Google Chrome";v="147", "Not.A/Brand";v="8", "Chromium";v="147"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}
