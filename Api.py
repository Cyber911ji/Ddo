import os
import sys
import time
import uuid
import json
import random
import asyncio
import logging
import socket
import ssl
import sqlite3
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import uvicorn
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import JSONResponse
from patchright.async_api import async_playwright
from camoufox.async_api import AsyncCamoufox

# ------------------------------------------------------------------------------
# Logging
# ------------------------------------------------------------------------------
COLORS = {
    'MAGENTA': '\033[35m',
    'BLUE': '\033[34m',
    'GREEN': '\033[32m',
    'YELLOW': '\033[33m',
    'RED': '\033[31m',
    'RESET': '\033[0m',
}

class CustomLogger(logging.Logger):
    @staticmethod
    def format_message(level, color, message):
        timestamp = time.strftime('%H:%M:%S')
        return f"[{timestamp}] [{COLORS.get(color)}{level}{COLORS.get('RESET')}] -> {message}"

    def debug(self, message, *args, **kwargs):
        super().debug(self.format_message('DEBUG', 'MAGENTA', message), *args, **kwargs)
    def info(self, message, *args, **kwargs):
        super().info(self.format_message('INFO', 'BLUE', message), *args, **kwargs)
    def success(self, message, *args, **kwargs):
        super().info(self.format_message('SUCCESS', 'GREEN', message), *args, **kwargs)
    def warning(self, message, *args, **kwargs):
        super().warning(self.format_message('WARNING', 'YELLOW', message), *args, **kwargs)
    def error(self, message, *args, **kwargs):
        super().error(self.format_message('ERROR', 'RED', message), *args, **kwargs)

logging.setLoggerClass(CustomLogger)
logger = logging.getLogger("DorkAPI")
logger.setLevel(logging.DEBUG)
handler = logging.StreamHandler(sys.stdout)
logger.addHandler(handler)

# ------------------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------------------
PAYMENT_GATEWAYS = [
    "paypal", "stripe", "square", "braintree", "authorize.net", "worldpay",
    "adyen", "klarna", "afterpay", "clearpay", "sezzle", "gocardless", "paysafe",
    "sagepay", "opayo", "globalpay", "checkout", "recurly", "chargebee", "paddle",
    "fastspring", "gumroad", "shopify payments", "woocommerce payments", "easy digital downloads",
    "memberpress", "learnworlds", "teachable", "thinkific", "podia", "kajabi"
]
FRONTEND_FRAMEWORKS = [
    "react", "angular", "vue", "svelte", "next", "nuxt", "gatsby", "ember", "backbone", "aurelia",
    "lit", "solid", "qwik", "preact"
]
BACKEND_FRAMEWORKS = [
    "django", "flask", "laravel", "symfony", "rails", "express", "nest", "spring", "asp.net",
    "fastapi", "node", "php", "go", "gin", "echo", "beego", "revel", "play", "grails", "micronaut",
    "quarkus", "vert.x"
]
DESIGN_LIBRARIES = [
    "bootstrap", "tailwind", "bulma", "foundation", "materialize", "semantic-ui", "uikit", "pure",
    "skeleton", "milligram", "spectre", "picnic", "cirrus", "mini.css"
]

# ------------------------------------------------------------------------------
# Database
# ------------------------------------------------------------------------------
DB_FILE = "dork_results.db"

def init_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS urls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE,
            domain TEXT,
            timestamp TEXT,
            dork TEXT,
            status_code INTEGER,
            is_alive BOOLEAN,
            ssl BOOLEAN,
            cloudflare BOOLEAN,
            captcha BOOLEAN,
            gateways TEXT,
            graphql BOOLEAN,
            language TEXT,
            front_end TEXT,
            back_end TEXT,
            design TEXT
        )
    ''')
    conn.commit()
    conn.close()

init_db()

def save_to_db(url, dork, details):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    domain = urlparse(url).netloc
    cursor.execute('''
        INSERT OR REPLACE INTO urls (
            url, domain, timestamp, dork, status_code, is_alive,
            ssl, cloudflare, captcha, gateways, graphql, language,
            front_end, back_end, design
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        url, domain, datetime.now().isoformat(), dork,
        details.get('status_code', 0),
        details.get('status_code') == 200,
        details.get('ssl', False),
        details.get('cloudflare', False),
        details.get('captcha', False),
        json.dumps(details.get('gateways', [])),
        details.get('graphql', False),
        details.get('language', ''),
        json.dumps(details.get('front_end', [])),
        json.dumps(details.get('back_end', [])),
        json.dumps(details.get('design', []))
    ))
    conn.commit()
    conn.close()

# ------------------------------------------------------------------------------
# Turnstile Solver (integrated)
# ------------------------------------------------------------------------------
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Turnstile Solver</title>
    <script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async></script>
</head>
<body>
    <div class="cf-turnstile" style="background: white;" data-sitekey="{sitekey}" {action} {cdata}></div>
</body>
</html>
"""

async def solve_turnstile(page, sitekey, action=None, cdata=None, timeout=30):
    """Inject turnstile widget and wait for token."""
    action_attr = f'data-action="{action}"' if action else ''
    cdata_attr = f'data-cdata="{cdata}"' if cdata else ''
    html = HTML_TEMPLATE.format(sitekey=sitekey, action=action_attr, cdata=cdata_attr)
    await page.set_content(html)
    start = time.time()
    while time.time() - start < timeout:
        token = await page.get_attribute("[name=cf-turnstile-response]", "value")
        if token:
            return token
        await asyncio.sleep(0.5)
    return None

# ------------------------------------------------------------------------------
# Google Search with Turnstile bypass
# ------------------------------------------------------------------------------
async def google_search_async(query, max_pages=5, max_results=300, headless=True, browser_type="chromium"):
    results = []
    page = 1
    playwright = None
    browser = None
    context = None
    try:
        playwright = await async_playwright().start()
        if browser_type == "camoufox":
            camoufox = AsyncCamoufox(headless=headless)
            browser = await camoufox.start()
        else:
            browser = await playwright.chromium.launch(
                channel=browser_type,
                headless=headless,
                args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = await context.new_page()

        # Go to Google
        await page.goto("https://www.google.com")
        await page.wait_for_selector("textarea[name='q']", timeout=10000)

        # Accept cookies if present
        try:
            await page.click("button:has-text('Accept all')", timeout=3000)
        except:
            pass

        # Enter query
        await page.fill("textarea[name='q']", query)
        await page.press("textarea[name='q']", "Enter")
        await page.wait_for_selector("div#search", timeout=15000)

        while page <= max_pages and len(results) < max_results:
            # Check for Turnstile
            if await page.locator("iframe[src*='turnstile']").count() > 0:
                # Extract sitekey
                sitekey = await page.get_attribute("div.cf-turnstile", "data-sitekey")
                if sitekey:
                    logger.info("Turnstile detected, solving...")
                    token = await solve_turnstile(page, sitekey)
                    if token:
                        # Submit the token (maybe need to click submit)
                        # Usually the token is automatically submitted, but we may need to wait
                        await page.wait_for_selector("div#search", timeout=10000)
                    else:
                        logger.warning("Turnstile solving failed")
                        break

            # Extract links
            links = await page.eval_on_selector_all("a[href^='http']", "els => els.map(a => a.href)")
            for href in links:
                if (href and href.startswith("http") and
                    not any(x in href for x in ['google.com', 'youtube.com', 'support.google', 'accounts.google', 'gstatic.com'])):
                    if href not in results:
                        results.append(href)
                        if len(results) >= max_results:
                            break

            if len(results) >= max_results:
                break

            # Next page
            next_btn = await page.query_selector("a:has-text('Next')")
            if next_btn:
                await next_btn.click()
                await page.wait_for_selector("div#search", timeout=10000)
                page += 1
            else:
                break

    except Exception as e:
        logger.error(f"Search error: {e}")
    finally:
        if context:
            await context.close()
        if browser:
            await browser.close()
        if playwright:
            await playwright.stop()

    return results[:max_results]

# ------------------------------------------------------------------------------
# Site analysis (same as before but async)
# ------------------------------------------------------------------------------
def check_site_details_sync(url):
    details = {
        "url": url,
        "dns": "",
        "ssl": False,
        "status_code": 0,
        "cloudflare": False,
        "captcha": False,
        "gateways": [],
        "graphql": False,
        "language": "",
        "front_end": [],
        "back_end": [],
        "design": []
    }
    domain = urlparse(url).netloc
    if domain:
        try:
            ip = socket.gethostbyname(domain)
            details["dns"] = ip
        except:
            pass

    try:
        response = requests.get(url, timeout=5, allow_redirects=True, verify=False)
        details["status_code"] = response.status_code
        if response.status_code == 200:
            text = response.text.lower()
            for gw in PAYMENT_GATEWAYS:
                if gw in text:
                    details["gateways"].append(gw)
            if "graphql" in text or "/graphql" in text:
                details["graphql"] = True
            if "cloudflare" in text or "cf-ray" in response.headers:
                details["cloudflare"] = True
            if "captcha" in text or "recaptcha" in text:
                details["captcha"] = True
            for fw in FRONTEND_FRAMEWORKS:
                if fw in text:
                    details["front_end"].append(fw)
            for bw in BACKEND_FRAMEWORKS:
                if bw in text:
                    details["back_end"].append(bw)
            for dl in DESIGN_LIBRARIES:
                if dl in text:
                    details["design"].append(dl)
    except:
        pass

    try:
        context = ssl.create_default_context()
        with socket.create_connection((domain, 443), timeout=5) as sock:
            with context.wrap_socket(sock, server_hostname=domain) as ssock:
                details["ssl"] = True if ssock.version() else False
    except:
        details["ssl"] = False

    return details

# ------------------------------------------------------------------------------
# FastAPI App
# ------------------------------------------------------------------------------
app = FastAPI(title="Advanced Google Dork API", description="With Turnstile bypass, tech stack detection, and DB storage")

@app.get("/")
async def root():
    return {"message": "Advanced Dork API is running. Use /search?q=query&count=100&pages=5"}

@app.get("/search")
async def search(
    q: str = Query(..., description="Google dork query"),
    count: int = Query(100, description="Max URLs (max 500)"),
    pages: int = Query(5, description="Max pages to scrape (max 20)"),
    headless: bool = Query(True, description="Run browser headless"),
    browser: str = Query("chromium", description="chromium, chrome, msedge, camoufox")
):
    if count > 500:
        count = 500
    if pages > 20:
        pages = 20
    if count < 1 or pages < 1:
        raise HTTPException(status_code=400, detail="count and pages must be >= 1")

    try:
        logger.info(f"Searching: {q}, count={count}, pages={pages}")
        urls = await google_search_async(q, max_pages=pages, max_results=count, headless=headless, browser_type=browser)
        if not urls:
            return JSONResponse(content={"error": "No results found or blocked."}, status_code=404)

        # Analyze each URL concurrently
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = {executor.submit(check_site_details_sync, url): url for url in urls}
            results = []
            for future in futures:
                try:
                    details = future.result(timeout=15)
                    # Save to DB
                    save_to_db(details["url"], q, details)
                    results.append(details)
                except Exception as e:
                    logger.error(f"Error analyzing {futures[future]}: {e}")

        return {
            "query": q,
            "total_found": len(results),
            "results": results
        }
    except Exception as e:
        logger.error(f"Search error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
