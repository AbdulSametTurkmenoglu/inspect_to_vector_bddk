"""
BDDK Mevzuat Scraper - Ana Giris Noktasi

Kullanim:
    python mevzuat_main.py
"""
import sys
from mevzuat_scraper import run_mevzuat_scraper
from utils import get_logger

logger = get_logger("mevzuat_main")


def main():
    try:
        result = run_mevzuat_scraper()
        return result
    except OSError as e:
        logger.error(f"Dosya sistemi hatasi: {e}")
        raise
    except Exception as e:
        logger.exception(f"Mevzuat scraper calistirilirken hata olustu: {e}")
        raise


def run():
    """Entry point."""
    try:
        return main()
    except KeyboardInterrupt:
        logger.info("Islem kullanici tarafindan iptal edildi.")
        sys.exit(0)
    except Exception as e:
        logger.exception(f"Beklenmeyen hata: {e}")
        sys.exit(1)


if __name__ == "__main__":
    run()
