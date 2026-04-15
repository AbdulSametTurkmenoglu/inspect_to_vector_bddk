import os

# =============================================================================
# BASE URL
# =============================================================================

BASE_URL = "https://www.bddk.org.tr"

# Liste ve detay URL pattern'leri
LISTE_URL = BASE_URL + "/Duyuru/Liste/{kategori_id}"
DETAY_URL = BASE_URL + "/Duyuru/Detay/{duyuru_id}"

# =============================================================================
# DUYURU KATEGORİLERİ
# =============================================================================
# /Duyuru sayfasındaki kategori linkleri

KATEGORILER = {
    39: "Basın Duyuruları",
    40: "Mevzuat Duyuruları",
    48: "Kuruluş Duyuruları",
    42: "Veri Yayımlama Duyuruları",
    41: "İnsan Kaynakları Duyuruları",
    197: "Güncel Duyurular",
    43: "Duyuru Arşivi",
}

# =============================================================================
# PERFORMANS AYARLARI
# =============================================================================

# İstekler arası bekleme süresi (saniye)
BEKLEME_SURESI = 1.0

# HTTP timeout (saniye)
TIMEOUT = 60

# Bağlantı timeout (saniye)
CONNECT_TIMEOUT = 30

# Maksimum yeniden deneme sayısı
MAX_RETRY = 5

# =============================================================================
# CONCURRENCY AYARLARI
# =============================================================================

# Scraper için aynı anda atılacak request sayısı
# BDDK sitesi için düşük tutuyoruz (ASP.NET, rate limit hassas)
SCRAPER_CONCURRENCY = 10

# Downloader için concurrent işlem sayısı
DOWNLOADER_CONCURRENCY = 5

# =============================================================================
# DOSYA YOLLARI
# =============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "bddk_duyurular")
CONTENT_DIR = os.path.join(BASE_DIR, "bddk_duyurular_icerik")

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

# =============================================================================
# BATCH AYARLARI
# =============================================================================

# Progress log aralığı
PROGRESS_LOG_INTERVAL = 10
