"""
BDDK Icerik Indirme ve Donusturme - Ana Giris Noktasi

Kullanim:
    python bddk_download_main.py             # Tum duyurular + mevzuatlar
    python bddk_download_main.py --duyuru    # Sadece duyurular
    python bddk_download_main.py --mevzuat   # Sadece mevzuatlar
"""
import sys
from bddk_downloader import run
from utils import get_logger

logger = get_logger("bddk_download_main")


def main():
    try:
        args = sys.argv[1:]

        sadece_duyuru = "--duyuru" in args
        sadece_mevzuat = "--mevzuat" in args

        result = run(
            sadece_duyuru=sadece_duyuru,
            sadece_mevzuat=sadece_mevzuat
        )

        return result

    except OSError as e:
        logger.error(f"Dosya sistemi hatasi: {e}")
        raise
    except Exception as e:
        logger.exception(f"Hata: {e}")
        raise


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("Iptal edildi.")
        sys.exit(0)
    except Exception as e:
        logger.exception(f"Beklenmeyen hata: {e}")
        sys.exit(1)
