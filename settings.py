# Basic settings
BOT_NAME = "gsmarenaScraper"

SPIDER_MODULES = ["gsmarenaScraper.spiders"]
NEWSPIDER_MODULE = "gsmarenaScraper.spiders"

# Delay and throttling settings
DOWNLOAD_DELAY = 10  # Base delay between requests (in seconds)
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 10  # Initial delay before auto-throttle kicks in
AUTOTHROTTLE_MAX_DELAY = 60  # Maximum delay if the server is slow
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0  # Target concurrency level


# Retry settings
RETRY_TIMES = 3  # Number of times to retry a failed request, default is 2
RETRY_ENABLED = True  # Ensures retries are enabled

# CONCURRENT_REQUESTS = 1

# DOWNLOADER_MIDDLEWARES setup
DOWNLOADER_MIDDLEWARES = {
    'gsmarenaScraper.middlewares.RandomUserAgentMiddleware': 400,
    'gsmarenaScraper.middlewares.ProxyMiddleware': 410,  # Ensure the priority is set appropriately
    'scrapy.downloadermiddlewares.useragent.UserAgentMiddleware': None,  # Disable default UserAgentMiddleware
    'scrapy.downloadermiddlewares.retry.RetryMiddleware': 550,  # keep Scrapy's retry

}

# User-Agent rotation
USER_AGENTS_LIST = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0.3 Safari/605.1.15',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Firefox/90.0',
    'Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:89.0) Gecko/20100101 Firefox/89.0',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:88.0) Gecko/20100101 Firefox/88.0',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 11_2_3) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0.3 Safari/605.1.15',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Edge/91.0.864.48',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_6) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/84.0.4147.135 Safari/537.36',
    'Mozilla/5.0 (Windows NT 6.1; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; WOW64; rv:91.0) Gecko/20100101 Firefox/91.0'
]

# Proxy rotation
PROXIES = """
http://66622:KUTZdUP5F@192.126.176.227:8800,
http://66622:KUTZdUP5F@108.62.70.11:8800,
http://66622:KUTZdUP5F@173.208.39.54:8800,
http://66622:KUTZdUP5F@108.62.70.176:8800,
http://66622:KUTZdUP5F@173.234.181.211:8800,
http://66622:KUTZdUP5F@173.208.39.148:8800,
http://66622:KUTZdUP5F@108.62.70.238:8800,
http://66622:KUTZdUP5F@173.208.39.207:8800,
http://66622:KUTZdUP5F@108.62.70.127:8800,
http://66622:KUTZdUP5F@108.62.70.245:8800,
http://66622:KUTZdUP5F@173.208.39.248:8800,
http://66622:KUTZdUP5F@108.62.70.84:8800,
http://66622:KUTZdUP5F@173.234.226.71:8800,
http://66622:KUTZdUP5F@108.62.70.79:8800,
http://66622:KUTZdUP5F@173.208.39.176:8800,
http://66622:KUTZdUP5F@192.126.181.7:8800,
http://66622:KUTZdUP5F@173.234.181.169:8800,
http://66622:KUTZdUP5F@173.208.39.130:8800,
http://66622:KUTZdUP5F@173.234.181.6:8800,
http://66622:KUTZdUP5F@170.130.67.55:8800,
http://66622:KUTZdUP5F@173.234.181.181:8800,
http://66622:KUTZdUP5F@173.234.181.129:8800,
http://66622:KUTZdUP5F@173.208.39.178:8800,
http://66622:KUTZdUP5F@192.126.181.156:8800,
http://66622:KUTZdUP5F@192.126.181.4:8800,
http://66622:KUTZdUP5F@192.126.176.202:8800,
http://66622:KUTZdUP5F@108.62.70.183:8800,
http://66622:KUTZdUP5F@173.234.181.179:8800,
http://66622:KUTZdUP5F@173.208.39.91:8800,
http://66622:KUTZdUP5F@173.208.39.106:8800,
http://66622:KUTZdUP5F@192.126.181.60:8800,
http://66622:KUTZdUP5F@173.208.39.22:8800,
http://66622:KUTZdUP5F@108.62.70.197:8800,
http://66622:KUTZdUP5F@173.208.39.82:8800,
http://66622:KUTZdUP5F@192.126.181.38:8800,
http://66622:KUTZdUP5F@108.62.70.61:8800,
http://66622:KUTZdUP5F@173.232.7.193:8800,
http://66622:KUTZdUP5F@173.208.39.180:8800,
http://66622:KUTZdUP5F@192.126.176.138:8800,
http://66622:KUTZdUP5F@170.130.67.89:8800,
http://66622:KUTZdUP5F@50.2.15.237:8800,
http://66622:KUTZdUP5F@108.62.70.171:8800,
http://66622:KUTZdUP5F@170.130.67.241:8800,
http://66622:KUTZdUP5F@192.126.176.198:8800,
http://66622:KUTZdUP5F@23.19.32.33:8800,
http://66622:KUTZdUP5F@173.234.226.69:8800,
http://66622:KUTZdUP5F@173.208.39.110:8800,
http://66622:KUTZdUP5F@108.62.70.75:8800,
http://66622:KUTZdUP5F@192.126.176.228:8800,
http://66622:KUTZdUP5F@173.208.39.5:8800,
"""

# Request Fingerprinting (for identifying requests)
REQUEST_FINGERPRINTER_IMPLEMENTATION = "2.7"

# Twisted Reactor (for async processing)
TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"

# Feed export encoding
FEED_EXPORT_ENCODING = "utf-8"

# Logging Configuration
LOG_LEVEL = 'DEBUG'
LOG_ENABLED = True
LOG_LEVEL = 'INFO'  # Change to 'DEBUG' for more detailed logs
LOG_FORMAT = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'


