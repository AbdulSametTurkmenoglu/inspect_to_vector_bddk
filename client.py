"""
BDDK Scraper - Asenkron HTTP Client Modülü

aiohttp ile connection pooling, retry, exponential backoff destekli async HTTP client.
BDDK sitesi HTML döndürdüğü için GET request'leri kullanır.
"""
import aiohttp
import asyncio
import time
import random
import logging
from config import (
    HEADERS, TIMEOUT, MAX_RETRY, BEKLEME_SURESI, SCRAPER_CONCURRENCY, CONNECT_TIMEOUT
)
from utils import get_logger

# aiohttp uyarılarını sustur
logging.getLogger("aiohttp").setLevel(logging.WARNING)

logger = get_logger("bddk_client")


class ApiClientError(Exception):
    """API istemcisi için özel hata sınıfı."""
    pass


class AsyncApiClient:
    """
    Asenkron HTTP client (aiohttp).

    Özellikler:
    - Connection pooling
    - Akıllı retry ve backoff
    - Hata yönetimi
    - Semaphore ile concurrency limiti
    - GET request desteği (HTML sayfalar için)
    """

    def __init__(self, max_concurrent=SCRAPER_CONCURRENCY):
        self.session = None
        self.semaphore = None
        self.max_concurrent = max_concurrent
        self.connector = None

    async def __aenter__(self):
        await self.create_session()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
        return False

    async def create_session(self):
        """Session oluşturur."""
        if self.session is None:
            try:
                self.connector = aiohttp.TCPConnector(
                    limit=self.max_concurrent + 5,
                    limit_per_host=self.max_concurrent + 5,
                    ttl_dns_cache=300,
                    enable_cleanup_closed=True,
                    keepalive_timeout=30,
                    ssl=False  # SSL doğrulama sorunları için
                )

                timeout = aiohttp.ClientTimeout(
                    total=TIMEOUT,
                    connect=CONNECT_TIMEOUT,
                    sock_read=TIMEOUT,
                    sock_connect=CONNECT_TIMEOUT
                )

                self.session = aiohttp.ClientSession(
                    connector=self.connector,
                    headers=HEADERS,
                    timeout=timeout
                )

                self.semaphore = asyncio.Semaphore(self.max_concurrent)

                logger.debug(f"Async session oluşturuldu (max_concurrent={self.max_concurrent})")
            except Exception as e:
                logger.error(f"Session oluşturulurken hata: {e}")
                raise ApiClientError(f"Session başlatılamadı: {e}")

    async def close(self):
        """Session'ı güvenli şekilde kapatır."""
        try:
            if self.session:
                await self.session.close()
                self.session = None
            if self.connector:
                await self.connector.close()
                self.connector = None
            logger.debug("Async session kapatıldı")
        except Exception as e:
            logger.warning(f"Session kapatılırken hata: {e}")

    def _calculate_backoff(self, deneme):
        """Exponential backoff - jitter ile."""
        base_wait = min(BEKLEME_SURESI * (2 ** deneme), 30)
        jitter = base_wait * (0.5 + random.random())
        return jitter

    async def get(self, url, retries=MAX_RETRY):
        """
        GET request gönderir (async).

        Args:
            url: İstek adresi
            retries: Maksimum deneme sayısı

        Returns:
            str (HTML content) veya None
        """
        if not url:
            return None

        if self.session is None:
            await self.create_session()

        async with self.semaphore:
            last_error = None

            for deneme in range(retries):
                try:
                    async with self.session.get(url) as response:
                        # Başarılı
                        if response.status == 200:
                            try:
                                text = await response.text(encoding='utf-8')
                                return text
                            except UnicodeDecodeError:
                                text = await response.text(encoding='latin-1')
                                return text
                            except Exception as e:
                                logger.error(f"Response okuma hatası: {e}")
                                return None

                        # Rate limiting
                        elif response.status == 429:
                            retry_after = response.headers.get('Retry-After', None)
                            if retry_after:
                                wait_time = float(retry_after)
                            else:
                                wait_time = self._calculate_backoff(deneme) * 3
                            logger.warning(f"Rate limit - {wait_time:.1f}s bekleniyor (Deneme {deneme + 1}/{retries})")
                            await asyncio.sleep(wait_time)

                        # Server hataları - retry yap
                        elif response.status >= 500:
                            wait_time = self._calculate_backoff(deneme)
                            logger.warning(f"Sunucu hatası {response.status} - {wait_time:.1f}s bekleniyor (Deneme {deneme + 1}/{retries})")
                            await asyncio.sleep(wait_time)

                        # Client hataları - retry yapma
                        elif response.status >= 400:
                            logger.error(f"Client hatası {response.status}: {url}")
                            return None

                        else:
                            wait_time = self._calculate_backoff(deneme)
                            logger.warning(f"HTTP {response.status} - {wait_time:.1f}s bekleniyor")
                            await asyncio.sleep(wait_time)

                except aiohttp.ClientConnectorError as e:
                    last_error = e
                    logger.warning(f"Bağlantı hatası (Deneme {deneme + 1}/{retries})")
                    await asyncio.sleep(self._calculate_backoff(deneme))

                except asyncio.TimeoutError as e:
                    last_error = e
                    logger.warning(f"Timeout (Deneme {deneme + 1}/{retries})")
                    await asyncio.sleep(self._calculate_backoff(deneme))

                except aiohttp.ClientError as e:
                    last_error = e
                    logger.warning(f"Client hatası: {e} (Deneme {deneme + 1}/{retries})")
                    await asyncio.sleep(self._calculate_backoff(deneme))

                except Exception as e:
                    last_error = e
                    logger.exception(f"Beklenmeyen hata: {e}")
                    break

            logger.error(f"İstek başarısız ({retries} deneme): {url}")
            return None

    async def download(self, url, retries=MAX_RETRY):
        """
        Dosya indirmek için GET request (binary).

        Returns:
            tuple: (bytes_content, content_type, filename) veya (None, None, None)
        """
        if not url:
            return None, None, None

        if self.session is None:
            await self.create_session()

        async with self.semaphore:
            for deneme in range(retries):
                try:
                    async with self.session.get(url) as response:
                        if response.status == 200:
                            content = await response.read()
                            content_type = response.headers.get('Content-Type', '')

                            # Content-Disposition header'ından dosya adını al
                            disposition = response.headers.get('Content-Disposition', '')
                            filename = None
                            if 'filename=' in disposition:
                                parts = disposition.split('filename=')
                                if len(parts) > 1:
                                    filename = parts[1].strip('"').strip("'")

                            return content, content_type, filename

                        elif response.status >= 500:
                            wait_time = self._calculate_backoff(deneme)
                            logger.warning(f"Download sunucu hatası {response.status} (Deneme {deneme + 1}/{retries})")
                            await asyncio.sleep(wait_time)

                        else:
                            logger.error(f"Download hatası {response.status}: {url}")
                            return None, None, None

                except Exception as e:
                    logger.warning(f"Download hatası: {e} (Deneme {deneme + 1}/{retries})")
                    await asyncio.sleep(self._calculate_backoff(deneme))

            logger.error(f"Download başarısız ({retries} deneme): {url}")
            return None, None, None
