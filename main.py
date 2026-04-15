"""
BDDK Duyuru Scraper - Ana Giriş Noktası

Kullanım:
    python main.py              # Sadece duyuruları çek (metadata + içerik)
    python main.py --download   # Duyuruları çek + ek dosyaları indir
    python main.py --only-download  # Sadece ek dosyaları indir
"""
import sys
from scraper import run_scraper
from utils import get_logger

logger = get_logger("bddk_main")


def main():
    try:
        args = sys.argv[1:]

        if "--only-download" in args:
            # Sadece ek dosyaları indir
            from downloader import run_downloader
            logger.info("Sadece ek dosya indirme modu...")
            return run_downloader()

        # Duyuruları çek
        result = run_scraper()

        if "--download" in args:
            # Ek dosyaları da indir
            from downloader import run_downloader
            logger.info("\nEk dosyalar indiriliyor...")
            run_downloader()

        return result

    except OSError as e:
        logger.error(f"Dosya sistemi hatası: {e}")
        raise
    except Exception as e:
        logger.exception(f"Scraper çalıştırılırken hata oluştu: {e}")
        raise


def run():
    """Entry point."""
    try:
        return main()
    except KeyboardInterrupt:
        logger.info("İşlem kullanıcı tarafından iptal edildi.")
        sys.exit(0)
    except Exception as e:
        logger.exception(f"Beklenmeyen hata: {e}")
        sys.exit(1)


if __name__ == "__main__":
    run()
