import random
import logging
import random
import logging
from collections import defaultdict
from twisted.internet.error import TimeoutError, DNSLookupError
from scrapy.exceptions import NotConfigured
import base64



class RandomUserAgentMiddleware:
    def __init__(self, settings):
        self.user_agents = settings.get('USER_AGENTS_LIST', [])

    @classmethod
    def from_crawler(cls, crawler):
        settings = crawler.settings
        middleware = cls(settings)
        return middleware

    def process_request(self, request, spider):
        if not self.user_agents:
            raise ValueError("User-Agent list is empty")
        user_agent = random.choice(self.user_agents)
        request.headers['User-Agent'] = user_agent
        logging.info(f"[Middleware] Using User-Agent: {user_agent}")

# class ProxyMiddleware:
#     def __init__(self, settings):
#         # Initialize proxy pool and error count tracking
#         self.proxy_pool = settings.get('PROXIES', [])
#         if not self.proxy_pool:
#             raise NotConfigured("No proxies configured. Please add PROXIES setting.")

#         self.use_random_mode = True  # Start with random mode
#         self.random_limit = int(0.75 * len(self.proxy_pool))
#         self.request_count = 0  # Initialize request count
#         self.proxy_index = 0  # For round-robin tracking
#         self.proxy_error_count = defaultdict(int)  # To track proxy failures

#         # Proxy failure threshold before removal
#         self.failure_threshold = 5

#         # Proxy authentication credentials
#         self.proxy_username = '66622'
#         self.proxy_password = 'KUTZdUP5F'
#         userpass = f'{self.proxy_username}:{self.proxy_password}'
#         self.auth_header = 'Basic ' + base64.b64encode(userpass.encode()).decode('utf-8')

#     @classmethod
#     def from_crawler(cls, crawler):
#         settings = crawler.settings
#         return cls(settings)

#     # def process_request(self, request, spider):
#     #     if not self.proxy_pool:
#     #         spider.logger.error("[Middleware] Proxy pool is empty.")
#     #         return

#     #     if self.request_count >= self.random_limit:
#     #         self.use_random_mode = not self.use_random_mode
#     #         self.request_count = 0

#     #     if self.use_random_mode:
#     #         proxy = random.choice(self.proxy_pool)
#     #     else:
#     #         proxy = self.proxy_pool[self.proxy_index]
#     #         self.proxy_index = (self.proxy_index + 1) % len(self.proxy_pool)

#     #     protocol = 'https://' if request.url.startswith('https://') else 'http://'
#     #     proxy_url = f'{protocol}{proxy}'
#     #     request.meta['proxy'] = proxy_url
#     #     request.headers['Proxy-Authorization'] = self.auth_header

#     #     spider.logger.info(f"Using proxy: {proxy_url} | Random mode: {self.use_random_mode}")
#     #     self.request_count += 1

#     def process_request(self, request, spider):
#         if not self.proxy_pool:
#             spider.logger.error("[Middleware] Proxy pool is empty.")
#             return

#         if self.request_count >= self.random_limit:
#             self.use_random_mode = not self.use_random_mode
#             self.request_count = 0

#         if self.use_random_mode:
#             proxy = random.choice(self.proxy_pool)
#         else:
#             proxy = self.proxy_pool[self.proxy_index]
#             self.proxy_index = (self.proxy_index + 1) % len(self.proxy_pool)

#         # 👇 Don't double-prefix scheme
#         if proxy.startswith("http://") or proxy.startswith("https://"):
#             proxy_url = proxy
#         else:
#             protocol = 'https://' if request.url.startswith('https://') else 'http://'
#             proxy_url = f"{protocol}{proxy}"

#         request.meta['proxy'] = proxy_url
#         request.headers['Proxy-Authorization'] = self.auth_header

#         spider.logger.info(f"Using proxy: {proxy_url} | Random mode: {self.use_random_mode}")
#         self.request_count += 1

        
#     def process_exception(self, request, exception, spider):
#         proxy = request.meta.get('proxy')
#         if proxy:
#             proxy_key = proxy.split('://')[-1]
#             self.proxy_error_count[proxy_key] += 1

#             if self.proxy_error_count[proxy_key] >= self.failure_threshold:
#                 self.remove_proxy(proxy_key, spider)

#             spider.logger.error(f"[Middleware] Proxy {proxy_key} failed for {request.url}: {exception}")

#         if isinstance(exception, (TimeoutError, DNSLookupError)):
#             return self.retry_request(request, spider)

#     def remove_proxy(self, proxy_key, spider):
#         self.proxy_pool = [p for p in self.proxy_pool if p != proxy_key]
#         spider.logger.warning(f"[Middleware] Proxy {proxy_key} removed due to failures.")

#         if not self.proxy_pool:
#             raise NotConfigured("Proxy pool is empty after removing failed proxies.")

#     def retry_request(self, request, spider):
#         retry_times = request.meta.get('retry_times', 0)
#         max_retries = spider.settings.get('RETRY_TIMES', 3)

#         if retry_times < max_retries:
#             request.meta['retry_times'] = retry_times + 1
#             spider.logger.info(f"[Middleware] Retrying {request.url} (retry {retry_times + 1}/{max_retries})")
#             return request

#         spider.logger.error(f"[Middleware] Max retries exceeded for {request.url}")
#         return None

class ProxyMiddleware:
    def __init__(self, settings):
        # 🔹 Get raw PROXIES string from settings
        raw = settings.get('PROXIES', '') or ''

        # 🔹 Turn it into a clean Python list
        proxy_candidates = [
            p.strip()
            for p in raw.replace('\n', ',').split(',')
            if p.strip()
        ]

        self.proxy_pool = proxy_candidates

        if not self.proxy_pool:
            raise NotConfigured("No proxies configured. Please add PROXIES setting.")

        self.use_random_mode = True
        self.random_limit = int(0.75 * len(self.proxy_pool))
        self.request_count = 0
        self.proxy_index = 0
        self.proxy_error_count = defaultdict(int)
        self.failure_threshold = 5

        # Your PROXIES already have user:pass in URL,
        # so we can disable separate Proxy-Authorization header.
        self.auth_header = None

        logging.getLogger(__name__).info(
            f"[ProxyMiddleware] Initialized with {len(self.proxy_pool)} proxies."
        )

    @classmethod
    def from_crawler(cls, crawler):
        settings = crawler.settings
        return cls(settings)

    def process_request(self, request, spider):
        if not self.proxy_pool:
            spider.logger.error("[Middleware] Proxy pool is empty.")
            return

        # Switch between random + round-robin every N requests
        if self.request_count >= self.random_limit:
            self.use_random_mode = not self.use_random_mode
            self.request_count = 0

        if self.use_random_mode:
            proxy = random.choice(self.proxy_pool)
        else:
            proxy = self.proxy_pool[self.proxy_index]
            self.proxy_index = (self.proxy_index + 1) % len(self.proxy_pool)

        # PROXIES already include protocol (http://)
        proxy_url = proxy

        request.meta['proxy'] = proxy_url

        if self.auth_header:
            request.headers['Proxy-Authorization'] = self.auth_header

        spider.logger.info(
            f"Using proxy: {proxy_url} | Random mode: {self.use_random_mode}"
        )
        self.request_count += 1

    def process_exception(self, request, exception, spider):
        proxy = request.meta.get('proxy')
        if proxy:
            proxy_key = proxy.split('://')[-1]
            self.proxy_error_count[proxy_key] += 1

            if self.proxy_error_count[proxy_key] >= self.failure_threshold:
                self.remove_proxy(proxy_key, spider)

            spider.logger.error(
                f"[Middleware] Proxy {proxy_key} failed for {request.url}: {exception}"
            )

        if isinstance(exception, (TimeoutError, DNSLookupError)):
            return self.retry_request(request, spider)

    def remove_proxy(self, proxy_key, spider):
        self.proxy_pool = [p for p in self.proxy_pool if proxy_key not in p]
        spider.logger.warning(
            f"[Middleware] Proxy {proxy_key} removed due to failures."
        )

        if not self.proxy_pool:
            raise NotConfigured("Proxy pool is empty after removing failed proxies.")

    def retry_request(self, request, spider):
        retry_times = request.meta.get('retry_times', 0)
        max_retries = spider.settings.get('RETRY_TIMES', 3)

        if retry_times < max_retries:
            request.meta['retry_times'] = retry_times + 1
            spider.logger.info(
                f"[Middleware] Retrying {request.url} "
                f"(retry {retry_times + 1}/{max_retries})"
            )
            return request

        spider.logger.error(
            f"[Middleware] Max retries exceeded for {request.url}"
        )
        return None    
 