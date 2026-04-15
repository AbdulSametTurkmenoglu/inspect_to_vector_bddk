# BDDK Veri Kazıma ve İçerik Dönüştürme Boru Hattı (Data Scraping & Pipeline)

Bu proje, Bankacılık Düzenleme ve Denetleme Kurumu (BDDK) web sitesindeki **Duyuru** ve **Mevzuat** verilerini otomatik olarak toplayan, meta verilerini çıkaran ve bu verilere ait kaynak dokümanları (HTML, PDF, DOC) indirerek arama motorlarına (örn. Elasticsearch) veya Vektör Veritabanlarına aktarım için standartlaştıran asenkron bir Python botudur.

## Proje Mimarisi ve Özellikler

Proje 3 temel aşamadan oluşmaktadır:
1. **Asenkron Meta-Veri Çekimi (Scraping):** Tüm liste sayfaları dolaşılarak `documentId`, başlık, tarih, tür, ve URL bilgileri ayıklanır.
2. **Akıllı Belge İndirme (Content Downloader):** Duyuru ve mevzuat içlerindeki asıl metinler veya PDF ekleri hedeflenerek Concurrent (eşzamanlı) olarak indirilir.
3. **Metin Ayrıştırma & Formatlama (Extraction & Conversion):** İndirilen dosyalar base64 formatında saklanırken, PDF'lerin ve HTML'lerin içindeki düz Türkçe metinler OCR veya native yaklaşımlarla (PyPDF2 / BeautifulSoup) ayıklanır (`tr_content`). Tüm çıktı UUID isimli JSON dosyaları olarak paketlenir.

## Dosya Yapısı ve Görevleri

- `scraper.py` / `main.py`: BDDK Duyurular sayfasındaki 7 farklı kategoriyi eşzamanlı kazıyarak `bddk_duyurular.json` dosyasını oluşturur.
- `mevzuat_scraper.py` / `mevzuat_main.py`: BDDK Mevzuat sayfasındaki 9 farklı accordion kategorisini dolaşır, PDF/DOC bağlantılarını (mevzuat.gov.tr dahil) çekerek `mevzuat_scraped.json` dosyasını oluşturur.
- `bddk_downloader.py`: Elde edilen bu meta verileri okuyan ana "Engine"dir. Tüm URL'lere asenkron istek atarak ekleri indirir.

## Karşılaşılan Zorluklar ve Geliştirilen Akıllı Çözümler

### 1. `mevzuat.gov.tr` Linklerinin Ayrıştırılması
Mevzuat belgelerinin bir kısmı BDDK sunucularında değil, Mevzuat Bilgi Sistemi (`mevzuat.gov.tr`) üzerinde tutulmaktaydı. Bu URL'lere gidildiğinde doğrudan bir PDF yerine karmaşık bir HTML sayfası dönüyordu.
**Çözüm:** İçerikteki `MevzuatNo`, `MevzuatTur` vb. Query String (URL parametreleri) özel bir parser ile söküldü ve sistemin arka planda kullandığı resmi `/File/GeneratePdf` uç noktasına (endpoint) yönlendirilerek **natively generated (orijinal)** PDF'ler sızdırıldı.

### 2. Magic Byte Tabanlı Dosya Tespiti
Birçok BDDK indirme linki (Örn: `/Mevzuat/DokumanGetir/955`) sonu `.pdf` veya `.doc` uzantısı ile bitmediği için standart ayıklayıcılar hata veriyordu.
**Çözüm:** Dosyanın uzantısından bağımsız olarak, indirilen binary byte dizisinin ilk 4 karakterine (`%PDF`) bakılarak (Magic Byte Checking) belgenin PDF olup olmadığı anlaşıldı ve `PyPDF2` ile `tr_content` (Türkçe okunabilir metin) %100 başarıyla ayırt edildi.

### 3. Soft-404 ve Gizli iframe Algılaması
İndirilen bazı sahte PDF linkleri aslında "Sayfa Bulunamadı" tarzında bir HTML içeriği (Soft-404) döndürüyordu veya içerik bir `<iframe src="...">` etiketi altına gizlenmişti.
**Çözüm:** Downloader içerisine bir Fallback sistemi yazılarak indirilen verinin `<html` ile başlayıp başlamadığı kontrol edildi. Html dönüyorsa saf metin (BeautifulSoup ile stripped text) alınarak veritabanının boş kalması engellendi.

## İstatistikler ve Çıktı

Tüm işlemler **Python `aiohttp`** ve `asyncio.Semaphore(10)` yapıları kullanılarak makineyi/yükü yormayacak şekilde asenkron gerçekleştirilmiştir.

- **Duyurular:** 7 Kategori, 1.116 döküman. Başarı Oranı: **%100**
- **Mevzuatlar:** 9 Kategori, 1.102 döküman. Başarı Oranı: **%99.7** (1.099 Döküman başarılı, 3 adet BDDK tarafında gerçekte de silik/açılmayan dosya)

### Örnek Çıktı Formatı (`bddk_mevzuat_icerik/.../ab528002....json`)

```json
{
  "documentId": "ab5280029db4a4290f2f7681f8fd82ef",
  "itemType": {
    "name": "BDDKMEVZUAT",
    "description": "BDDK Mevzuati"
  },
  "birimId": 50,
  "birimAdi": "Bankacılık Kanununa İlişkin Düzenlemeler",
  "baslik": "Bankaların Net İstikrarlı Fonlama Oranı Hesaplamasına İlişkin Yönetmelik",
  "dosyaTuru": "pdf",
  "base64_content": "JVBERi0xLjQN... (Gerçek doküman bitleri)",
  "tr_content": "BANKALARIN NET İSTİKRARLI FONLAMA ORANI HESAPLAMASINA İLİŞKİN YÖNETMELİK... (Düz metin)"
}
```

Bu yapı sayesinde elde edilen veriler `base64_content` (ham belge, OCR veya görselleştirme için) ve `tr_content` (Metin aramaları, NLP, ya da LLM için) olarak istenilen tüm büyük veri sistemlerine entegre edilecek düzeye getirilmiştir.
