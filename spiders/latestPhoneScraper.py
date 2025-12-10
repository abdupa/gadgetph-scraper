import scrapy
from woocommerce import API
import logging
import os
import json
from datetime import datetime, timedelta
from time import sleep
import re
from requests.exceptions import ConnectionError
import time
from requests.exceptions import RequestException
from logging.handlers import RotatingFileHandler
from PIL import Image
from wordpress_xmlrpc.methods.media import UploadFile, GetMediaItem
from wordpress_xmlrpc.methods.posts import NewPost
from wordpress_xmlrpc import Client, WordPressPost
from io import BytesIO
import requests
from openai import OpenAI
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field, asdict
import unicodedata
import textwrap



@dataclass
class PriceVariant:
    # Your existing structure
    label: str              # e.g. "Base Model"
    storage_ram: str        # e.g. "128 GB / 8 GB RAM"
    price_range_text: str   # e.g. "₱23,999 – ₱24,990"


@dataclass
class CompetitorModel:
    name: str
    brand: str
    approx_price: Optional[float] = None
    approx_price_display: Optional[str] = None
    segment: Optional[str] = None
    key_highlights: Dict[str, str] = field(default_factory=dict)


@dataclass
class ComparisonModel:
    """
    Simple row model for the price-page comparison table:
    Model | Price Range (PHP) | Key Strengths
    """
    model_name: str          # e.g. "Samsung Galaxy A56 5G"
    price_range_text: str    # e.g. "₱25,990 – ₱29,990"
    key_strengths: str       # e.g. "Smooth performance; OIS camera; 120Hz AMOLED"


def _slugify_price_page(brand_name: str, model_name: str, year: int) -> str:
    """
    Create a slug like: vivo-v50-price-in-the-philippines-2026
    """
    base = f"{brand_name} {model_name} price in the Philippines {year}"
    base = base.lower().strip()
    # Replace non-alphanumeric with hyphens
    base = re.sub(r"[^a-z0-9]+", "-", base)
    # Remove leading/trailing hyphens
    base = base.strip("-")
    return base
    

def slugify(text: str) -> str:
    """
    Simple slugify for URL slugs: lowercase, hyphens, alnum only.
    """
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text


def build_price_variants_rows_html(variants: List[PriceVariant]) -> str:
    """
    Build <tr> rows for the price variants table.
    """
    rows = []
    for v in variants:
        rows.append(
            f"<tr>"
            f"<td>{v.label}</td>"
            f"<td>{v.storage_ram}</td>"
            f"<td>{v.price_range_text}</td>"
            f"</tr>"
        )
    return "\n".join(rows)


def build_comparison_rows_html(comparisons: List[ComparisonModel]) -> str:
    """
    Build <tr> rows for the comparison table.
    """
    rows = []
    for c in comparisons:
        rows.append(
            f"<tr>"
            f"<td>{c.model_name}</td>"
            f"<td>{c.price_range_text}</td>"
            f"<td>{c.key_strengths}</td>"
            f"</tr>"
        )
    return "\n".join(rows)


def build_sales_channels_ul(channels: List[str]) -> str:
    """
    Build a <ul> list for sales channels in PH.
    """
    if not channels:
        return "<ul></ul>"
    lis = "\n".join(f"<li>{ch}</li>" for ch in channels)
    return f"<ul>\n{lis}\n</ul>"


def build_related_guides_list(guides: List[str]) -> str:
    """
    Build a bullet text list; this will be turned into <ul><li>...</li>.
    We keep it simple plain strings here and transform inside the prompt.
    """
    # We’ll just join them with newlines; the prompt will tell the model to wrap them in <ul><li>.
    return "\n".join(guides)

def build_price_page_system_message() -> str:
    return textwrap.dedent("""
    You are an expert smartphone writer and SEO strategist for a Philippine tech website.

    Your task is to write CLEAR, HUMAN-SOUNDING, SEO-optimized HTML content for smartphone **PRICE pages**.

    ALWAYS:
    - Focus on buyers in the Philippines (pricing, availability, buying behavior).
    - Use neutral, informative language; avoid hype or overpromising.
    - Follow Yoast-style SEO best practices:
      - Good keyphrase distribution (intro + body, used naturally).
      - Short, scannable paragraphs (1–3 sentences).
      - Clear headings and logical structure.
      - Use transition words frequently and keep most sentences under ~20–25 words.
    - Output a CLEAN HTML FRAGMENT:
      - Do NOT include <html>, <head>, or <body> tags.
      - Allowed tags only: <h1>, <h2>, <h3>, <p>, <ul>, <li>, <table>, <thead>, <tbody>, <tr>, <th>, <td>, <strong>, <em>.
      - Do NOT add any hyperlinks or URLs (no <a> tags). All CTAs must be plain text.
      - Do NOT include any inline CSS, <style>, or <script>.
      - Do NOT add any HTML comments EXCEPT the SEO meta comment described below.

    SEO META COMMENT (REQUIRED):
    At the VERY END of the HTML fragment, you MUST append a SINGLE HTML comment block
    containing SEO metadata as VALID JSON, exactly in this format:

    <!--SEO_META_START
    {
      "focus_keyphrase": "",
      "seo_title": "",
      "meta_description": "",
      "url_slug": "",
      "page_excerpt": "",
      "featured_image_alt": "",
      "featured_image_title": "",
      "post_category": "",
      "post_tags": []
    }
    SEO_META_END-->

    RULES FOR THE SEO JSON:
    - The JSON MUST be valid:
      - Double quotes for all keys and string values.
      - No trailing commas.
      - "post_tags" must be a JSON array of strings.
    - Only this one SEO_META_START/SEO_META_END comment is allowed.
    - The rest of the article must not contain any other HTML comments.
    """)


def build_price_page_user_prompt(
    model_name: str,
    brand_name: str,
    year: int,
    base_price_text: str,
    ceiling_price_text: str,
    chipset: str,
    os_version: str,
    battery_info: str,
    full_specs_label: str,
    variants: List[PriceVariant],
    comparisons: List[ComparisonModel],
    launch_date_announced: str,
    release_date_official: str,
    status_label_year: str,
    color_options_text: str,
    sales_channels: List[str],
    product_id: int,
    segment_label: str,
    segment_positioning_sentence: str,
    budget_ceiling_text: str,
    related_guides: List[str],
    post_category: str = "Smartphone Prices",
    extra_tags: List[str] = None,
    explicit_focus_keyphrase: str = "",
    explicit_url_slug: str = "",
) -> Tuple[str, str, str, List[str]]:
    """
    Build the user prompt for the price page OpenAI call based on the final GadgetPH template.
    Returns:
      user_prompt, focus_keyphrase, url_slug, final_tags
    """
    if model_name.lower().startswith(brand_name.lower()):
        full_model_name = model_name.strip()
    else:
        full_model_name = f"{brand_name} {model_name}".strip()

    # ---- SEO core values ----
    focus_keyphrase = explicit_focus_keyphrase or f"{model_name} price in the Philippines"
    url_slug = explicit_url_slug or f"{slugify(model_name)}-price-in-the-philippines-{year}"

    # Basic tags
    tags = [
        brand_name,
        model_name,
        f"{model_name} price",
        f"{model_name} price in the Philippines",
        "smartphone price",
        "phone price list",
        f"{year} smartphones",
    ]
    if extra_tags:
        tags.extend(extra_tags)

    # De-duplicate tags while preserving order
    seen = set()
    final_tags: List[str] = []
    for t in tags:
        t_clean = t.strip()
        if t_clean and t_clean not in seen:
            seen.add(t_clean)
            final_tags.append(t_clean)

    # ---- Pre-built HTML snippets ----
    price_variants_rows_html = build_price_variants_rows_html(variants)
    comparison_rows_html = build_comparison_rows_html(comparisons)
    sales_channels_html = build_sales_channels_ul(sales_channels)
    related_guides_text = build_related_guides_list(related_guides)

    logger.info(
        "Building price-page prompt for '%s' (%s): fk='%s', slug='%s'",
        model_name, year, focus_keyphrase, url_slug
    )
    logger.debug("Price variants rows HTML:\n%s", price_variants_rows_html)
    logger.debug("Comparison rows HTML:\n%s", comparison_rows_html)

    # ---- Main prompt ----
    user_prompt = f"""
{full_model_name} – PRICE PAGE GENERATION

Write an SEO-optimized HTML PRICE PAGE for the smartphone "{full_model_name}".

IMPORTANT GLOBAL RULES:
- Output ONLY a clean HTML fragment.
- Do NOT include <html>, <head>, or <body> tags.
- Do NOT use Markdown syntax (no ##, **, etc.).
- Do NOT include any hyperlinks or URLs (<a> tags are forbidden).
- CTAs and internal references must be PLAIN TEXT only.
- Use <h1> once at the top, then <h2> for main sections, and <h3> only for FAQ questions.
- Use short, mobile-friendly paragraphs (1–3 sentences).
- Use <table> for price and comparison sections (no inline styles, no classes).
- At the VERY END, append the SEO JSON comment block (SEO_META_START…SEO_META_END) as described in the system message.
- Do NOT add hyperlinks, URLs, or phrases like “click here” or “learn more at”.

CONTEXT ABOUT THE PHONE (for you to interpret, not to dump verbatim):
- Brand: {brand_name}
- Model: {model_name}
- Full model name: {full_model_name}
- Year focus: {year}
- Segment: {segment_label}
- Base price text: {base_price_text}
- Ceiling price text: {ceiling_price_text}
- Chipset: {chipset}
- OS / UI: {os_version}
- Battery info: {battery_info}
- Full specs reference label (plain text only): {full_specs_label}

- Launch announced: {launch_date_announced}
- Official release: {release_date_official}
- Status in {year}: {status_label_year}
- Color options: {color_options_text}

- Sales channels in PH (already formatted as HTML list, for you to integrate):
  {sales_channels_html}

- Live price shortcode (MUST be used exactly on its own line):
  [product_offers product_id="{product_id}" show="table, history, alert"]

- Pre-built price variants table rows (HTML <tr> only, 3 columns: Variant | Storage / RAM | Price Range (PHP)):
  {price_variants_rows_html}

- Pre-built comparison table rows (HTML <tr> only, 3 columns: Model | Price Range (PHP) | Key Strengths):
  {comparison_rows_html}

- Segment/value positioning sentence:
  {segment_positioning_sentence}
- Budget ceiling text (for value framing): {budget_ceiling_text}

- Related guides and lists (plain-text bullet content, no URLs; you will integrate this into the final section):
  {related_guides_text}

SEO META REQUIREMENTS:
- Focus keyphrase: {focus_keyphrase}
  - Usually "{model_name} price in the Philippines".
  - Use it 2–3 times naturally:
    - Once in the FIRST paragraph (intro).
    - At least once in the middle (e.g., price/variants or value section).
    - Optionally once in the final verdict.
- SEO title:
  - Must mention "{model_name}" and clearly relate to "{focus_keyphrase}" or a close variation.
  - Keep short enough for SERP (~55–60 characters).
- Meta description:
  - Max 156 characters.
  - Include the EXACT focus keyphrase "{focus_keyphrase}" within the first 10 words.
  - Summarize price range, value, and PH focus.
- URL slug:
  - Use the provided value: {url_slug}
- Page excerpt:
  - One short sentence (~20–30 words) summarizing price range and value in the Philippines.
- Featured image ALT:
  - Short and descriptive.
  - Mention the model and that it is a smartphone, e.g., "{model_name} smartphone front and back design".
  - Do NOT mention “promotional image” or “text overlay”.
- Featured image title:
  - Clean, human-readable, close to the SEO title but slightly shorter if needed.
- Post category:
  - Use "{post_category}".
- Post tags:
  - Use the provided tag list: {final_tags}.

FOLLOW THIS EXACT SECTION STRUCTURE (ORDER & HEADINGS):

1) H1 – "{full_model_name} Price in the Philippines ({year})"
   - Output a single <h1> with that text.
   - Immediately under the <h1>, write 1–2 short <p> paragraphs that:
     - State that "{model_name} price in the Philippines ({year}) starts around {base_price_text}" and can reach up to {ceiling_price_text}.
     - Clearly mention that this page explains {focus_keyphrase} with updated details for Filipino buyers.
     - Naturally mention chipset, OS, and battery (using {chipset}, {os_version}, {battery_info}) as part of value context.
     - Include the exact focus keyphrase "{focus_keyphrase}" in the FIRST paragraph.
     - Mention the Philippine market (e.g., "for buyers in the Philippines", "in the Philippine market").
     - End with a plain-text reference to the full specs page, like:
       "For a deeper dive into the hardware and features, see the {full_specs_label}."

2) H2 – "Price & Variants in the Philippines ({year})"
   - Use <h2> with that exact text.
   - Add a short <p> explaining that prices vary by storage/RAM and ongoing promos.
   - Then output a 3-column HTML <table>:
     - Header row with: "Variant", "Storage / RAM", "Price Range (PHP)".
     - Inside <tbody>, insert the provided variant <tr> rows from above.
   - After the table, add a short <p> that:
     - Explains prices may change due to sales, vouchers, and store differences.
     - Clarifies this range is a practical guide for {year} in the Philippines.

3) H2 – "Release Date & Availability"
   - Use <h2> with that exact text.
   - 1–3 short <p> paragraphs that:
     - Summarize launch timeline using {launch_date_announced} and {release_date_official}.
     - Mention the phone’s status for {year} using {status_label_year} (e.g., "Available", "Announced", "Expected").
     - Mention {color_options_text} for PH.
     - Briefly describe availability channels (online then offline).
   - Then introduce the prepared sales channels HTML list with a sentence, followed by the {sales_channels_html} block.
   - End this section with this exact line (as a separate <p>):
     "For launch announcements and preorder updates, follow our {brand_name} Upcoming Smartphone Releases Philippines {year} tracker."

4) H2 – "Where to Buy the {full_model_name} in the Philippines"
   - Use <h2> with that exact text.
   - 1–3 short <p> paragraphs that:
     - Explain common PH buying options:
       - Brand stores/kiosks.
       - Authorized resellers.
       - Online marketplaces (mentioned as plain text only).
       - Carrier plans (postpaid).
     - Contrast official SRP vs discounted or “street price” from online promos.
     - Suggest checking a {brand_name} phones price list (plain text) to compare {full_model_name} with other models from the same brand.
   - Do NOT use any <a> tags or URLs.

5) H2 – "Live Price Updates – {full_model_name}"
   - Use <h2> with that exact text.
   - 1 short <p> paragraph explaining that this section tracks live prices, deals, and price history from major PH online stores.
   - On its own line (no wrapping, no code block), output this shortcode EXACTLY:
     [product_offers product_id="{product_id}" show="table, history, alert"]
   - Add one more short <p> advising users to check this widget for flash sales, vouchers, and bundle offers before buying.

6) H2 – "{full_model_name} vs Other Mid-Range/Flagship Phones ({year})"
   - Use <h2> with that exact text.
   - 1 short <p> describing that this table compares {full_model_name} with other options within about {budget_ceiling_text}.
   - The “Key Strengths” column must contain 2–3 short advantage phrases written like a reviewer, not a spec sheet.
     - Examples: "Fast mid-range performance; stable OIS camera; bright 120Hz display".
     - Do NOT output raw specs like "Dimensity 8300, 50MP, 5000mAh".
     - Focus on user-facing benefits, not components or specs.
   - Then output an HTML <table> with:
     - Header row: "Model", "Price Range (PHP)", "Key Strengths".
     - Inside <tbody>, insert the provided comparison <tr> rows from above.
   - Add a brief <p> after the table explaining:
     - see where {full_model_name} fits versus its rivals in price and value.

7) H2 – "Why the {full_model_name} Is Worth Considering"
   - Use <h2> with that exact text.
   - 1 short intro <p> summarizing why Filipino buyers might shortlist this phone.
   - Then output a <ul> with 4–7 <li> bullets focusing on:
     - Performance and efficiency (using {chipset}).
     - Battery life and charging (using {battery_info}).
     - Display and design.
     - Camera strengths (if known).
     - Software experience/updates and brand reliability.
   - Close the section with a short <p> that:
     - Includes the focus keyphrase "{focus_keyphrase}" once, naturally.
     - Ties the {base_price_text}–{ceiling_price_text} range to the phone’s overall value for PH buyers.

8) H2 – "{full_model_name} FAQs ({year})"
   - At least ONE question must contain the exact focus keyphrase "{focus_keyphrase}".
   - Use <h2> with that exact text.
   - Provide 4–6 FAQ entries.
   - For each FAQ:
     - Use <h3> for the question.
     - Use a <p> for the answer.
   - Cover topics like:
     - Actual price in PH (SRP vs street price).
     - 5G support and connectivity.
     - Gaming performance.
     - Camera quality.
     - Battery life & charging (fast charging, charger in the box).
   - At least ONE question must contain the exact focus keyphrase "{focus_keyphrase}".

9) H2 – "Final Verdict – Should You Buy the {full_model_name} in {year}?"
   - Use <h2> with that exact text.
   - 2–4 short <p> paragraphs that:
     - Summarize the key pros and cons.
     - Highlight which type of user gets the most value (gamers, creators, casual users, etc.).
     - Use {segment_positioning_sentence} in a natural, evaluative sentence.
     - Frame the decision within the {budget_ceiling_text} range.
   - Optionally include the focus keyphrase "{focus_keyphrase}" one last time if it reads naturally.

10) H2 – "Related Guides and Helpful Lists"
   - Use <h2> with that exact text.
   - Start with 1 short <p> explaining that these guides help users compare options and make better buying decisions in the Philippines.
   - Then present the related guides as a simple <ul> with <li> elements (no links, no URLs).
     - Use the provided {related_guides_text} content to shape these items.
   - Keep this section concise and skimmable.

FINAL STEP – SEO META JSON COMMENT
At the very end of the HTML fragment, append the SEO meta JSON comment in this exact structure:

<!--SEO_META_START
{{
  "focus_keyphrase": "{focus_keyphrase}",
  "seo_title": "YOUR GENERATED SHORT SEO TITLE HERE",
  "meta_description": "YOUR GENERATED META DESCRIPTION HERE (<= 156 characters, with {focus_keyphrase} in the first 10 words)",
  "url_slug": "{url_slug}",
  "page_excerpt": "YOUR GENERATED ONE-SENTENCE EXCERPT ABOUT PRICE & VALUE IN THE PHILIPPINES.",
  "featured_image_alt": "YOUR GENERATED ALT TEXT MENTIONING {model_name} AND THAT IT IS A SMARTPHONE.",
  "featured_image_title": "YOUR GENERATED, HUMAN-READABLE IMAGE TITLE, CLOSE TO THE SEO TITLE.",
  "post_category": "{post_category}",
  "post_tags": {final_tags}
}}
SEO_META_END-->

Make sure the JSON is valid and that this SEO_META comment is the LAST thing in the output.
""".strip()

    logger.debug(
        "Price-page user prompt for '%s' (first 800 chars): %s",
        full_model_name,
        user_prompt[:800]
    )

    return user_prompt, focus_keyphrase, url_slug, final_tags


# Set up JSON logging configuration
def setup_json_logger():
    """
    Simple JSON log file with timestamped filename.
    """
    log_time = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    log_filename = f'scrapy_log_{log_time}.json'

    logger = logging.getLogger('scrapy_json_logger')
    logger.setLevel(logging.INFO)

    handler = RotatingFileHandler(log_filename, maxBytes=2_000_000, backupCount=5)
    handler.setLevel(logging.INFO)
    formatter = logging.Formatter('%(message)s')
    handler.setFormatter(formatter)
    logger.addHandler(handler)

    return logger

json_logger = setup_json_logger()
logger = logging.getLogger(__name__)

# ====== SIMPLE RATE LIMIT / THROTTLING ======
REQUESTS_PER_MINUTE = 30  # tune as needed
_MIN_INTERVAL = 60.0 / REQUESTS_PER_MINUTE
_last_call_ts: float = 0.0

def throttle_if_needed() -> None:
    """
    Global minimum interval between OpenAI calls.
    """
    global _last_call_ts
    now = datetime.now().timestamp()
    elapsed = now - _last_call_ts
    if elapsed < _MIN_INTERVAL:
        sleep(_MIN_INTERVAL - elapsed)
    _last_call_ts = datetime.now().timestamp()

# ====== RETRY WRAPPER FOR OPENAI ======
def call_openai_with_retries(
    client: OpenAI,
    messages,
    model: str = "gpt-4.1-mini",
    max_retries: int = 3,
    base_delay: float = 2.0,
    timeout: Optional[float] = 45.0,
) -> str:
    """
    Wrapper for OpenAI chat completions with throttle + retry/backoff.
    Returns raw string content of the first choice.
    """
    last_error: Optional[Exception] = None

    for attempt in range(1, max_retries + 1):
        try:
            throttle_if_needed()
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                timeout=timeout,
            )
            content = response.choices[0].message.content
            if not content:
                raise RuntimeError("Empty content in OpenAI response")
            return content

        except Exception as e:
            last_error = e
            logger.warning(
                "OpenAI call failed on attempt %s/%s: %s",
                attempt, max_retries, repr(e)
            )
            if attempt == max_retries:
                break
            sleep_for = base_delay * (2 ** (attempt - 1))
            sleep(sleep_for)

    raise RuntimeError(f"OpenAI call failed after {max_retries} attempts") from last_error

def parse_html_and_seo(raw_text: str) -> Tuple[str, Dict[str, Any]]:
    """
    Extract:
      - html_fragment: everything BEFORE the SEO_META_START comment
      - seo_meta: JSON inside <!--SEO_META_START ... SEO_META_END-->

    If parsing fails, returns (raw_text, {}).
    """
    start_marker = "<!--SEO_META_START"
    end_marker = "SEO_META_END-->"

    start_idx = raw_text.find(start_marker)
    if start_idx == -1:
        logger.warning("SEO meta block not found in OpenAI response.")
        return raw_text.strip(), {}

    html_fragment = raw_text[:start_idx].strip()

    end_idx = raw_text.find(end_marker, start_idx)
    if end_idx == -1:
        logger.warning("SEO meta end marker missing; returning HTML only.")
        return html_fragment, {}

    seo_block = raw_text[start_idx + len(start_marker):end_idx].strip()

    try:
        # ✅ Just log the raw JSON block we extracted
        logger.info("Extracted SEO JSON block: %s", seo_block)
        seo_meta = json.loads(seo_block)
    except json.JSONDecodeError as e:
        logger.warning("Failed to parse SEO meta JSON: %s", e)
        seo_meta = {}

    return html_fragment, seo_meta

# 🔹 CTA map lives here
CTA_MAP = {
    "performance": (
        '👉 If you prioritize raw speed and gaming, you can also explore our '
        '<a href="https://gadgetph.com/best-gaming-phones-2025-top-picks-for-mobile-gamers/">'
        'Best Gaming Phones 2025: Top Picks for Mobile Gamers'
        '</a> for more performance-focused options.'
    ),
    "camera": (
        '👉 If mobile photography is your priority, don’t forget to check out our '
        '<a href="https://gadgetph.com/best-camera-phones-2025/">'
        'Best Camera Phones 2025: Top Picks for Photography Lovers'
        '</a>.'
    ),
    "battery": (
        '👉 Need all–day endurance? You can also browse our '
        '<a href="https://gadgetph.com/best-battery-phones-2025/">'
        'Best Battery Phones 2025 – Longest-Lasting Smartphones Ranked!'
        '</a> for more long-lasting devices.'
    ),
    "display": (
        "👉 If a smooth, immersive screen matters to you, see our guide to phones with "
        "AMOLED and high refresh rate displays."
    ),
    "verdict": (
        "👉 For more upcoming launches and release updates, follow our "
        "[BRAND] News and Updates page."
    ),
}

# 🔹 Prompt template also lives here
OPENAI_PRODUCT_PROMPT_TEMPLATE = """
Role & Goal
Act as a professional smartphone content writer and SEO specialist. Write an SEO-optimized product description for the model: {model_name}.

Context
- Status: {status_label} (e.g., Rumored, Upcoming, Released)
- Target market: Philippines + global readers
- Brand: {brand_name}
- This content will be used as the main WooCommerce product description.
- Focus keyphrase: "{model_name} full specs"

Device Specs (raw data)
{spec_block}

Requirements
1. Structure & Sections
   - Use clear H2/H3 headings like:
     - H2: {model_name} Overview
     - H2: Performance & Chipset
     - H2: Display & Design
     - H2: Camera Features
     - H2: Battery & Charging
     - H2: {model_name} Full Specs – Who Is It For?
   - 2–4 short paragraphs per section max.

2. Tone & Status Handling
   - If status is "Rumored" or "Upcoming":
     - Use forward-looking phrasing such as:
       - "is expected to"
       - "is rumored to feature"
       - "early leaks suggest"
     - DO NOT state specs as 100% confirmed.
   - If status is "Released":
     - You may speak more definitively, but keep it objective and useful.

3. SEO & Keyphrase Usage
   - Use the exact keyphrase "{model_name} full specs" 3–4 times:
     - Once in the introduction (within the first 2–3 sentences),
     - Naturally in one H2/H3 section heading,
     - Once in the middle section,
     - Once in the closing section.
   - Use related phrases like "spec sheet", "features", "performance", "camera", "battery life" where natural.

4. Content Style
   - Keep sentences concise and easy to skim.
   - Use bullet points where helpful (e.g., listing highlight specs).
   - Avoid over-the-top hype; sound like a helpful tech reviewer.
   - Always mention the Philippines context at least once (e.g., pricing, availability, or relevance to Filipino buyers).

5. Internal CTA Placement
   - In the introduction, include a short line hinting that readers can check a dedicated price page for "{model_name} Price in the Philippines".
   - In the final verdict section, mention following the {brand_name} News and Updates page for future launch info, price cuts, and promos.

Output Format
- Return clean HTML suitable for WooCommerce:
  - Use <h2>, <h3>, <p>, <ul>, <li>, and <strong>.
  - No outer <html> or <body> tags.
  - No inline styles.
"""

class GsmArenaSpider(scrapy.Spider):
    name = 'latestPhoneScraper'
    start_urls = ['https://www.gsmarena.com/']

    # Optional: central brand list used for matching
    BRAND_KEYWORDS = [
        "Samsung", "Apple", "iPhone", "Xiaomi", "Redmi", "Poco", "Oppo", "Realme",
        "vivo", "iQOO", "Infinix", "Tecno", "Huawei", "Honor", "Nokia", "OnePlus",
        "Motorola", "Google", "Pixel", "Sony", "Asus", "Black Shark", "Nothing",
        "ZTE", "Meizu", "Lenovo", "HTC", "Sharp"
    ]

    # Constructor to initialize WooCommerce API instance
    def __init__(self,
             use_wc_cache='1',
             refresh_wc_cache='0',
             run_mode='latest',      # 'latest' | 'manual' | 'upcoming'
             preview='0',            # '0' = normal, '1' = dry-run / preview
             manual_urls=None,
             urls_file=None,
             recategorize_from_cache='0',  # 🔹 NEW
             recat_preview='1',            # 🔹 NEW
             limit='0',
             *args, **kwargs):
        super(GsmArenaSpider, self).__init__(*args, **kwargs)

        # Logging first
        self.setup_logging()

        # 🔑 OpenAI client + model
        self.openai_client = OpenAI(
            api_key=os.environ.get("OPENAI_API_KEY")
        )
        
        # You can override this via env if you want:
        self.openai_model = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
        WOOCOMMERCE_CONSUMER_KEY = os.environ.get("WOOCOMMERCE_CONSUMER_KEY")
        WOOCOMMERCE_CONSUMER_SECRET = os.environ.get("WOOCOMMERCE_CONSUMER_SECRET")
        WP_XMLRPC_USER = os.environ.get("WP_XMLRPC_USER")
        WP_XMLRPC_PASSWORD = os.environ.get("WP_XMLRPC_PASSWORD")
        
        # 🔁 Recategorization mode flags
        self.recategorize_from_cache = str(recategorize_from_cache).lower() in ("1", "true", "yes")
        self.recat_preview = str(recat_preview).lower() in ("1", "true", "yes")

        # Global limit (used for recat, manual, upcoming, latest)
        try:
            limit_str = str(limit).strip()
            self.limit = int(limit_str) if limit_str not in ("", "0") else None
        except ValueError:
            self.logger.warning(f"Invalid limit value '{limit}', defaulting to no limit.")
            self.limit = None
        
        # For recategorization we alias this
        self.recat_limit = self.limit if self.recategorize_from_cache else None

        # Convert CLI string args to bools
        self.use_wc_cache = (str(use_wc_cache) == '1')
        self.refresh_wc_cache = (str(refresh_wc_cache) == '1')

        # NEW: mode + preview flags
        self.run_mode = str(run_mode).lower()      # 'latest' | 'manual' | 'upcoming'
        self.preview = (str(preview) == '1')       # dry-run flag

        # 🔮 AI content-generation flags
        self.enable_ai_content = True  # optionally wire to CLI later (ai_content=0/1)
        self.ai_min_interval = 3.0     # seconds between AI calls (avoid hammering API)
        self._last_ai_call_ts = 0.0
        self.ai_max_retries = 3        # max retry attempts per phone

        # Manual URLs support
        self.manual_url_list = []                  # <— make sure this exists
        self.manual_urls = manual_urls

        # 🔹 Only process manual URLs IF run_mode == 'manual'
        if self.run_mode == "manual":
            base_dir = os.path.dirname(os.path.abspath(__file__))
            default_urls_file = os.path.join(base_dir, "manual_url_list", "gsma_manual_urls.txt")
            self.urls_file = urls_file or default_urls_file

            # manual_urls from CLI
            if manual_urls:
                for u in manual_urls.split(','):
                    u = u.strip()
                    if u:
                        self.manual_url_list.append(u)

            # urls_file from disk
            if self.urls_file and os.path.exists(self.urls_file):
                try:
                    with open(self.urls_file, 'r', encoding='utf-8') as f:
                        for line in f:
                            url = line.strip()
                            if url and not url.startswith('#'):
                                self.manual_url_list.append(url)
                except Exception as e:
                    self.logger.error(f"Failed to read urls_file '{self.urls_file}': {e}")
            else:
                self.logger.info(f"No urls_file found at '{self.urls_file}'. Continuing with manual_urls only (if any).")
        else:
            self.urls_file = urls_file  # not used in other modes

        self.wcapi = API(
            url="https://gadgetph.com",
            consumer_key=WOOCOMMERCE_CONSUMER_KEY,
            consumer_secret=WOOCOMMERCE_CONSUMER_SECRET,
            version="wc/v3",
            timeout=30,

        )
        # Initialize WordPress XML-RPC client
        wp_url = os.getenv("WP_XMLRPC_URL", "https://gadgetph.com/xmlrpc.php")
        wp_user = os.getenv("WP_XMLRPC_USER")
        wp_password = os.getenv("WP_XMLRPC_PASSWORD")

        if not (wp_user and wp_password):
            raise RuntimeError("WP XML-RPC credentials are not set in environment variables")

        self.wp_client = Client(
            wp_url,
            wp_user,
            wp_password,
        )

        
        self.successfully_published = []
        self.failed_phones = []
        self.published_phones_list = []
        self.successfully_updated = []
        self.published_phones = 0
        self.updated_phones = 0
        self.errors_encountered = 0
        self.scraped_phones = 0
        self.phones_data = []
        self.product_cache = {}
        self.healed_cache_entries = []

        # use cache flags
        self.load_all_products(
            use_cache=self.use_wc_cache,
            refresh_cache=self.refresh_wc_cache
        )

        self.categories_map = {}  # Initialize an empty category map
        self.cache_dirty = False  # track if we changed products during this run

        # Fetch categories dynamically after wcapi is initializedx``
        self.fetch_categories_from_woocommerce()

        # Set up logging with rotating file handler
        log_directory = "logs"
        if not os.path.exists(log_directory):
            os.makedirs(log_directory)

        log_filename = os.path.join(
            log_directory,
            f'latest_phone_scraper_{datetime.now().strftime("%Y-%m-%d_%H-%M-%S")}.log'
        )

        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                RotatingFileHandler(log_filename, maxBytes=5 * 1024 * 1024, backupCount=5),
                logging.StreamHandler()
            ]
        )

        logging.info("Spider initialized and logging started.")

        # Ensure product_cache is initialized
        if not self.product_cache:
            self.logger.error("Failed to load WooCommerce products into the cache.")
        else:
            self.logger.info(f"Product cache loaded successfully. Cached {len(self.product_cache)} products.")

        self.logger.info(
            f"Spider initialized. run_mode={self.run_mode}, preview={self.preview}, "
            f"recategorize_from_cache={self.recategorize_from_cache}, limit={self.limit}"
        )
    
    # --------------------------------------------------------
    # BASIC UTILITIES
    # --------------------------------------------------------
    def setup_logging(self):
        log_directory = "logs"
        os.makedirs(log_directory, exist_ok=True)

        log_filename = os.path.join(
            log_directory,
            f'latest_phone_scraper_{datetime.now().strftime("%Y-%m-%d_%H-%M-%S")}.log'
        )

        # Scrapy gives us a SpiderLoggerAdapter at self.logger.
        # We need the underlying Logger object for handlers & level.
        logger_adapter = self.logger
        logger = getattr(logger_adapter, "logger", logging.getLogger(self.name))

        logger.setLevel(logging.INFO)

        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )

        # Avoid adding duplicate file handlers
        if not any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
            file_handler = RotatingFileHandler(
                log_filename,
                maxBytes=5 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)

        # Avoid adding duplicate stream handlers
        if not any(isinstance(h, logging.StreamHandler) for h in logger.handlers):
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(formatter)
            logger.addHandler(stream_handler)

        # Use the adapter for actual log calls (keeps Scrapy’s prefix formatting)
        logger_adapter.info("Spider logging initialized. Log file: %s", log_filename)

    def log_to_json(self, message: str, level: str = "INFO", **extra):
        """
        Log a JSON record for external analysis.
        """
        record = {
            "timestamp": datetime.now().isoformat(),
            "level": level,
            "spider": self.name,
            "message": message
        }
        record.update(extra)
        json_logger.info(json.dumps(record))

    def save_wc_product_cache(self):
        """
        Backward-compatible alias for save_product_cache_to_file().
        """
        return self.save_product_cache_to_file()
    
    def get_status_label_from_text(self, status_text: str) -> str:
        if not status_text:
            return "Unknown"
        s = status_text.lower()
        if "rumored" in s or "not announced" in s or "upcoming" in s:
            return "Rumored"
        if "released" in s or "available" in s or "launched" in s:
            return "Released"
        return status_text.strip().title()
    
    def _wait_for_ai_slot(self) -> None:
        if not self.ai_min_interval:
            return
        now = datetime.now().timestamp()
        elapsed = now - getattr(self, "_last_ai_call_ts", 0.0)
        if elapsed < self.ai_min_interval:
            sleep_for = self.ai_min_interval - elapsed
            self.logger.info(f"[AI] Sleeping {sleep_for:.2f}s to respect ai_min_interval={self.ai_min_interval}s")
            sleep(sleep_for)
        self._last_ai_call_ts = datetime.now().timestamp()

        self._last_ai_call_ts = time.time()

    def get_section_cta(self, section_key: str, brand_name: str) -> str:
        base = CTA_MAP.get(section_key, "").strip()
        if not base:
            return ""
        if "[BRAND]" in base:
            return base.replace("[BRAND]", brand_name)
        return base
    
    # --------------------------------------------------------
    # BRAND GUESSING
    # --------------------------------------------------------
    def guess_brand_from_modelname(self, modelname: str) -> str:
        """
        Best-effort brand guess from the model name string.
        Used for CTAs and 'Brand News and Updates' labels.
        """
        if not modelname:
            return "Unknown"

        name = modelname.strip()

        # 1) Exact prefix match against known brands
        lower_name = name.lower()
        for brand in self.BRAND_KEYWORDS:
            if lower_name.startswith(brand.lower()):
                # Special case: treat 'iPhone' as 'Apple' for brand
                if brand.lower() == "iphone":
                    return "Apple"
                return brand

        # 2) Fallback: if it starts with 'iphone' but not in list for some reason
        if lower_name.startswith("iphone"):
            return "Apple"

        # 3) Fallback: first word as brand
        # e.g., "Xiaomi Black Shark GS3 Ultra" -> "Xiaomi"
        first_token = name.split()[0]
        return first_token

    def safe_guess_brand_base(self, name_lc: str) -> str | None:
        """
        Hybrid brand detection:

        1) Try your existing guess_brand_slug_from_name(name_lc) if it exists.
        2) Try to match known brand tokens from categories_map (xiaomi, samsung, apple, etc.)
        - handles cases where brand is NOT the first word.
        3) Fallback to the first 'reasonable' word in the name
        (skipping generic tokens like 'new', 'global', etc.).

        Returns the base brand slug (e.g. 'xiaomi', 'samsung', 'apple') or None.
        """
        brand_base_slug = None

        # 1️⃣ Use your existing helper if defined
        if hasattr(self, "guess_brand_slug_from_name"):
            try:
                brand_base_slug = self.guess_brand_slug_from_name(name_lc)
            except Exception as e:
                self.logger.warning(
                    f"[BRAND] guess_brand_slug_from_name failed for '{name_lc}': {e}"
                )

        if brand_base_slug:
            return brand_base_slug

        # 2️⃣ Try to infer from categories_map keys (brand slugs, brand-tablets, brand-smartwatch, etc.)
        device_type_slugs = {
            'mobile-phones',
            'smartwatch',
            'tablets-prodcut-cat',
            'android-tablets-prodcut-cat'
        }

        # Collect potential base brand tokens from category slugs
        known_brand_tokens = set()
        for slug in self.categories_map.keys():
            if slug in device_type_slugs:
                continue

            token = slug
            if slug.endswith("-smartwatch"):
                token = slug[:-len("-smartwatch")]
            elif slug.endswith("-tablets-prodcut-cat"):
                token = slug[:-len("-tablets-prodcut-cat")]

            # Keep it simple: ignore very short tokens (like 'gt', 'pro')
            if len(token) >= 3:
                known_brand_tokens.add(token)

        # Scan the name for any of these known brand tokens
        name_padded = f" {name_lc} "
        for token in sorted(known_brand_tokens, key=len, reverse=True):
            if f" {token} " in name_padded:
                brand_base_slug = token
                self.logger.debug(f"[BRAND] Matched brand token '{token}' in '{name_lc}' via categories_map.")
                break

        if brand_base_slug:
            return brand_base_slug

        # 3️⃣ Fallback: choose a reasonable first word (skip generic junk)
        generic_tokens = {
            'new', 'global', 'rom', 'phone', 'tab', 'pad', 'watch', 'smartwatch',
            'tablet', 'edition', 'series'
        }

        parts = re.split(r'\s+', name_lc.strip())
        for part in parts:
            if not part:
                continue
            # skip pure numbers
            if part.isdigit():
                continue
            if part in generic_tokens:
                continue
            brand_base_slug = part
            self.logger.debug(f"[BRAND] Fallback brand guessed from first usable token '{part}' in '{name_lc}'.")
            break

        return brand_base_slug

    # --------------------------------------------------------
    # Generate OPENAI Price Page CONTENT + SEO
    # --------------------------------------------------------
    def generate_openai_price_page_content_and_seo(
        self,
        model_name: str,
        brand_name: str,
        phone_data: Dict[str, Any],
        price_context: Dict[str, Any],
        product_id: int,
        year: int,
    ) -> Dict[str, Any]:
        """
        Generate price-page HTML + SEO meta for a given phone using OpenAI.
        Returns:
        {
            "price_page_html": "<...>",
            "focus_keyphrase": "...",
            "seo_title": "...",
            "meta_description": "...",
            "excerpt": "...",
            "image_alt": "...",
            "image_title": "...",
            "url_slug": "...",
            "post_category": "...",
            "post_tags": [...],
        }
        """
        # Build variants & comparisons from your price_context
        variants = [
            PriceVariant(**v) for v in price_context.get("variants", [])
        ]
        comparisons = [
            ComparisonModel(**c) for c in price_context.get("comparisons", [])
        ]

        system_msg = build_price_page_system_message()
        user_prompt, fk, url_slug, tags = build_price_page_user_prompt(
            model_name=model_name,
            brand_name=brand_name,
            year=year,
            base_price_text=price_context["base_price_text"],
            ceiling_price_text=price_context["ceiling_price_text"],
            chipset=phone_data.get("chipset", ""),
            os_version=phone_data.get("os", ""),
            battery_info=phone_data.get("battery_info", ""),
            full_specs_label=price_context.get("full_specs_label", f"{model_name} full specs and features page"),
            variants=variants,
            comparisons=comparisons,
            launch_date_announced=price_context.get("launch_date_announced", ""),
            release_date_official=price_context.get("release_date_official", ""),
            status_label_year=price_context.get("status_label_year", ""),
            color_options_text=price_context.get("color_options_text", ""),
            sales_channels=price_context.get("sales_channels", []),
            product_id=product_id,
            segment_label=price_context.get("segment_label", "mid-range smartphone"),
            segment_positioning_sentence=price_context.get(
                "segment_positioning_sentence",
                f"one of the stronger choices in its price segment for {year}."
            ),
            budget_ceiling_text=price_context.get("budget_ceiling_text", "₱30,000"),
            related_guides=price_context.get("related_guides", []),
            post_category=price_context.get("post_category", "Smartphone Prices"),
            extra_tags=price_context.get("extra_tags", []),
        )

        messages = [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_prompt},
        ]

        raw_response = call_openai_with_retries(
            client=self.openai_client,
            messages=messages,
            model=self.openai_model,
            max_retries=3,
            base_delay=2.0,
            timeout=60.0,
        )

        html_fragment, seo_meta = parse_html_and_seo(raw_response)
        if not html_fragment:
            raise RuntimeError("No HTML fragment returned for price page.")

        focus_keyphrase = seo_meta.get("focus_keyphrase") or fk
        seo_title = seo_meta.get("seo_title") or f"{model_name} Price in the Philippines {year}"
        meta_description = seo_meta.get("meta_description") or (
            f"{focus_keyphrase} with updated price range, specs, and buying tips for Filipino users."
        )
        excerpt = seo_meta.get("page_excerpt") or (
            f"{model_name} price in the Philippines with latest variants, value highlights, and buyer tips for {year}."
        )
        image_alt = seo_meta.get("featured_image_alt") or f"{model_name} smartphone product photo"
        image_title = seo_meta.get("featured_image_title") or f"{model_name} Price PH {year}"
        url_slug = seo_meta.get("url_slug") or url_slug
        post_category = seo_meta.get("post_category") or price_context.get("post_category", "Smartphone Prices")
        post_tags = seo_meta.get("post_tags") or tags

        self.logger.info(
            "Price-page content+SEO generated for '%s' (%s): fk='%s', slug='%s'",
            model_name, year, focus_keyphrase, url_slug
        )

        return {
            "price_page_html": html_fragment,
            "focus_keyphrase": focus_keyphrase,
            "seo_title": seo_title,
            "meta_description": meta_description,
            "excerpt": excerpt,
            "image_alt": image_alt,
            "image_title": image_title,
            "url_slug": url_slug,
            "post_category": post_category,
            "post_tags": post_tags,
        }

    
    # --------------------------------------------------------
    # OPENAI CONTENT + SEO
    # --------------------------------------------------------
    def generate_openai_product_content_and_seo(
        self,
        modelname: str,
        brand_name: str,
        phone_data: dict,
        slug: str,
    ) -> dict:
        """
        Single OpenAI call that returns:
        - description_html
        - seo_title
        - meta_description
        - focus_keyphrase
        - excerpt
        - image_alt
        - image_title
        """
        os_text = phone_data.get('os', ' -')
        chipset = phone_data.get('chipset', ' -')
        ram = phone_data.get('ram_variants', ' -') or phone_data.get('ram', ' -')
        storage = phone_data.get('storage_variants', ' -') or phone_data.get('storage', ' -')
        display_summary = phone_data.get('display_summary', ' -') or phone_data.get('display_type', ' -')
        main_cam_setup = phone_data.get('main_camera_setup', ' -')
        main_cam_short = phone_data.get('main_camera_short', ' -')
        selfie_setup = phone_data.get('selfie_camera_setup', ' -')
        selfie_specs = phone_data.get('selfie_camera_specs', ' -')
        battery_info = phone_data.get('battery_info', ' -')

        status_raw = phone_data.get('status_text', '') or phone_data.get('status', '')
        launch_info = phone_data.get('launch_info', '') or phone_data.get('announced', '')
        status_label = self.get_status_label_from_text(status_raw)

        focus_keyphrase = f"{modelname} full specs"
        # 🔗 Internal URLs
        price_page_label = f"{modelname} Price in the Philippines"
        price_page_url = f"https://gadgetph.com/{slug}-price-philippines/"

        price_list_url = "https://gadgetph.com/smartphones/price-list-philippines/"
        price_list_label = "Smartphone Price List Philippines 2025 – Updated Prices, Specs & Best Deals"

        brand_news_label = f"{brand_name} News and Updates page"

        performance_cta = self.get_section_cta("performance", brand_name)
        camera_cta = self.get_section_cta("camera", brand_name)
        battery_cta = self.get_section_cta("battery", brand_name)
        display_cta = self.get_section_cta("display", brand_name)
        verdict_cta = self.get_section_cta("verdict", brand_name)

        system_msg = (
            "You are an expert smartphone writer for a tech site. "
            "Write clear, SEO-optimized, human-sounding HTML descriptions for phone product pages. "
            "Always use neutral, informative tone. Philippines is an important market, so mention it naturally."
        )

        user_prompt = f"""
Write an SEO-optimized HTML description for the smartphone "{modelname}".

OUTPUT FORMAT:
1) First, output the full HTML description fragment for the product page (no <html>, <head>, or <body> tags).
2) At the VERY END of the fragment, append an HTML comment block containing SEO metadata as VALID JSON, exactly in this format:

<!--SEO_META_START
{{
  "focus_keyphrase": "{focus_keyphrase}",
  "seo_title": "",
  "meta_description": "",
  "url_slug": "",
  "page_excerpt": "",
  "featured_image_alt": "",
  "featured_image_title": "",
  "post_category": "",
  "post_tags": []
}}
SEO_META_END-->

- Do NOT wrap the output in backticks or markdown fences.
- Do NOT include any hyperlinks or URLs; use plain text references only.
- Make sure the HTML comment is the LAST thing in the output.
- Make sure the JSON is VALID (double quotes, commas, arrays, etc.).

- Do NOT wrap the output in backticks or markdown fences.
- Do NOT include any hyperlinks or URLs EXCEPT the following two internal links, which MUST use HTML <a> tags:
  1) Dedicated price page: <a href="{price_page_url}">{price_page_label}</a>
  2) Smartphone price list: <a href="{price_list_url}">{price_list_label}</a>
- Make sure the HTML comment is the LAST thing in the output.


SEO META REQUIREMENTS:
- SEO title:
  - Must mention "{modelname}".
  - Should also reflect the focus keyphrase "{focus_keyphrase}" or a close variation.
  - Keep it concise so it fits typical Google SERP width (~55–60 chars).
- Meta description:
  - Maximum 156 characters.
  - Include the EXACT focus keyphrase "{focus_keyphrase}" within the first 10 words.
- URL slug:
  - Lowercase, hyphen-separated, no special characters.
  - Example: "brand-model-name-price-philippines-2025".
- Page excerpt:
  - One short sentence (about 20–30 words) summarizing the phone and mentioning the Philippines.
- Featured image ALT:
  - Short, descriptive text (no “promotional image” wording).
- Featured image title:
  - Clean, readable title for the image, usually close to the SEO title but shorter.
- Post category:
  - Use a high-level category such as "Smartphones" or "Phone Specs".
- Post tags:
  - 3–6 tags including brand, model, and core themes.

FOCUS KEYPHRASE:
- Focus keyphrase: "{focus_keyphrase}".
- Use it 3–4 times naturally across the content:
  - Once in the introduction (first 2–3 sentences).
  - Once before or near the specs details.
  - Once in the middle.
  - Once in the final section or conclusion.

STATUS & TONE:
- Status label: "{status_label}".
- Raw launch/status info: "{launch_info or status_raw or 'N/A'}".
- If status is Rumored / Upcoming:
  - Use forward-looking phrasing like "is expected to", "is rumored to", "aims to".
- If status is Released / Available:
  - Use present tense like "offers", "delivers", "brings".

INTERNAL LINKS / CTAs (TEXT ONLY, NO URLS):
- In the INTRO section, towards the end, add:
  "For the latest pricing, deals, and variant updates, check our dedicated {price_page_label} page."
- In the FINAL THOUGHTS section, include:
  "For more launch updates, announcements, and future releases, follow our {brand_news_label}."

SECTION-SPECIFIC CTAS (append as sentences at END of each section):
- Performance section: "{performance_cta}"
- Camera section: "{camera_cta}"
- Battery section: "{battery_cta}"
- Display section: "{display_cta}"
- Final Thoughts section: "{verdict_cta}"

SPECS CONTEXT (interpret but do not just dump raw):
- OS: {os_text}
- Chipset: {chipset}
- RAM: {ram}
- Storage: {storage}
- Display: {display_summary}
- Main camera setup: {main_cam_setup}
- Main camera short specs: {main_cam_short}
- Selfie camera setup: {selfie_setup}
- Selfie camera specs: {selfie_specs}
- Battery: {battery_info}

TARGET AUDIENCE:
- Readers in the Philippines comparing upcoming and newly launched phones.

SECTIONS TO INCLUDE (IN ORDER):

1) <h2>Overview – {modelname} Full Specs</h2>
   - 1–2 short paragraphs introducing the phone, its segment (flagship / mid-range / budget), and why it matters.
   - The VERY FIRST PARAGRAPH body should include the exact focus keyphrase "{focus_keyphrase}" once, but keep the sentence natural, not forced.
   - Mention the Philippines naturally (e.g., suitability for Filipino users, local market expectations).
   - In this section, use <strong> to highlight 3–6 key phrases (e.g., model name with "full specs", OS, chipset, battery size, key camera spec, or important page titles), but avoid bolding entire sentences.
   - End the intro with this exact sentence (including the HTML links):
     "For the latest pricing, deals, and variant updates, check our dedicated <a href=\"{price_page_url}\">{price_page_label}</a> page, or for a broader set of options, explore our <a href=\"{price_list_url}\">{price_list_label}</a>."

2) <h2>Performance – [short hook using chipset/RAM]</h2>
   - Start with 1 short paragraph that begins with something like:
     "Under the hood, the {modelname}…" and briefly summarizes the chipset, RAM, storage, and OS in natural language.
   - After that paragraph, add a single <ul> block with 3–5 <li> items, each starting with a bold label. For example:
     <ul>
       <li><strong>Chipset:</strong> …</li>
       <li><strong>RAM & Storage:</strong> …</li>
       <li><strong>OS & Skin:</strong> …</li>
       <li><strong>Real-world use:</strong> …</li>
     </ul>
   - Then add a sentence such as:
     "This combination positions the phone as:" followed by another <ul> with 2–4 <li> items that describe its role, for example:
     <ul>
       <li>a high-end gaming device…</li>
       <li>a multitasking workhorse…</li>
       <li>a future-ready platform for AI features…</li>
     </ul>
   - Use <strong> sparingly to highlight key performance phrases (chipset name, RAM configuration, OS version), but avoid bolding entire sentences.
   - Optionally, you may repeat the focus keyphrase "{focus_keyphrase}" once in this section if it fits naturally.
   - End the section with one concluding sentence that naturally leads into and includes the performance CTA:
     "{performance_cta}"

3) <h2>Camera System – [short hook using megapixels or lens count]</h2>
   - Clearly list the rear camera lenses and selfie camera using bold labels, e.g.:
     "**Rear cameras:** …", "**Selfie camera:** …"
   - Explain practical use-cases: portraits, low-light photos, ultrawide landscapes, vlogging, and social media.
   - Add the camera CTA sentence at the end:
     "{camera_cta}"

3) <h2>Camera System – [short hook using megapixels or lens count]</h2>
   - Start with 1 short paragraph that:
     - Clearly introduces the rear camera configuration using the data from:
       - main camera setup: {main_cam_setup}
       - main camera short specs: {main_cam_short}
     - Include a phrase like "{modelname} camera setup" and wrap it in <strong>, for example:
       "The <strong>{modelname} camera setup</strong> is rumored to feature a triple rear camera configuration:"
   - After that paragraph, add a <ul> with 2–4 <li> items describing the REAR cameras. Each <li> should:
     - Begin with a <strong> lens spec (taken from the specs above), for example:
       "<li><strong>50 MP, f/1.9, 24mm (wide)</strong> – main lens for everyday shots and low-light scenes.</li>"
       "<li><strong>50 MP, f/2.2, 60mm (telephoto)</strong> – for portraits and optical zoom.</li>"
       "<li><strong>8 MP, f/2.2, 15mm, 120˚ (ultrawide)</strong> – for landscapes, group shots, and travel scenes.</li>"
     - Keep each bullet short, scannable, and focused on real-world uses.
   - Then add a new paragraph that starts with something like:
     "On the front, a <strong>[selfie resolution] selfie camera</strong> (...) should deliver:"
     - Use the selfie camera details from:
       - selfie camera specs: {selfie_specs}
   - After that paragraph, add another <ul> with 2–4 <li> items describing SELFIE / FRONT camera benefits, for example:
     "<li><strong>Detailed selfies</strong> for social media.</li>"
     "<li><strong>Clean video calls</strong> for work and online classes.</li>"
     "<li><strong>Vlog-ready footage</strong> for TikTok, YouTube, and Reels.</li>"
   - Add a short wrap-up paragraph that:
     - Summarizes the overall camera strengths (e.g., balanced photography across wide, zoom, and ultrawide, plus social-media-ready selfies and vlogs).
   - At the very end of this camera section, add the camera CTA sentence:
     "{camera_cta}"

4) <h2>Display & Multimedia – [short hook using size/type/refresh rate]</h2>
   - Start with 1 short paragraph that:
     - Mentions the display size, type, and refresh/touch sampling rate based on: {display_summary}.
     - Briefly explains what kind of viewing experience it offers (gaming, streaming, social media, reading, etc.).
   - After that paragraph, add a <ul> with 2–4 <li> items that highlight key benefits. Each <li> should:
     - Begin with a short <strong> phrase, for example:
       "<li><strong>Vivid colors and deep blacks</strong> for movies, games, and social feeds.</li>"
       "<li><strong>Ultra-smooth animations</strong> when scrolling through apps and menus.</li>"
       "<li><strong>Responsive touch input</strong> that helps with competitive or fast-paced gaming.</li>"
     - Keep each bullet short, scannable, and focused on real-world use.
   - Mention Filipino users naturally in either the paragraph or one of the bullets when talking about gaming, Netflix, YouTube, or social media habits in the Philippines.
   - Add the display CTA sentence at the end of this section:
     "{display_cta}"

5) <h2>Battery & Charging – [short hook using capacity and wattage]</h2>
   - Start with 1 short paragraph that:
     - Clearly states the battery capacity and charging wattage.
     - Mentions the model name once, ideally in <strong> tags.
     - Explains in plain language why this combo matters for real-world use (e.g., all-day use, heavy gaming, content creation).
     - Example style:
       "Powering everything is a <strong>6210 mAh battery</strong> with <strong>100W wired fast charging</strong>, making the <strong>Xiaomi Poco F8 Pro</strong> ideal for long, intensive days of use."

   - Then add a <ul> list with 3–5 <li> items that focus on real-life scenarios. Each bullet should:
     - Start with a short bold phrase, followed by a clear explanation.
     - Example pattern:
       "<li><strong>Heavy gaming sessions</strong> without constantly hunting for a charger</li>"
       "<li><strong>All-day streaming, browsing, and content creation</strong> on mobile data or Wi-Fi</li>"
       "<li><strong>Quick top-ups</strong> when you’re in a rush, thanks to fast wired charging</li>"

   - After the bullet list, add 1 closing paragraph that:
     - Emphasizes relief from <strong>mid-day charging anxiety</strong>.
     - Frames the battery + charging combination as a key highlight of the {modelname} full specs.
     - Example style:
       "For users tired of <strong>mid-day charging anxiety</strong>, this <strong>battery + charging combo</strong> is one of the standout highlights of the {modelname} full specs."

   - At the very end of this section, append the battery CTA sentence:
     "{battery_cta}"

6) <h2>Who Is the {modelname} For?</h2>
   - Start with 1 short paragraph that:
     - Naturally sets up the audience using a line like:
       "If the leaks are accurate, the <strong>{modelname} full specs</strong> will appeal to:"
       or, for released phones:
       "With its confirmed specs, the <strong>{modelname} full specs</strong> will appeal to:"
     - This first paragraph must include the exact focus keyphrase "{focus_keyphrase}" once in a natural sentence (e.g., "{modelname} full specs").
   
   - Then add a <ul> list with 3–5 <li> items describing ideal users. Each bullet should:
     - Begin with a short bold label, followed by a clear explanation.
     - Example patterns:
       "<li><strong>Gamers and power users</strong> who want {chipset}-level performance for demanding titles and multitasking.</li>"
       "<li><strong>Tech enthusiasts</strong> looking for a flagship-level camera system and high-end display experience.</li>"
       "<li><strong>Multitaskers and creators</strong> who need generous RAM and storage for editing, productivity, and content creation.</li>"
       "<li><strong>Battery-conscious users</strong> who prioritize big capacity, fast charging, and all-day reliability.</li>"

   - After the bullet list, add 1 closing paragraph that:
     - Uses the status label "{status_label}" to frame whether the phone is:
       - Rumored/upcoming → something like "As of now, the {modelname} is still {status_label.lower()}, with no official launch date announced…"
       - Released/available → something like "Now that the {modelname} is officially {status_label.lower()}, it becomes a serious option to consider…"
     - Briefly reinforces the positioning (e.g., "value-focused flagship", "upper mid-range all-rounder", "gaming-focused device") and keeps the tone balanced and realistic.
     - Keeps the focus keyphrase usage to the single mention earlier in this section (do NOT repeat "{focus_keyphrase}" again here).

   - Near the end of this closing paragraph, include the sentence:
     "For more launch updates, announcements, and future releases, follow our {brand_news_label}."
     (Use {brand_news_label} as plain text, no URL and no extra formatting beyond normal sentence-level emphasis.)

   - After that sentence (or as the last sentence of the section), append the verdict CTA line:
     "{verdict_cta}"

Remember:
- No URLs, no markdown, no <html>/<body>.
- Just clean HTML tags and human, natural copy.
- Do NOT invent fake specs; only interpret and describe the specs given above.
- Always end the output with the SEO metadata HTML comment block described earlier.
"""

        messages = [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_prompt},
        ]

        try:
            start_ts = datetime.now().timestamp()
            raw_response_text = call_openai_with_retries(
                client=self.openai_client,
                messages=messages,
                model=self.openai_model,
                max_retries=3,
                base_delay=2.0,
                timeout=45.0,
            )
            elapsed = datetime.now().timestamp() - start_ts
            self.logger.info(
                "OpenAI product content+SEO generated in %.2fs for '%s'",
                elapsed, modelname
            )

            description_html, seo_meta = parse_html_and_seo(raw_response_text)
            self.logger.info("Parsed SEO meta for '%s': %s", modelname, seo_meta)
            if not description_html:
                raise RuntimeError("No HTML fragment found in OpenAI response.")

        except Exception as e:
            self.logger.warning(
                "OpenAI product content+SEO failed for '%s', falling back: %s",
                modelname, e
            )
            description_html = self.generate_openai_description_html(
                modelname=modelname,
                brand_name=brand_name,
                phone_data=phone_data,
            )
            seo_meta = {}

        fk = seo_meta.get("focus_keyphrase") or focus_keyphrase

        seo_title = seo_meta.get("seo_title") or f"{modelname} Price in the Philippines – {fk}"
        meta_description = seo_meta.get("meta_description") or (
            f"{fk} with price, full specs, and key features for buyers in the Philippines."
        )
        excerpt = seo_meta.get("page_excerpt") or (
            f"{modelname} full specs, features, and expected price for the Philippine market."
        )
        image_alt = seo_meta.get("featured_image_alt") or f"{modelname} smartphone product photo"
        image_title = seo_meta.get("featured_image_title") or modelname

        return {
            "description_html": description_html,
            "seo_title": seo_title,
            "meta_description": meta_description,
            "focus_keyphrase": fk,
            "excerpt": excerpt,
            "image_alt": image_alt,
            "image_title": image_title,
        }

    def generate_openai_description_html(
        self,
        modelname: str,
        brand_name: str,
        phone_data: dict,
    ) -> str:
        """
        Very simple fallback description if full OpenAI content+SEO fails.
        """
        os_text = phone_data.get('os', ' -')
        chipset = phone_data.get('chipset', ' -')
        ram = phone_data.get('ram_variants', ' -') or phone_data.get('ram', ' -')
        storage = phone_data.get('storage_variants', ' -') or phone_data.get('storage', ' -')
        display_summary = phone_data.get('display_summary', ' -') or phone_data.get('display_type', ' -')
        main_cam_short = phone_data.get('main_camera_short', ' -')
        selfie_specs = phone_data.get('selfie_camera_specs', ' -')
        battery_info = phone_data.get('battery_info', ' -')

        return (
            f"<p>{modelname} full specs at a glance – OS: {os_text}, "
            f"chipset: {chipset}, RAM: {ram}, storage: {storage}, "
            f"display: {display_summary}, main camera: {main_cam_short}, "
            f"selfie camera: {selfie_specs}, battery: {battery_info}.</p>"
        )


    # --------------------------------------------------------
    # CATEGORY UTILS
    # --------------------------------------------------------
    def fetch_categories_from_woocommerce(self):
        """
        Load ALL product categories from WooCommerce and build a slug -> id map.
        Handles pagination so we don't miss categories beyond the first 100.
        """
        self.categories_map = {}
        page = 1
        per_page = 100

        self.logger.info("[CATS] Fetching WooCommerce categories (paginated)...")

        while True:
            try:
                resp = self.wcapi.get(
                    "products/categories",
                    params={"per_page": per_page, "page": page}
                )
            except Exception as e:
                self.logger.error(f"[CATS] Error fetching categories page {page}: {e}")
                break

            if resp.status_code != 200:
                self.logger.error(
                    f"[CATS] Non-200 response when fetching categories page {page}: "
                    f"status={resp.status_code}, body={resp.text}"
                )
                break

            data = resp.json()
            if not data:
                # No more pages
                break

            for cat in data:
                slug = cat.get("slug")
                cid = cat.get("id")
                if slug and cid:
                    # If duplicate slug appears, last one wins (fine for our use case)
                    self.categories_map[slug] = cid

            self.logger.info(
                f"[CATS] Loaded {len(data)} categories from page {page} "
                f"(total slugs in map: {len(self.categories_map)})"
            )

            if len(data) < per_page:
                # Last page reached
                break

            page += 1

        self.logger.info(
            f"[CATS] Finished loading categories. Total distinct slugs: {len(self.categories_map)}"
        )

        # 🔍 Quick sanity check for key device-type slugs
        for slug in ("smartwatch", "tablets-prodcut-cat"):
            cid = self.categories_map.get(slug)
            self.logger.info("[CATS][CHECK] slug='%s' -> id=%s", slug, cid)

    def build_device_type_categories_for_new(self, name: str) -> list:
        """
        For NEW products (no old categories yet):
        - If the name looks like a smartwatch -> Smartwatch + [brand-smartwatch] if available
        - If it looks like a tablet/iPad/megapad/xpad -> Tablets + [brand-tablets-prodcut-cat] if available
        - Otherwise -> no device-type here (let Mobile Phones + brand stay in the existing logic)
        """
        if not name:
            return []

        name_lc = name.lower()

        mobile_slug = 'mobile-phones'
        smartwatch_slug = 'smartwatch'
        tablets_parent_slug = 'tablets-prodcut-cat'

        device_categories: list[dict] = []

        # 🕒 1) Smartwatch?
        is_watch = (
            'smartwatch' in name_lc
            or ' watch ' in f" {name_lc} "
            or name_lc.endswith(' watch')
            or name_lc.startswith('watch ')
        )

        # 🕒 2) Tablet / iPad / mega/xpad?
        is_tablet = (
            'tablet' in name_lc
            or ' tab ' in f" {name_lc} "
            or ' pad ' in f" {name_lc} "
            or 'megapad' in name_lc
            or 'xpad' in name_lc
            or 'ipad' in name_lc
        )

        # If not watch/tablet, return empty list.
        if not (is_watch or is_tablet):
            return device_categories

        # 🔍 Hybrid brand detection
        brand_base_slug = self.safe_guess_brand_base(name_lc)

        # ---- SMARTWATCH CASE ----
        if is_watch:
            # 1) Add Smartwatch parent
            sw_id = self.categories_map.get(smartwatch_slug)
            if sw_id:
                device_categories.append({
                    "id": sw_id,
                    "name": "Smartwatch",
                    "slug": smartwatch_slug
                })

            # 2) Add brand-specific Smartwatch child: [brand]-smartwatch
            if brand_base_slug:
                brand_sw_slug = f"{brand_base_slug}-smartwatch"
                brand_sw_id = self.categories_map.get(brand_sw_slug)
                if brand_sw_id:
                    device_categories.append({
                        "id": brand_sw_id,
                        "name": brand_base_slug.capitalize(),
                        "slug": brand_sw_slug
                    })
                else:
                    self.logger.debug(
                        f"[BRAND][SW] Brand smartwatch slug '{brand_sw_slug}' not found in categories_map."
                    )

            return device_categories

        # ---- TABLET / IPAD / MEGAPAD / XPAD CASE ----
        if is_tablet:
            # 1) Add Tablets parent
            tab_parent_id = self.categories_map.get(tablets_parent_slug)
            if tab_parent_id:
                device_categories.append({
                    "id": tab_parent_id,
                    "name": "Tablets",
                    "slug": tablets_parent_slug
                })
            else:
                self.logger.warning(
                    f"[BRAND][TAB] Tablets parent slug '{tablets_parent_slug}' not found in categories_map."
                )

            # 2) Add brand-specific Tablets child: [brand]-tablets-prodcut-cat
            if brand_base_slug:
                brand_tab_slug = f"{brand_base_slug}-tablets-prodcut-cat"
                brand_tab_id = self.categories_map.get(brand_tab_slug)
                if brand_tab_id:
                    device_categories.append({
                        "id": brand_tab_id,
                        "name": brand_base_slug.capitalize(),
                        "slug": brand_tab_slug
                    })
                else:
                    self.logger.debug(
                        f"[BRAND][TAB] Brand tablets slug '{brand_tab_slug}' not found in categories_map."
                    )

            return device_categories

        return device_categories

    def build_categories_for_product(self, modelname: str) -> list:
        """
        Backward-compatible wrapper for new products.

        Uses the same device-type logic as recategorization:
        - Tablets > [Brand Tablets child]
        - Smartwatch > [Brand Smartwatch child]
        - Otherwise: Mobile Phones > [Brand]
        """
        # Use your new device-type-aware logic for NEW products
        categories = self.build_device_type_categories_for_new(modelname)

        # Safety fallback: if nothing comes back, default to Mobile Phones
        if not categories:
            mobile_id = self.categories_map.get("mobile-phones", 143)
            return [{"id": mobile_id}]

        return categories

    # --------------------------------------------------------
    # RECATEGORIZATION LOGIC
    # --------------------------------------------------------
    def _normalize_category_list(self, cats):
        """
        Take a categories list (from Woo or our detector) and normalize to a set of IDs.
        """
        if not cats:
            return set()
        ids = []
        for c in cats:
            # Woo format usually: {"id": 143, "name": "Mobile Phones", "slug": "mobile-phones"}
            # Our detector also uses this shape.
            cid = c.get("id") if isinstance(c, dict) else None
            if cid:
                ids.append(int(cid))
        return set(ids)

    def _categories_equal(self, old_categories: list, new_categories: list) -> bool:
        """
        Compare two category lists ignoring order but matching by (id, slug).

        Used to quickly decide if the categories actually changed or not,
        so we don't waste API calls when OLD and NEW are effectively the same.
        """
        if not old_categories and not new_categories:
            return True
        if not old_categories or not new_categories:
            return False

        def normalize(cat: dict):
            cat_id = cat.get("id")
            cat_slug = (cat.get("slug") or "").strip().lower()
            return (cat_id, cat_slug)

        old_set = {normalize(c) for c in old_categories}
        new_set = {normalize(c) for c in new_categories}
        return old_set == new_set

    def is_watch_or_tablet_name(self, name: str) -> bool:
        """
        Return True only if the product name looks like:
        - a smartwatch, OR
        - a tablet / iPad / megapad / xpad

        We use this to *limit* recategorization so normal phones are never touched.
        """
        if not name:
            return False

        n = name.lower()
        padded = f" {n} "

        # ⌚ Smartwatch detection
        if "smartwatch" in n:
            return True
        if " watch " in padded:          # e.g. "redmi watch 6"
            return True
        if n.endswith("watch"):          # e.g. "smart watch"
            return True

        # 📱 Tablet detection
        # generic tablet words
        if "tablet" in n:
            return True
        if " tab " in padded:
            return True
        if " pad " in padded:
            return True

        # iPad-specific
        if "ipad" in n:
            return True

        # extra tablet-like naming you mentioned
        if "megapad" in n or "xpad" in n:
            return True

        return False

    def build_recategorized_categories(self, product_name: str, old_categories: list) -> list | None:
        """
        Build NEW category list for special device types:
        - Tablets: Tablets (parent) + [brand tablets child]
        - Smartwatch: Smartwatch (parent) + [brand smartwatch child]
        Mobile phones are left untouched (return None).

        Returns:
            - list of new category dicts if recategorization is needed
            - None if no change / unsupported type
        """
        if not product_name:
            return None

        name = product_name.lower()

        mobile_slug = 'mobile-phones'
        smartwatch_slug = 'smartwatch'
        tablets_parent_slug = 'tablets-prodcut-cat'
        android_tablets_slug = 'android-tablets-prodcut-cat'  # only as "device type" marker

        device_type_slugs = {mobile_slug, smartwatch_slug, tablets_parent_slug, android_tablets_slug}

        # 🔹 1) Detect brand from OLD categories, but normalize slug
        brand_slug_base = None
        brand_name = None

        for c in (old_categories or []):
            slug = c.get("slug")
            if not slug:
                continue

            # Skip device-type categories
            if slug in device_type_slugs:
                continue

            # Keep original for name, but normalize for base brand slug
            original_slug = slug

            # If this is already a brand-tablet category like "xiaomi-tablets-prodcut-cat"
            # strip the suffix to get "xiaomi" as the base.
            if slug.endswith("-tablets-prodcut-cat"):
                slug = slug[: -len("-tablets-prodcut-cat")]
            # If later you add brand smartwatch categories like "xiaomi-smartwatch"
            elif slug.endswith("-smartwatch"):
                slug = slug[: -len("-smartwatch")]
            elif slug.endswith("-smartwatch-prodcut-cat"):
                slug = slug[: -len("-smartwatch-prodcut-cat")]

            brand_slug_base = slug
            # Use the category name if present, otherwise the normalized slug
            brand_name = c.get("name", slug)
            break

        # Fallback: infer brand from first token of product name if still unknown
        if not brand_slug_base:
            first_token = name.split()[0]
            if first_token and len(first_token) >= 3:
                brand_slug_base = first_token
                brand_name = first_token.capitalize()

        if not brand_slug_base:
            self.logger.info(
                f"[RECAT] No brand detected for '{product_name}'. Leaving categories unchanged."
            )
            return None

        # 🔹 2) Detect TABLET
        is_tablet = (
            'tablet' in name
            or ' tab ' in f" {name} "
            or ' pad ' in f" {name} "
            or 'megapad' in name
            or 'xpad' in name
        )

        if is_tablet:
            tablets_id = self.categories_map.get(tablets_parent_slug)
            if not tablets_id:
                self.logger.warning(
                    f"[RECAT] Tablets category slug '{tablets_parent_slug}' not found; "
                    f"leaving categories unchanged for '{product_name}'."
                )
                return None

            new_cats = [
                {
                    "id": tablets_id,
                    "name": "Tablets",
                    "slug": tablets_parent_slug,
                }
            ]

            # 👉 Brand child under Tablets: [brand]-tablets-prodcut-cat
            brand_tablet_slug = f"{brand_slug_base}-tablets-prodcut-cat"
            brand_tablet_id = self.categories_map.get(brand_tablet_slug)

            if brand_tablet_id:
                new_cats.append({
                    "id": brand_tablet_id,
                    "name": brand_name,
                    "slug": brand_tablet_slug,
                })
            else:
                self.logger.warning(
                    f"[RECAT] Brand tablets category slug '{brand_tablet_slug}' not found "
                    f"for '{product_name}'. Using Tablets parent only."
                )

            return new_cats

        # 🔹 3) Detect SMARTWATCH (unchanged from last working version)
        is_smartwatch = (
            'smartwatch' in name
            or ' watch ' in f" {name} "
            or name.endswith('watch')
        )

        if is_smartwatch:
            smartwatch_id = self.categories_map.get(smartwatch_slug)
            if not smartwatch_id:
                self.logger.warning(
                    f"[RECAT] Smartwatch category slug '{smartwatch_slug}' not found; "
                    f"leaving categories unchanged for '{product_name}'."
                )
                return None

            new_cats = [
                {
                    "id": smartwatch_id,
                    "name": "Smartwatch",
                    "slug": smartwatch_slug,
                }
            ]

            # Try to find brand smartwatch category: slug containing brand + "smartwatch"
            brand_smart_slug = None
            brand_smart_id = None
            for slug, cid in self.categories_map.items():
                if brand_slug_base in slug and "smartwatch" in slug:
                    brand_smart_slug = slug
                    brand_smart_id = cid
                    break

            if brand_smart_id:
                new_cats.append({
                    "id": brand_smart_id,
                    "name": brand_name,
                    "slug": brand_smart_slug,
                })
            else:
                self.logger.warning(
                    f"[RECAT] No brand smartwatch category found for brand='{brand_slug_base}' "
                    f"and product '{product_name}'. Using Smartwatch parent only."
                )

            return new_cats

        # 🔹 4) Otherwise: leave mobiles & others as-is
        return None
    
    def run_recategorization_from_cache(self):
        """
        Iterate over product_cache and recategorize only:
        - smartwatches
        - tablets / iPad / megapad / xpad

        Uses build_recategorized_categories(...) for the new category list.
        Respects:
        - self.recat_preview (True = no API calls)
        - self.recat_limit   (max number of processed products)

        Writes a JSON audit file with:
        id, name, product_url, old_categories, new_categories, timestamp
        """

        preview = self.recat_preview
        limit = self.recat_limit
        total = len(self.product_cache)

        processed = 0
        updated = 0
        skipped = 0

        # 🧾 For end-of-run JSON + console audit
        updated_entries = []

        self.logger.info(
            f"[RECAT] Starting category recategorization over {total} cached products. "
            f"preview={preview}, limit={limit if limit is not None else 'no limit'}"
        )

        for idx, cached in enumerate(self.product_cache.values(), start=1):
            if limit is not None and processed >= limit:
                self.logger.info(f"[RECAT] Reached limit={limit}; stopping recategorization loop.")
                break

            processed += 1

            product_id = cached.get("id")
            name = (cached.get("name") or "").strip()
            old_categories = cached.get("categories") or []

            self.logger.info(
                f"[RECAT] Checking product #{idx}/{total}: "
                f"ID={product_id}, name='{name}'"
            )

            # 🔎 Only touch products that look like smartwatch / tablet / iPad / megapad / xpad
            if not self.is_watch_or_tablet_name(name):
                self.logger.info(
                    f"[RECAT] Skipping ID={product_id} ('{name}') - "
                    f"name does not look like a smartwatch/tablet/iPad."
                )
                skipped += 1
                continue

            # 🧠 Build NEW categories
            new_categories = self.build_recategorized_categories(name, old_categories)

            if new_categories is None:
                self.logger.info(
                    f"[RECAT] No category change for ID={product_id} ('{name}'). Skipping."
                )
                skipped += 1
                continue

            if self._categories_equal(old_categories, new_categories):
                self.logger.info(
                    f"[RECAT] No effective category change for ID={product_id} ('{name}'). Skipping."
                )
                skipped += 1
                continue

            # 🧾 Log OLD → NEW to console
            self.logger.info(
                f"[RECAT] '{name}' (ID={product_id}) categories will change:\n"
                f"   OLD: {old_categories}\n"
                f"   NEW: {new_categories}"
            )

            # Get product front-end URL from cache, if available
            product_url = (
                cached.get("permalink") or
                (cached.get("data") or {}).get("permalink")
            )

            # Common timestamp for each change (ISO format)
            ts = datetime.now().isoformat(timespec="seconds")

            updated_entries.append({
                "id": product_id,
                "name": name,
                "product_url": product_url,
                "old_categories": old_categories,
                "new_categories": new_categories,
                "timestamp": ts,
            })

            if preview:
                self.logger.info(
                    f"[RECAT][PREVIEW] Would update product ID={product_id} "
                    f"with new categories (no API call)."
                )
                updated += 1
                continue

            # ✅ Real API update
            try:
                self.wcapi.put(
                    f"products/{product_id}",
                    {"categories": new_categories}
                )
                self.logger.info(
                    f"[RECAT] Successfully updated categories for product ID={product_id}."
                )
                updated += 1
                self.cache_dirty = True
                cached["categories"] = new_categories
            except Exception as e:
                self.logger.error(
                    f"[RECAT] ERROR updating product ID={product_id} categories: {e}"
                )
                skipped += 1

        # 📋 End-of-run console audit
        if updated_entries:
            self.logger.info("[RECAT][AUDIT] Updated products in this run:")
            for entry in updated_entries:
                self.logger.info(
                    f"   • ID={entry['id']} | name='{entry['name']}'\n"
                    f"     URL: {entry['product_url']}\n"
                    f"     OLD: {entry['old_categories']}\n"
                    f"     NEW: {entry['new_categories']}\n"
                    f"     @ {entry['timestamp']}"
                )
        else:
            self.logger.info("[RECAT][AUDIT] No products required category changes in this run.")

        # 💾 Write JSON audit file (only if there were updates)
        if updated_entries:
            try:
                log_directory = "logs"
                if not os.path.exists(log_directory):
                    os.makedirs(log_directory)

                ts_label = datetime.now().strftime("%Y%m%d_%H%M%S")
                audit_path = os.path.join(
                    log_directory,
                    f"recat_audit_{ts_label}.json"
                )

                with open(audit_path, "w", encoding="utf-8") as f:
                    json.dump(updated_entries, f, ensure_ascii=False, indent=2)

                self.logger.info(
                    f"[RECAT][AUDIT] JSON audit file written: {audit_path}"
                )
            except Exception as e:
                self.logger.error(
                    f"[RECAT][AUDIT] Failed to write JSON audit file: {e}"
                )

        self.logger.info(
            f"[RECAT] Done. Processed={processed}, Updated={updated}, "
            f"Skipped={skipped}, Preview={preview}"
        )

    # --------------------------------------------------------
    # WC CACHE
    # --------------------------------------------------------
    def save_product_cache_to_file(self):
        """
        Writes the current product_cache to wc_cache/wc_products.json
        with a generated_at timestamp.
        """
        cache_dir = os.path.join(os.getcwd(), "wc_cache")
        os.makedirs(cache_dir, exist_ok=True)
        cache_file = os.path.join(cache_dir, "wc_products.json")

        # product_cache is a dict: (name, source_url) -> product dict
        all_products = list(self.product_cache.values())

        cache_payload = {
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "products": all_products
        }

        try:
            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(cache_payload, f, ensure_ascii=False, indent=2)
            self.logger.info(
                f"Saved updated WooCommerce products cache to {cache_file} "
                f"({len(all_products)} products)."
            )
        except Exception as e:
            self.logger.error(f"Failed to write WooCommerce cache file {cache_file}: {e}")

    def load_all_products(self, max_retries=3, retry_delay=5,
                        use_cache=True, refresh_cache=False):
        """
        Fetches all products from cache (wc_cache/wc_products.json) if available
        and not forced to refresh. Otherwise, fetches from WooCommerce API,
        saves to JSON cache (with timestamp), and builds product_cache.

        Cache file format (new):
        {
            "generated_at": "2025-11-19T03:21:45.123456Z",
            "products": [
                {
                    "name": "...",
                    "id": 123,
                    "source_url": "...",
                    "data": { ...full Woo product... }
                },
                ...
            ]
        }
        """
        self.logger.info(
            f"load_all_products called with use_cache={use_cache}, refresh_cache={refresh_cache}"
        )

        cache_dir = os.path.join(os.getcwd(), "wc_cache")
        os.makedirs(cache_dir, exist_ok=True)
        cache_file = os.path.join(cache_dir, "wc_products.json")

        # 1️⃣ Try loading from JSON cache if allowed & not refreshing
        if use_cache and not refresh_cache and os.path.exists(cache_file):
            try:
                self.logger.info(f"Loading WooCommerce products from cache: {cache_file}")
                with open(cache_file, 'r', encoding='utf-8') as f:
                    cache_data = json.load(f)

                # Backward compatibility:
                # - Old format: cache_data is a list of products
                # - New format: cache_data is dict with "generated_at" + "products"
                if isinstance(cache_data, list):
                    products_list = cache_data
                    generated_at = None
                elif isinstance(cache_data, dict):
                    products_list = cache_data.get("products", [])
                    generated_at = cache_data.get("generated_at")
                else:
                    self.logger.error(
                        f"Unexpected cache format in {cache_file}. "
                        f"Type: {type(cache_data)}. Falling back to API."
                    )
                    products_list = []
                    generated_at = None

                # Log timestamp info if available
                if generated_at:
                    self.logger.info(f"WooCommerce cache generated_at: {generated_at}")

                # Rebuild product_cache from cached list
                self.product_cache = {
                    (product.get('name', '').strip().lower(),
                        (product.get('source_url') or None)):
                    product
                    for product in products_list
                    if product.get('name') and product.get('id')
                }

                self.logger.info(
                    f"Loaded {len(self.product_cache)} products from JSON cache."
                )
                return
            except Exception as e:
                self.logger.error(
                    f"Failed to load cache from {cache_file}, falling back to API. Error: {e}"
                )

        # 2️⃣ Fetch from WooCommerce API (fresh)
        self.logger.info("Starting to load all WooCommerce products from API...")
        all_products = []
        per_page = 100
        page = 1

        while True:
            try:
                self.logger.debug(f"Fetching page {page} with {per_page} products per page...")
                response = self.wcapi.get('products', params={'per_page': per_page, 'page': page})

                if response.status_code != 200:
                    self.logger.error(
                        f"Failed to fetch products on page {page}. "
                        f"Status code: {response.status_code}"
                    )
                    break

                products = response.json()
                if not products:
                    self.logger.info(
                        f"No more products found. Completed fetching products up to page {page - 1}."
                    )
                    break

                for product in products:
                    if 'name' in product and 'id' in product:
                        meta_data = product.get('meta_data', [])
                        source_url = next(
                            (meta['value'] for meta in meta_data if meta.get('key') == 'source_url'),
                            None
                        )

                        all_products.append({
                            'name': product['name'].strip().lower(),
                            'id': product['id'],
                            'source_url': (source_url.strip().lower() if source_url else None),
                            'data': product
                        })

                self.logger.info(
                    f"Fetched {len(products)} products on page {page}. "
                    f"Total fetched so far: {len(all_products)}"
                )
                page += 1

            except Exception as e:
                self.logger.error(f"Error fetching products on page {page}: {e}")
                if max_retries > 0:
                    self.logger.info(
                        f"Retrying page {page} in {retry_delay} seconds... "
                        f"({max_retries} retries left)"
                    )
                    time.sleep(retry_delay)
                    max_retries -= 1
                    continue
                else:
                    self.logger.error("Maximum retry attempts reached. Stopping product fetch.")
                    break

        # 3️⃣ Build product_cache and write to JSON cache (with timestamp)
        if all_products:
            # Build in-memory cache
            self.product_cache = {
                (product['name'], product['source_url']): product
                for product in all_products
            }

            self.logger.info(
                f"Finished loading WooCommerce products. "
                f"Cached {len(self.product_cache)} products with source URLs."
            )

            # Save to JSON file for future runs, including generated_at timestamp
            cache_payload = {
                "generated_at": datetime.utcnow().isoformat() + "Z",
                "products": all_products
            }

            try:
                with open(cache_file, 'w', encoding='utf-8') as f:
                    json.dump(cache_payload, f, ensure_ascii=False, indent=2)
                self.logger.info(f"Saved WooCommerce products cache to {cache_file}")
            except Exception as e:
                self.logger.error(f"Failed to write WooCommerce cache file {cache_file}: {e}")
        else:
            self.logger.error("No products were loaded into the cache. Product fetch failed.")

    # --------------------------------------------------------
    # WC UPDATE UTILS
    # --------------------------------------------------------
    def update_wc_product_by_id(self, product_id: int, payload: dict, max_retries: int = 3, retry_delay: int = 5):
        """
        Safe wrapper around wcapi.put('products/{id}', payload).
        """
        for attempt in range(1, max_retries + 1):
            try:
                resp = self.wcapi.put(f"products/{product_id}", payload)
                if resp.status_code in (200, 201):
                    return resp.json()
                self.logger.error(
                    "Woo update failed for product %s (status=%s, body=%s)",
                    product_id, resp.status_code, resp.text
                )
            except Exception as e:
                self.logger.error(
                    "Exception updating product %s on attempt %s/%s: %s",
                    product_id, attempt, max_retries, e
                )
            if attempt < max_retries:
                self.logger.info(
                    "Retrying update for product %s in %s seconds...",
                    product_id, retry_delay
                )
                sleep(retry_delay)
        raise RuntimeError(f"Failed to update product {product_id} after {max_retries} attempts")

    # --------------------------------------------------------
    # SMALL HELPERS
    # --------------------------------------------------------
    def publish_price_page_draft_to_wordpress(
        self,
        model_name: str,
        year: int,
        price_result: Dict[str, Any],
    ) -> Optional[int]:
        """
        Create a WordPress DRAFT post for the price page using the generated
        HTML + SEO meta returned by generate_openai_price_page_content_and_seo().

        Returns:
            The new WordPress post ID on success, or None on failure.
        """

        self.logger.info(
            "publish_price_page_draft_to_wordpress() called for '%s' (%s)",
            model_name,
            year,
        )

        # --- 1) Basic safety checks ---
        if not hasattr(self, "wp_client") or self.wp_client is None:
            self.logger.error(
                "WP client is not initialized; cannot publish price page draft for '%s' (%s).",
                model_name,
                year,
            )
            return None

        html_content = price_result.get("price_page_html") or ""
        if not html_content:
            self.logger.error(
                "Empty price_page_html for '%s' (%s); skipping WordPress draft creation.",
                model_name,
                year,
            )
            return None

        # --- 2) Extract SEO/meta fields with sane fallbacks ---
        seo_title = price_result.get("seo_title") or f"{model_name} Price in the Philippines ({year})"
        url_slug = (price_result.get("url_slug") or "").strip()
        excerpt = price_result.get("excerpt") or ""
        post_category = price_result.get("post_category") or "Smartphone Prices"
        post_tags = price_result.get("post_tags") or []

        if not url_slug:
            self.logger.warning(
                "No URL slug provided for '%s' (%s); WordPress will auto-generate one.",
                model_name,
                year,
            )

        # --- 3) Build the WordPressPost object ---
        post = WordPressPost()
        post.title = seo_title
        post.content = html_content
        if url_slug:
            post.slug = url_slug
        post.post_status = "draft"
        post.excerpt = excerpt

        # Assign categories and tags by name
        post.terms_names = {
            "category": [post_category],
            "post_tag": post_tags,
        }

        # --- 4) Create the draft post via XML-RPC, with robust logging ---
        try:
            self.logger.info(
                "Attempting WP DRAFT for '%s' (%s): title='%s', slug='%s', category='%s', tags=%s",
                model_name,
                year,
                seo_title,
                url_slug,
                post_category,
                post_tags,
            )
            post_id = self.wp_client.call(NewPost(post))
            self.logger.info(
                "SUCCESS: Created WordPress DRAFT price page for '%s' (%s) with post_id=%s, slug='%s'",
                model_name,
                year,
                post_id,
                url_slug,
            )
            return post_id
        except Exception as e:
            self.logger.exception(
                "ERROR: Failed to create WordPress DRAFT price page for '%s' (%s). Exception: %s",
                model_name,
                year,
                e,
            )
            return None

    def test_price_page_generation(self) -> None:
        """
        Manual test helper for the price-page generator.

        Run from Python (no Scrapy command required) e.g.:

            from latestPhoneScraper import GsmArenaSpider
            spider = GsmArenaSpider(use_wc_cache='1', refresh_wc_cache='0', run_mode='latest', preview='1')
            spider.test_price_page_generation()

        This will:
        - Call OpenAI once for a sample phone
        - Print a preview of the HTML + SEO meta
        - Create a WordPress DRAFT post for the price page
        """

        # --- 1) Sample phone core data (normally scraped from GSMArena) ---
        model_name = "vivo V50"
        brand_name = "vivo"
        year = 2026
        product_id = 12345  # example WooCommerce product ID for testing

        phone_data = {
            "chipset": "Dimensity 8300",
            "os": "Android 15, FuntouchOS 15",
            "battery_info": "5000mAh battery with 80W fast charging",
        }

        # --- 2) Price context for the price page generator ---
        price_context: Dict[str, Any] = {
            # Price summary
            "base_price_text": "₱23,999",
            "ceiling_price_text": "₱27,999",
            "full_specs_label": "vivo V50 full specs and features page",

            # Variants (for the main price table)
            "variants": [
                {
                    "label": "Base Variant",
                    "storage_ram": "256 GB / 8 GB RAM",
                    "price_range_text": "₱23,999 – ₱24,999",
                },
                {
                    "label": "Higher Variant",
                    "storage_ram": "512 GB / 12 GB RAM",
                    "price_range_text": "₱25,999 – ₱27,999",
                },
            ],

            # Comparison rows (3-column table: Model | Price Range (PHP) | Key Strengths)
            "comparisons": [
                {
                    "model_name": "vivo V50",
                    "price_range_text": "₱23,999 – ₱27,999",
                    "key_strengths": "Balanced 5G performance; large battery; solid value for price",
                },
                {
                    "model_name": "Samsung Galaxy A56 5G",
                    "price_range_text": "₱24,990 – ₱27,990",
                    "key_strengths": "Polished software experience; reliable main camera; bright AMOLED display",
                },
                {
                    "model_name": "realme 13 Pro",
                    "price_range_text": "₱22,990 – ₱26,990",
                    "key_strengths": "Good gaming stability; fast charging; competitive pricing",
                },
            ],

            # Release + availability block
            "launch_date_announced": "Q2 2026 (expected)",
            "release_date_official": "",
            "status_label_year": "Expected to launch in 2026",
            "color_options_text": "Black, Blue, Mint Green",
            "sales_channels": [
                "vivo official online store",
                "vivo authorized retailers",
                "Major PH online marketplaces",
                "Carrier postpaid plans",
            ],

            # Segment / value framing
            "segment_label": "upper mid-range 5G smartphone",
            "segment_positioning_sentence": (
                "one of the stronger choices in its price segment for 2026, "
                "especially for buyers who want a balance of performance and battery life."
            ),
            "budget_ceiling_text": "₱30,000",

            # Related guides (plain text; will become <li> items)
            "related_guides": [
                "Best Phones 2026 – Philippines",
                "vivo Phones Price List Philippines 2026",
                "5G Mid-Range Phones with Strong Battery Life",
                "Smartphone Buying Guide for Filipino Shoppers",
            ],

            # SEO category + extra tags
            "post_category": "Smartphone Prices",
            "extra_tags": ["vivo phones", "5G midrange", "Dimensity 8300", "6000mAh battery"],
        }

        # --- 3) Call the price page generator method on this spider ---
        self.logger.info("Running test_price_page_generation() for %s %s", brand_name, model_name)

        result = self.generate_openai_price_page_content_and_seo(
            model_name=model_name,
            brand_name=brand_name,
            phone_data=phone_data,
            price_context=price_context,
            product_id=product_id,
            year=year,
        )

        # --- 4) Print a trimmed preview of the HTML + SEO meta ---
        html_preview = (result.get("price_page_html") or "")[:2000]

        print("\n================= PRICE PAGE HTML (first 2000 chars) =================\n")
        print(html_preview)
        print("\n================= SEO META FIELDS =================\n")
        print("Focus keyphrase :", result.get("focus_keyphrase"))
        print("SEO title       :", result.get("seo_title"))
        print("Meta description:", result.get("meta_description"))
        print("Excerpt         :", result.get("excerpt"))
        print("Image ALT       :", result.get("image_alt"))
        print("Image Title     :", result.get("image_title"))
        print("URL Slug        :", result.get("url_slug"))
        print("Post Category   :", result.get("post_category"))
        print("Post Tags       :", result.get("post_tags"))

        self.logger.info("Calling publish_price_page_draft_to_wordpress() from test_price_page_generation().")

        post_id = self.publish_price_page_draft_to_wordpress(
            model_name=model_name,
            year=year,
            price_result=result,
        )

        if post_id:
            print(f"\n✅ Created WordPress DRAFT price page with post_id={post_id}\n")
        else:
            print("\n⚠️ Failed to create WordPress DRAFT price page.\n")

        print("\n=====================================================================\n")

    def phone_exists_in_cache(self, phone_name):
        """
        Checks if any product with the given name exists in the cache.
        """
        if not phone_name:
            self.logger.error("Empty or None phone name passed to phone_exists_in_cache.")
            return False

        if not self.product_cache:
            self.logger.warning("Product cache is empty. You may need to call load_all_products first.")
            return False

        phone_name_key = phone_name.strip().lower()
        exists = any(name == phone_name_key for (name, src_url) in self.product_cache.keys())

        self.logger.info(json.dumps({
            "event": "cache_check",
            "phone_name": phone_name,
            "exists_in_cache": exists
        }))

        if not exists:
            self.logger.warning(f"Phone '{phone_name}' was not found in the product cache.")

        return exists

    def phone_exists_in_woocommerce(self, phone_name):
        """
        Look up a product in product_cache by name (case-insensitive).
        Returns the cached product summary dict or None.

        Cached value shape:
        {
            'name': '...',
            'id': 123,
            'source_url': '...',
            'data': { ...full Woo product... }
        }
        """
        if not phone_name:
            return None

        phone_name_lower = phone_name.strip().lower()

        # Find any products with that name
        matches = [
            product
            for (name, src_url), product in self.product_cache.items()
            if name == phone_name_lower
        ]

        if not matches:
            return None

        # Prefer one that already has a source_url
        product = next((p for p in matches if p.get('source_url')), matches[0])
        return product

    def get_status_from_wc_product(self, cached_product):
        """
        Extracts the 'Status' text from a cached WooCommerce product entry
        (from data.attributes where slug == 'pa_status' or id == 22).
        Returns a string (can be empty if not found).
        """
        data = cached_product.get('data') or {}
        attrs = data.get('attributes') or []

        for attr in attrs:
            slug = (attr.get('slug') or "").lower()
            attr_id = attr.get('id')

            if slug == 'pa_status' or attr_id == 22:
                options = attr.get('options') or []
                if options:
                    # GSMA style text like:
                    # "Rumored", "Coming soon. Expected 2026, Q1",
                    # "Available. Released 2025, November 18"
                    return options[0]
        return ""

    def is_upcoming_status(self, status_value: str) -> bool:
        """
        True if the device is not yet Available/Released:
        - contains 'rumored' or 'coming soon', OR
        - does NOT contain 'available' AND does NOT contain 'released'
        """
        s = (status_value or "").lower().strip()

        # Explicitly treat these as upcoming / not yet released
        if "rumored" in s or "coming soon" in s:
            return True

        # If we don't see "available" or "released", treat it as not yet released
        if "available" not in s and "released" not in s:
            return True

        # Otherwise (already available/released)
        return False

    def write_upcoming_audit(self, upcoming_entries, mode="preview"):
        """
        Write an audit JSON file listing upcoming/rumored devices that
        would be processed in UPCOMING mode.

        upcoming_entries: list of (name, src_url, status_text)
        mode: 'preview' or 'run'
        """
        logging_dir = os.path.join(os.getcwd(), "gsmarenaScraper", "logging")
        os.makedirs(logging_dir, exist_ok=True)

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        audit_file = os.path.join(
            logging_dir,
            f"upcoming_devices_{mode}_{timestamp}.json"
        )

        audit_payload = {
            "mode": mode,
            "run_mode": getattr(self, "run_mode", None),
            "preview": getattr(self, "preview", False),
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "count": len(upcoming_entries),
            "devices": [
                {
                    "name": name,
                    "status": status_text,
                    "source_url": src_url
                }
                for (name, src_url, status_text) in upcoming_entries
            ]
        }

        try:
            with open(audit_file, "w", encoding="utf-8") as f:
                json.dump(audit_payload, f, ensure_ascii=False, indent=2)
            self.logger.info(
                f"[UPCOMING AUDIT] Saved {len(upcoming_entries)} entries to {audit_file}"
            )
        except Exception as e:
            self.logger.error(f"Failed to write upcoming audit file: {e}")

    # --------------------------------------------------------
    # IMAGE HELPERS
    # --------------------------------------------------------
    def upload_webp_to_wordpress(self, file_path, file_name):
        """
        Uploads a WebP file to WordPress and returns the media ID and hosted URL without setting image metadata.
        """
        try:
            logging.info(f"Preparing to upload {file_name} to WordPress...")

            with open(file_path, 'rb') as file_data:
                # Prepare upload data
                data = {
                    'name': file_name,  # File name for the uploaded media
                    'type': 'image/webp',  # File type
                    'bits': file_data.read()  # File content
                }

            # Upload the file using WordPress XML-RPC
            response = self.wp_client.call(UploadFile(data))

            if 'id' in response and 'url' in response:
                media_id = response['id']
                hosted_url = response['url']
                logging.info(f"WebP file uploaded successfully. Media ID: {media_id}, Hosted URL: {hosted_url}")
                return media_id, hosted_url
            else:
                logging.error(f"Failed to upload WebP file. Response: {response}")
                return None, None

        except Exception as e:
            logging.error(f"Error during WebP file upload: {e}")
            return None, None

    def convert_image_to_webp(self, image_url, local_path="temp_upload"):
        try:
            os.makedirs(local_path, exist_ok=True)
            logging.info(f"Fetching image from URL: {image_url}")

            response = requests.get(image_url, timeout=10)
            response.raise_for_status()

            image = Image.open(BytesIO(response.content))
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGB")

            file_name = os.path.basename(image_url).rsplit('.', 1)[0] + ".webp"
            local_file_path = os.path.join(local_path, file_name)
            image.save(local_file_path, "WEBP", quality=85)
            logging.info(f"Image successfully converted and saved locally at: {local_file_path}")

            media_id, hosted_url = self.upload_webp_to_wordpress(local_file_path, file_name)
            if not media_id or not hosted_url:
                logging.error(f"Failed to upload WebP image for {file_name}.")
                return None, None

            logging.info(f"WebP image hosted at: {hosted_url} (Media ID: {media_id})")

            # Cleanup temporary file
            try:
                os.remove(local_file_path)
                logging.info(f"Deleted temporary file: {local_file_path}")
            except Exception as e:
                logging.warning(f"Failed to delete temporary file: {local_file_path}. Error: {e}")

            return media_id, hosted_url

        except Exception as e:
            logging.error(f"Error during WebP conversion and upload: {e}")
            return None, None

    # --------------------------------------------------------
    # XPATH / PARSE HELPERS
    # --------------------------------------------------------
    def extract_xpath(self, response, xpath_query):
        return response.xpath(xpath_query).get()
    
    def format_list(self, items):
        return "\n".join([item.strip() for item in items if item.strip()])

    def combine_values(self, value1, value2):
        return f"{value1}\n{value2}" if value1 and value2 else value1 or value2
    
    def combine_sim_values(self, value1, value2, separator=', '):
        if value1 and value2:
            combined = f"{value1}{separator}{value2}"
            return combined
        return value1 or value2

    def extract_combined_memory(self, response):
        internal_memory = self.extract_xpath(response, "//td[@class='nfo' and @data-spec='internalmemory']/text()")
        internal_memory_other = self.extract_xpath(response, "//td[@class='nfo' and @data-spec='memoryother']/text()")
        return self.combine_values(internal_memory, internal_memory_other)

    def extract_camera_info(self, response, spec):
        """
        Extracts camera info from GSMArena and returns:
        - camera_key: 'Single' / 'Dual' / 'Triple' / 'Quad' / etc.
        - camera_modules: single string with <br> separators for Woo attribute
        """
        # Raw text nodes from GSMArena
        raw_modules = response.xpath(
            f"//td[@class='nfo' and @data-spec='{spec}']//text()"
        ).getall()

        # Use your existing helper to clean/normalize
        camera_modules_str = self.format_list(raw_modules)

        # Split into logical lines (used for counting + key detection)
        lines = [line.strip() for line in camera_modules_str.splitlines() if line.strip()]

        # DEBUG: see exactly what lines we are working with
        self.logger.info(
            "[CAM_EXTRACT] spec=%s | lines=%r",
            spec,
            lines,
        )

        # ✅ Counting logic stays the same, just runs on cleaned `lines`
        camera_count = len([module for module in lines if 'MP' in module])
        has_yes_keyword = any('Yes' in module for module in lines)

        if camera_count == 1 or (camera_count == 0 and has_yes_keyword):
            camera_key = 'Single'
        elif camera_count == 2:
            camera_key = 'Dual'
        elif camera_count == 3:
            camera_key = 'Triple'
        elif camera_count == 4:
            camera_key = 'Quad'
        else:
            camera_key = f'{camera_count}-camera setup' if camera_count > 4 else 'No camera'

        # 🆕 Join for WooCommerce using <br> instead of newline
        camera_modules_with_br = "<br>".join(lines) if lines else ""

        # DEBUG: this is what will go into phone_data['main_camera_specs']
        self.logger.info(
            "[CAM_STRUCTURED] spec=%s | key=%r | joined=%r",
            spec,
            camera_key,
            camera_modules_with_br,
        )

        return camera_key, camera_modules_with_br

    def extract_main_camera(self, camera_specs):
        # Ensure camera_specs is a string or handle it if it's None
        if not camera_specs:
            return None  # Return None if camera_specs is None or empty

        # If it's a list, join the items into a single string
        if isinstance(camera_specs, list):
            camera_specs = ' '.join(camera_specs)

        # Regular expression to match "MP" and text until the first parentheses
        pattern = r'(\d+ MP[^()]*\([^)]*\))'

        # Find all matches of the pattern in the camera_specs string
        matches = re.findall(pattern, camera_specs)

        # If matches are found, return the formatted camera specs
        if matches:
            main_camera_short = ',\n'.join(matches)
            return main_camera_short

        # If no matches with parentheses, return the raw camera specs as a fallback
        return camera_specs

    def extract_release_date(self, status_text):
        """
        Extracts the release date from the status text in the format `YYYY, Month DD` and converts it to ISO 8601 format.
        If parsing fails, returns the current date in ISO 8601 format as a fallback.
        
        :param status_text: The status text containing the release date (e.g., "Available. Released 2024, November 27").
        :return: A string in ISO 8601 format (`YYYY-MM-DDTHH:MM:SS`).
        """
        try:
            # Regex pattern to extract year, month, and day
            match = re.search(r'(\d{4})(?:,\s*([A-Za-z]+)(?:\s+(\d{1,2}))?)?', status_text)
            if match:
                year = int(match.group(1))  # Extracted year
                month_name = match.group(2)  # Extracted month name (e.g., "November")
                day = match.group(3)  # Extracted day as a string (e.g., "27")

                # Convert month name to month number
                if month_name:
                    month = datetime.strptime(month_name, "%B").month  # Convert "November" to 11
                else:
                    month = 1  # Default to January if month is missing

                # Use the extracted day or default to the 1st
                day = int(day) if day else 1

                # Build the ISO 8601 date string
                release_date = f"{year:04d}-{month:02d}-{day:02d}T00:00:00"
                return release_date
            else:
                self.log(f"extract_release_date: No valid date found in status: {status_text}. Using current date.", level=logging.WARNING)
        except Exception as e:
            self.log(f"extract_release_date: Error occurred while parsing date: {e}. Using current date.", level=logging.ERROR)

        # Fallback to current date if extraction fails
        now = datetime.now()
        fallback_date = now.strftime("%Y-%m-%dT%H:%M:%S")
        return fallback_date

    def parse_internal_memory(self, internal_memory):
        storage_list = []
        ram_set = set()

        # Regular expression to match the storage and RAM values
        pattern = r'(\d+(?:GB|TB))\s*(\d+GB RAM)'
        
        # Find all storage and RAM pairs in the internal_memory string
        matches = re.findall(pattern, internal_memory)

        # Process each match and populate storage_list and ram_set
        for storage, ram in matches:
            if storage not in storage_list:  # Only add unique storage values
                storage_list.append(storage)
            ram_set.add(ram)  # Add RAM to set to ensure unique values

        # Sort the RAM values and return the storage and RAM
        sorted_ram = sorted(ram_set)

        return ', '.join(storage_list), ', '.join(sorted_ram)

    def generate_slug(self, phone_model):
        """Generate a custom slug by replacing special characters and ensuring it's URL-friendly."""
        # Convert to lowercase
        slug = phone_model.lower()

        # Replace specific characters like "+" with more readable alternatives
        slug = slug.replace("+", "-plus")

        # Replace spaces with hyphens
        slug = slug.replace(" ", "-")

        # Use regular expressions to remove any remaining special characters, keeping only alphanumeric characters and hyphens
        slug = re.sub(r'[^a-z0-9\-]', '', slug)

        # Replace multiple consecutive hyphens with a single one (in case of multiple spaces or special characters)
        slug = re.sub(r'-+', '-', slug)

        # Ensure the slug does not start or end with a hyphen
        slug = slug.strip('-')

        return slug

    def extract_release_year(self, status_text):
        """
        Extract the release year from the status text and ensure it's >= 2020.
        If the status contains "Rumored", return "Rumored" to indicate it should be processed as a new phone.
        Logs any errors or invalid data.

        :param status_text: The status text from which to extract the year.
        :return: The release year if it's >= 2020, "Rumored" if "Rumored" is present, otherwise None.
        """
        if not status_text:
            self.log("extract_release_year: No status text provided.", level=logging.WARNING)
            return None

        # Check if the status contains "Rumored"
        if "Rumored" in status_text:
            self.log(f"extract_release_year: Status contains 'Rumored'. Marking for processing as a new phone: {status_text}", level=logging.INFO)
            return "Rumored"

        try:
            # Regex pattern to capture the year in the status (e.g., "Available. Released 2024, July 24")
            match = re.search(r'(\d{4})', status_text)
            if match:
                year = int(match.group(1))

                # Check if the year is valid and >= 2020
                if year >= 2020:
                    return year
                else:
                    self.log(f"extract_release_year: Year {year} is less than 2020. Skipping.", level=logging.INFO)
                    return None
            else:
                # Log a warning if no year is found
                self.log(f"extract_release_year: No valid year found in status: {status_text}", level=logging.WARNING)
                return None
        except ValueError as ve:
            # Log an error if there is an issue converting the year to an integer
            self.log(f"extract_release_year: ValueError while extracting year from status: {status_text}. Error: {ve}", level=logging.ERROR)
            return None
        except Exception as e:
            # Catch any other exceptions and log the error
            self.log(f"extract_release_year: Unexpected error occurred while extracting year: {e}", level=logging.ERROR)
            return None

    # --------------------------------------------------------
    # START REQUESTS / MODES
    # --------------------------------------------------------
    def start_requests(self):
        # Ensure product_cache is initialized
        if not self.product_cache:
            self.logger.error("Failed to load WooCommerce products into the cache.")
        else:
            self.logger.info(f"Product cache loaded successfully. Cached {len(self.product_cache)} products.")

        self.log(
            f"phones_data initialized in start_requests: {hasattr(self, 'phones_data')}",
            level=logging.INFO
        )

        # 🧩 MODE 0: RECATEGORIZE FROM CACHE ONLY
        if getattr(self, "recategorize_from_cache", False):
            if self.recat_limit:
                self.logger.info(
                    f"[RECAT] Running recategorization from cache "
                    f"(preview={self.recat_preview}, limit={self.recat_limit})."
                )
            else:
                self.logger.info(
                    f"[RECAT] Running recategorization from cache "
                    f"(preview={self.recat_preview}, no limit)."
                )

            self.run_recategorization_from_cache()
            return  # 🚪 Do not proceed to normal scraping modes
        
        # ─────────────────────────────────────────
        # MODE 1: MANUAL URL MODE (file + CLI)
        # ─────────────────────────────────────────
        if self.run_mode == "manual":
            urls = self.manual_url_list or []

            self.logger.info(
                f"Starting spider in MANUAL URL MODE with {len(urls)} URLs. "
                f"preview={self.preview}"
            )

            # 🔍 PREVIEW / DRY-RUN: just log the URLs, do not crawl
            if self.preview:
                for idx, url in enumerate(urls):
                    self.logger.info(f"[PREVIEW] Would crawl manual URL #{idx+1}: {url}")
                return

            # 🚀 REAL RUN: crawl all manual URLs
            for idx, url in enumerate(urls):
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_phone_details,
                    meta={
                        'phone_name': None,  # will be detected in parse_phone_details
                        'index': idx,
                        'action': 'update',
                        'source_url': url
                    }
                )

        # ─────────────────────────────────────────
        # MODE 2: UPCOMING / RUMORED MODE
        #   - Uses Woo cache
        #   - Can run in preview (dry run) or real mode
        # ─────────────────────────────────────────
        elif self.run_mode == "upcoming":
            self.logger.info(
                f"Starting spider in UPCOMING MODE (preview={self.preview}). "
                f"Scanning WooCommerce cache for upcoming/rumored devices..."
            )

            upcoming_entries = []

            # product_cache: (name, source_url) -> { 'name', 'id', 'source_url', 'data': {...} }
            for cached in self.product_cache.values():
                name = cached.get("name")
                source_url = cached.get("source_url")

                if not source_url:
                    continue  # can't rescrape without source_url

                # Use your existing helpers
                status_text = self.get_status_from_wc_product(cached)
                if not self.is_upcoming_status(status_text):
                    continue

                upcoming_entries.append((name, source_url, status_text))

            self.logger.info(
                f"UPCOMING MODE: Found {len(upcoming_entries)} products with upcoming/rumored status."
            )

            if not upcoming_entries:
                self.logger.info("No upcoming/rumored devices found in cache. Exiting UPCOMING MODE.")
                return

            # 🧾 Always write an audit file (preview or run)
            mode_label = "preview" if self.preview else "run"
            self.write_upcoming_audit(upcoming_entries, mode=mode_label)

            # 🔍 PREVIEW / DRY-RUN: list what WOULD be updated, but don't crawl
            if self.preview:
                self.logger.info(
                    f"PREVIEW MODE ENABLED: {len(upcoming_entries)} devices matched upcoming/rumored status. "
                    f"No crawl/update will be performed. See audit file for details."
                )
                for idx, (name, src_url, status_text) in enumerate(upcoming_entries):
                    self.logger.info(
                        f"[PREVIEW ONLY] #{idx+1}: '{name}' "
                        f"(status='{status_text}', source_url='{src_url}')"
                    )
                return

            # 🚀 REAL RUN: queue all upcoming/rumored devices for full scrape+update
            self.logger.info(
                f"Queuing {len(upcoming_entries)} upcoming/rumored devices for scraping and WooCommerce update..."
            )

            for idx, (name, src_url, status_text) in enumerate(upcoming_entries):
                self.logger.info(
                    f"Queueing upcoming device: '{name}' "
                    f"(status='{status_text}', source_url='{src_url}')"
                )
                yield scrapy.Request(
                    url=src_url,
                    callback=self.parse_phone_details,
                    meta={
                        'phone_name': name,
                        'index': idx,
                        'action': 'update',
                        'source_url': src_url
                    }
                )
            return

        # ─────────────────────────────────────────
        # MODE 3: DEFAULT – LATEST DEVICES FROM GSMARENA HOMEPAGE
        # ─────────────────────────────────────────
        else:
            self.logger.info("Starting spider in LATEST MODE (GSMArena homepage latest devices).")
            yield scrapy.Request(url="https://www.gsmarena.com/", callback=self.parse)

    # --------------------------------------------------------
    # PARSE LATEST LIST
    # --------------------------------------------------------
    def parse(self, response):
        latest_phones = response.xpath(
            "//h4[contains(text(),'Latest devices')]/following-sibling::div//a[@class='module-phones-link']"
        )

        max_phones = self.limit
        for index, phone in enumerate(latest_phones):
            if max_phones is not None and index >= max_phones:
                self.logger.info(
                    "LATEST MODE: Reached limit=%s, stopping enqueue of latest devices.",
                    max_phones
                )
                break

            phone_url = phone.xpath('./@href').get()
            phone_name = phone.xpath('normalize-space(.//text()[last()])').get()

            phone_data = self.phone_exists_in_woocommerce(phone_name)

            full_url = response.urljoin(phone_url)

            if not phone_data:
                yield scrapy.Request(
                    url=full_url,
                    callback=self.parse_phone_details,
                    meta={'phone_name': phone_name, 'index': index, 'action': 'create'}
                )
                self.logger.info("Scraped and creating new phone: %s.", phone_name)
                self.scraped_phones += 1

            elif not phone_data.get('source_url'):
                yield scrapy.Request(
                    url=full_url,
                    callback=self.parse_phone_details,
                    meta={'phone_name': phone_name, 'index': index, 'action': 'update_source'}
                )
                self.logger.info("Updating source URL for phone: %s.", phone_name)
                self.scraped_phones += 1

            else:
                yield scrapy.Request(
                    url=full_url,
                    callback=self.parse_phone_details,
                    meta={'phone_name': phone_name, 'index': index, 'action': 'update'}
                )
                self.logger.info("Scraped and updating phone: %s.", phone_name)
                self.scraped_phones += 1

    # --------------------------------------------------------
    # PHONE DETAIL PARSE
    # --------------------------------------------------------
    def parse_phone_details(self, response):
        try:
            # --- Extract model name and source URL ---
            source_url = response.meta.get('source_url', response.url)
            modelname = self.extract_xpath(
                response,
                "//h1[@class='specs-phone-name-title' and @data-spec='modelname']/text()"
            )
            if not modelname:
                self.log_to_json("Model name is missing. Skipping phone.", "ERROR")
                return

            self.logger.info("[PARSE_START] %s | source=%s", modelname, source_url)

            # --- Combine SIM + Body info ---
            sim = self.extract_xpath(response, "//td[@class='nfo' and @data-spec='sim']/text()")
            body = self.extract_xpath(response, "//td[@class='nfo' and @data-spec='bodyother']/text()")
            sim_body_combined = self.combine_sim_values(sim, body, separator=', ')

            # --- Combine Battery Type + Charging Info ---
            battery_type = self.extract_xpath(
                response,
                "//td[@class='nfo' and @data-spec='batdescription1']/text()"
            )
            battery_charging = self.extract_xpath(
                response,
                "//td[@class='ttl']/a[text()='Charging']/../following-sibling::td[@class='nfo']/text()"
            )
            battery_info_combined = (
                f"{battery_type}, {battery_charging}"
                if battery_type and battery_charging
                else battery_type or battery_charging
            )

            # Safety: ensure string for regex
            battery_info_combined = battery_info_combined or ""

            # --- Extract numeric battery info using regex ---
            battery_capacity_match = re.search(r'(\d{3,5}\s?mAh)', battery_info_combined)
            power_rating_match = re.search(r'(\d{1,3}W(?:\s?\w+)?)', battery_info_combined)
            battery_capacity = battery_capacity_match.group(0) if battery_capacity_match else None
            power_rating = power_rating_match.group(0) if power_rating_match else None
            battery_info = (
                f"{battery_capacity}, {power_rating}"
                if battery_capacity and power_rating
                else battery_capacity or power_rating
            )

            # --- Extract Internal Memory (with other memory line merged) ---
            internal_memory = self.extract_combined_memory(response)

            # --- DEBUG: Log raw camera data ---
            raw_main_camera_data = response.xpath(
                "//td[@class='nfo' and @data-spec='cam1modules']//text()"
            ).getall()
            self.logger.info(
                "[CAM_RAW] %s | main=%r",
                modelname,
                raw_main_camera_data,
            )

            raw_selfie_camera_data = response.xpath(
                "//td[@class='nfo' and @data-spec='cam2modules']//text()"
            ).getall()
            self.logger.info(
                "[CAM_RAW] %s | selfie=%r",
                modelname,
                raw_selfie_camera_data,
            )

            # --- Parse main and selfie camera setups (structured helper) ---
            main_camera_key, main_camera_modules_formatted = self.extract_camera_info(
                response,
                'cam1modules'
            )
            self.logger.info(
                "[CAM_STRUCTURED] %s | main_key=%r | main_specs=%r",
                modelname,
                main_camera_key,
                main_camera_modules_formatted,
            )

            selfie_camera_key, selfie_camera_modules_formatted = self.extract_camera_info(
                response,
                'cam2modules'
            )
            self.logger.info(
                "[CAM_STRUCTURED] %s | selfie_key=%r | selfie_specs=%r",
                modelname,
                selfie_camera_key,
                selfie_camera_modules_formatted,
            )

            # 🔁 Fallback: if extract_camera_info fails / returns empty, use raw text
            if not main_camera_modules_formatted and raw_main_camera_data:
                cleaned_main = [t.strip() for t in raw_main_camera_data if t.strip()]
                main_camera_modules_formatted = "\n".join(cleaned_main) if cleaned_main else None
                self.logger.info(
                    "[CAMERA_FALLBACK] %s | using raw main camera text for specs: %r",
                    modelname,
                    main_camera_modules_formatted,
                )

            if not selfie_camera_modules_formatted and raw_selfie_camera_data:
                cleaned_selfie = [t.strip() for t in raw_selfie_camera_data if t.strip()]
                selfie_camera_modules_formatted = "\n".join(cleaned_selfie) if cleaned_selfie else None
                self.logger.info(
                    "[CAMERA_FALLBACK] %s | using raw selfie camera text for specs: %r",
                    modelname,
                    selfie_camera_modules_formatted,
                )

            # --- Extract simplified camera string for short description ---
            main_camera_short_desc = self.extract_main_camera(raw_main_camera_data)

            # --- Build phone data dictionary ---
            phone_data = {
                'modelname': modelname,
                'source_url': source_url,
                'technology': self.extract_xpath(
                    response,
                    "//td[@class='nfo']/a[@data-spec='nettech']/text()"
                ) or ' -',
                'announced': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='year']/text()"
                ) or ' -',
                'status': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='status']/text()"
                ) or ' -',
                'dimension': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='dimensions']/text()"
                ) or ' -',
                'weight': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='weight']/text()"
                ) or ' -',
                'build': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='build']/text()"
                ) or ' -',
                'sim_body_combined': sim_body_combined or ' -',
                'display_type': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='displaytype']/text()"
                ) or ' -',
                'display_size': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='displaysize']/text()"
                ) or ' -',
                'display_resolution': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='displayresolution']/text()"
                ) or ' -',
                'display_protection': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='displayprotection']/text()"
                ) or ' -',
                'os': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='os']/text()"
                ) or ' -',
                'chipset': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='chipset']/text()"
                ) or ' -',
                'cpu': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='cpu']/text()"
                ) or ' -',
                'gpu': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='gpu']/text()"
                ) or ' -',
                'memory_slot': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='memoryslot']/text()"
                ) or ' -',
                'internal_memory': internal_memory or ' -',
                'cam1_features': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='cam1features']/text()"
                ) or ' -',
                'cam1_video': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='cam1video']/text()"
                ) or ' -',
                'cam2_features': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='cam2features']/text()"
                ) or ' -',
                'cam2_video': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='cam2video']/text()"
                ) or ' -',
                'loudspeaker': self.extract_xpath(
                    response,
                    "//td[@class='ttl']/a[text()='Loudspeaker']/../following-sibling::td[@class='nfo']/text()"
                ) or ' -',
                '3_5mm_jack': self.extract_xpath(
                    response,
                    "//td[@class='ttl']/a[text()='3.5mm jack']/../following-sibling::td[@class='nfo']/text()"
                ) or ' -',
                'wlan': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='wlan']/text()"
                ) or ' -',
                'bluetooth': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='bluetooth']/text()"
                ) or ' -',
                'gps': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='gps']/text()"
                ) or ' -',
                'nfc': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='nfc']/text()"
                ) or ' -',
                'radio': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='radio']/text()"
                ) or ' -',
                'usb_type': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='usb']/text()"
                ) or ' -',
                'sensors': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='sensors']/text()"
                ) or ' -',
                'battery_type': battery_type,
                'battery_charging': battery_charging,
                'battery_info': battery_info,
                'colors': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='colors']/text()"
                ) or ' -',
                'models': self.extract_xpath(
                    response,
                    "//td[@class='nfo' and @data-spec='models']/text()"
                ) or ' -',
                'main_camera_setup': main_camera_key or ' -',
                'main_camera_specs': main_camera_modules_formatted or ' -',
                'selfie_camera_setup': selfie_camera_key or ' -',
                'selfie_camera_specs': selfie_camera_modules_formatted or ' -',
                'main_camera_short': main_camera_short_desc,
                'yoast_wpseo_title': modelname,
            }

            # 🔍 DEBUG: camera fields after parsing
            self.logger.info(
                "[CAM_DEBUG_PHONE_DATA] %s | setup=%r | specs=%r | short=%r",
                modelname,
                phone_data.get("main_camera_setup"),
                phone_data.get("main_camera_specs"),
                phone_data.get("main_camera_short"),
            )

            # --- Decide what to do: Update or Publish ---
            exact_key = (modelname.strip().lower(), source_url.strip().lower())
            no_source_key = (modelname.strip().lower(), None)

            if exact_key in self.product_cache:
                self.logger.info(
                    "Phone '%s' with matching source_url exists. Updating product...",
                    modelname,
                )
                self.update_phone_in_woocommerce(phone_data)
            elif no_source_key in self.product_cache:
                self.logger.info(
                    "Phone '%s' exists without source_url. Updating...",
                    modelname,
                )
                self.update_phone_in_woocommerce(phone_data)
            else:
                # Check release year
                release_year = self.extract_release_year(phone_data.get('status', ' -'))
                if release_year == "Rumored":
                    self.log(
                        f"Processing rumored phone '{modelname}' as new.",
                        level=logging.INFO
                    )
                elif not release_year or release_year < 2020:
                    self.log(
                        f"Skipping phone '{modelname}' due to old or invalid release year.",
                        level=logging.INFO
                    )
                    return

                # --- Fetch image and convert to WebP ---
                image_url = self.extract_xpath(
                    response,
                    "//div[@class='specs-photo-main']/a/img/@src"
                )
                if not image_url:
                    self.log_to_json(
                        f"No image URL found for '{modelname}'. Skipping phone.",
                        "ERROR"
                    )
                    return

                self.log_to_json(
                    f"Converting and uploading image for '{modelname}'...",
                    "INFO"
                )
                media_id, hosted_url = self.convert_image_to_webp(image_url)
                if not media_id or not hosted_url:
                    self.log_to_json(
                        f"Failed to process WebP image for '{modelname}'. Skipping phone.",
                        "ERROR"
                    )
                    return

                # --- Final publish if all checks pass ---
                phone_data['image_url'] = hosted_url
                phone_data['media_id'] = media_id
                self.publish_phone_to_woocommerce(phone_data)
                self.log_to_json(
                    f"Successfully published new phone: '{modelname}'",
                    "INFO"
                )

        except Exception as e:
            self.log_to_json(
                f"Error occurred while processing phone details for '{modelname}': {e}",
                "ERROR"
            )
       
    def recategorize_all_products_from_cache(self):
        """
        Loop through all products in wc_products.json, detect proper categories
        from product name, and update WooCommerce categories when needed.
        """
        if not getattr(self, "product_cache", None):
            self.logger.error("[RECAT] product_cache is empty. Did load_wc_product_cache() run?")
            return

        updated_count = 0
        skipped_same_count = 0
        error_count = 0

        for cache_key, product in self.product_cache.items():
            try:
                product_id = product.get("id")
                product_name = product.get("name") or product.get("post_title")

                if not product_id or not product_name:
                    self.logger.warning(f"[RECAT_SKIP] Missing id/name for cache_key={cache_key}")
                    continue

                old_cats = product.get("categories", [])
                new_cats = self.detect_device_categories(product_name)

                if not self._categories_changed(old_cats, new_cats):
                    skipped_same_count += 1
                    continue

                self.logger.info(
                    "[RECAT_DIFF] %s (ID %s) | old=%s -> new=%s",
                    product_name,
                    product_id,
                    [c.get("slug") for c in old_cats] if old_cats else [],
                    [c.get("slug") for c in new_cats] if new_cats else [],
                )

                if self.recat_preview:
                    # Just preview, don't push to Woo
                    continue

                # Build Woo payload: only IDs are needed
                payload = {
                    "categories": [{"id": c["id"]} for c in new_cats if c.get("id")]
                }

                # 🔧 use your existing Woo update helper
                self.update_wc_product_by_id(product_id, payload)

                # Update local cache in memory
                product["categories"] = new_cats
                updated_count += 1

            except Exception as e:
                error_count += 1
                self.logger.error(
                    "[RECAT_ERROR] cache_key=%s | error=%s",
                    cache_key,
                    e,
                    exc_info=True
                )

        self.logger.info(
            "[RECAT_SUMMARY] updated=%s | unchanged=%s | errors=%s",
            updated_count,
            skipped_same_count,
            error_count,
        )

        # Optionally re-save the cache file with new categories
        try:
            self.save_wc_product_cache()  # assuming you have this
            self.logger.info("[RECAT] Saved updated wc_products.json with new categories.")
        except Exception as e:
            self.logger.error(f"[RECAT] Failed to save updated wc_products.json: {e}")

    def _categories_changed(self, old_cats, new_cats) -> bool:
        return self._normalize_category_list(old_cats) != self._normalize_category_list(new_cats)

    def get_display_summary(self, phone_data):
        """
        Build a compact display summary like:
        '7.95 inches, Foldable LTPO AMOLED, 120Hz'
        from display_size + display_type.
        """
        modelname = phone_data.get("modelname", "UNKNOWN_MODEL")

        raw_size = phone_data.get("display_size") or ""
        raw_type = phone_data.get("display_type") or ""

        # --- Extract inches (from display_size, e.g. '7.95 inches, 2100 x 3040 pixels, 120Hz') ---
        inches_part = None
        m_inch = re.search(r'([\d\.]+)\s*(?:inch|inches|")', raw_size, re.IGNORECASE)
        if m_inch:
            inches_val = m_inch.group(1)
            inches_part = f"{inches_val} inches"

        # --- Extract main display type (first segment before comma, e.g. 'Foldable LTPO AMOLED') ---
        type_part = None
        if raw_type:
            type_part = raw_type.split(",")[0].strip()

        # --- Extract refresh rate (first 'xxxHz' found in type or size) ---
        hz_part = None
        m_hz = (re.search(r'(\d+)\s*Hz', raw_type, re.IGNORECASE) or
                re.search(r'(\d+)\s*Hz', raw_size, re.IGNORECASE))
        if m_hz:
            hz_val = m_hz.group(1)
            hz_part = f"{hz_val}Hz"

        # --- Combine final parts ---
        parts = [p for p in [inches_part, type_part, hz_part] if p]
        if parts:
            summary = ", ".join(parts)
        else:
            # Fallback: just keep original if parsing fails
            summary = raw_size or raw_type or " -"

        self.logger.info(
            "[DISPLAY_SUMMARY] %s | raw_size=%r | raw_type=%r | summary=%r",
            modelname, raw_size, raw_type, summary
        )
        return summary

    def record_healed_cache_entry(self, phone_name, old_key, new_key,
                                old_source_url, new_source_url, product_id):
        """
        Store a normalized audit record for cache entries that were 'healed'
        by attaching a source_url and remapping the cache key.
        """
        entry = {
            "phone_name": phone_name,
            "old_cache_key": list(old_key) if isinstance(old_key, tuple) else old_key,
            "new_cache_key": list(new_key) if isinstance(new_key, tuple) else new_key,
            "old_source_url": old_source_url,
            "new_source_url": new_source_url,
            "product_id": product_id,
            "timestamp": datetime.now().isoformat()
        }
        self.healed_cache_entries.append(entry)

    def find_wc_product_for_update(self, phone_name: str, source_url: str):
        """
        Try to find the WooCommerce product in the cache using:
        1) (normalized name, normalized source_url) key
        2) Fallback: same normalized name but missing/empty source_url,
        then 'heal' the cache by setting the new source_url and remapping the key.
        Returns: (cache_key, product_dict) or (None, None)
        """

        # Normalize like everywhere else
        name_key = (phone_name or "").strip().lower()
        url_key = (source_url or "").strip().lower()

        # 1) Exact (name, source_url) lookup
        cache_key = (name_key, url_key)
        prod = self.product_cache.get(cache_key)
        if prod:
            return cache_key, prod

        # 2) Fallback: name-only match with missing source_url
        name_only_matches = []
        for (n_key, u_key), candidate in list(self.product_cache.items()):
            if n_key == name_key and not candidate.get("source_url"):
                name_only_matches.append(((n_key, u_key), candidate))

        if not name_only_matches:
            # Nothing found at all
            return None, None

        if len(name_only_matches) > 1:
            # Ambiguous – log and bail out, don't guess
            self.logger.warning(
                f"[CACHE_HEAL_WARN] Multiple cache products share name '{phone_name}' "
                f"but none have source_url. Not auto-binding. Candidates keys: "
                f"{[k for (k, _) in name_only_matches]}"
            )
            return None, None

        # Exactly one candidate – heal it
        (old_key, prod) = name_only_matches[0]

        self.logger.info(
            f"[CACHE_HEAL] Found product '{phone_name}' in cache without source_url. "
            f"Attaching source_url='{source_url}' and remapping key "
            f"from {old_key} to {cache_key}."
        )

        fixed = dict(prod)
        fixed["source_url"] = url_key  # store normalized

        # Update cache keys
        del self.product_cache[old_key]
        self.product_cache[cache_key] = fixed
        self.cache_dirty = True

        return cache_key, fixed

    def extract_brand_from_name(self, product_name: str):
        """
        Very simple brand extractor:
        - Take the first word of the model name as the brand
        - Slugify it
        Example: 'Xiaomi Poco Pad M1' -> ('Xiaomi', 'xiaomi')
        """
        if not product_name:
            return None, None

        first = product_name.strip().split()[0]
        brand_name = first.strip()
        # very basic slugify
        slug = brand_name.lower()
        slug = slug.replace('&', 'and').replace('+', 'plus')
        slug = re.sub(r'[^a-z0-9\-]+', '-', slug)
        slug = re.sub(r'-+', '-', slug).strip('-')

        return brand_name, slug
        
    def validate_product_in_cache(self, phone_name, source_url):
        """
        Validates if a product with the given phone_name and source_url exists in the WooCommerce cache.

        :param phone_name: Name of the phone to check.
        :param source_url: Source URL to check.
        :return: True if both match in the cache, False otherwise.
        """
        key = (phone_name.strip().lower(), source_url.strip().lower())
        exists = key in self.product_cache
        self.logger.info(f"Validation for phone '{phone_name}' with source_url '{source_url}': Exists={exists}")
        return exists
    
    def detect_device_categories(self, modelname: str):
        """
        Detect device categories (Tablet / iPad / Smartwatch / Mobile Phones)
        based on the product name.
        """

        categories = []
        if not modelname:
            mobile_slug = 'mobile-phones'
            mobile_id = self.categories_map.get(mobile_slug, 143)
            categories.append({
                "id": mobile_id,
                "name": "Mobile Phones",
                "slug": mobile_slug
            })
            return categories  # ✅ no trailing comma

        name = modelname.lower()

        # Slugs from your actual store
        tablets_parent_slug = 'tablets-prodcut-cat'          # ID: 54601
        android_tablets_slug = 'android-tablets-prodcut-cat' # ID: 54603
        ipad_slug = 'ipad-tablets-prodcut-cat'               # child of Tablets
        smartwatch_slug = 'smartwatch'                       # ID: 39389
        mobile_slug = 'mobile-phones'                        # ID: 143

        # 1) iPad
        if 'ipad' in name:
            tablets_id = self.categories_map.get(tablets_parent_slug, 54601)
            categories.append({
                "id": tablets_id,
                "name": "Tablets",
                "slug": tablets_parent_slug
            })

            ipad_id = self.categories_map.get(ipad_slug)
            if ipad_id:
                categories.append({
                    "id": ipad_id,
                    "name": "iPad",
                    "slug": ipad_slug
                })
            else:
                self.logger.warning(
                    f"iPad category slug '{ipad_slug}' not found in categories_map."
                )

            return categories

        # 2) Smartwatch (handles 'watch' and 'smartwatch')
        if 'smartwatch' in name or ' watch ' in f" {name} " or name.endswith('watch'):
            sw_id = self.categories_map.get(smartwatch_slug, 39389)
            categories.append({
                "id": sw_id,
                "name": "Smartwatch",
                "slug": smartwatch_slug
            })
            return categories

        # 3) Non-iPad tablets
        if 'tablet' in name or ' tab ' in f" {name} " or ' pad ' in f" {name} ":
            tablets_id = self.categories_map.get(tablets_parent_slug, 54601)
            categories.append({
                "id": tablets_id,
                "name": "Tablets",
                "slug": tablets_parent_slug
            })

            android_id = self.categories_map.get(android_tablets_slug, 54603)
            categories.append({
                "id": android_id,
                "name": "Android",
                "slug": android_tablets_slug
            })

            return categories

        # 4) Fallback: Mobile Phones
        mobile_id = self.categories_map.get(mobile_slug, 143)
        categories.append({
            "id": mobile_id,
            "name": "Mobile Phones",
            "slug": mobile_slug
        })
        return categories   # ✅ list, not tuple

    def preload_categories(self):
        """Preload all WooCommerce categories and map them by name."""
        categories_response = self.wcapi.get('products/categories').json()
        
        # Create a dictionary to map category names to their IDs
        self.categories_map = {category['name'].lower(): category['id'] for category in categories_response}

        self.logger.info(f"Preloaded categories: {self.categories_map}")
    
    def create_category(self, brand_name):
        """Creates a new category for the given brand name in WooCommerce if it doesn't already exist."""

        # Check if the category already exists in the categories_map
        brand_slug = brand_name.lower().replace(' ', '-')  # Ensure we check the slug version
        if brand_slug in self.categories_map:
            self.logger.info(f"Category '{brand_name}' already exists with ID {self.categories_map[brand_slug]}.")
            return self.categories_map[brand_slug]

        # Prepare the category data for creation
        category_data = {
            'name': brand_name,  # The brand name becomes the category name
            'slug': brand_slug,  # Slugified version of the brand name
            'parent': 143  # Optional: Assign it under "Mobile Phones" (ID 143)
        }

        retry_attempts = 0
        max_attempts = 3

        while retry_attempts < max_attempts:
            try:
                # Send the request to WooCommerce to create the new category
                response = self.wcapi.post('products/categories', category_data).json()

                # Check if the category creation was successful
                if 'id' in response:
                    category_id = response['id']
                    self.logger.info(f"Category '{brand_name}' created with ID {category_id}.")
                    self.categories_map[brand_slug] = category_id  # Add to map for future use
                    return category_id
                elif response.get('code') == 'term_exists':
                    # Handle the case where the category already exists
                    category_id = response['data']['resource_id']
                    self.logger.warning(f"Category '{brand_name}' already exists with ID {category_id}.")
                    self.categories_map[brand_slug] = category_id  # Add to map for future use
                    return category_id
                else:
                    # Log the error and retry if possible
                    error_message = response.get('message', 'Unknown error')
                    self.logger.error(f"Failed to create category '{brand_name}'. Response: {error_message}")
                    retry_attempts += 1
                    if retry_attempts < max_attempts:
                        self.logger.info(f"Retrying category creation for '{brand_name}' (attempt {retry_attempts + 1}/{max_attempts})...")
                        continue
                    else:
                        self.log_to_json(f"Failed to create category '{brand_name}' after {max_attempts} attempts.", "ERROR")
                        return None

            except Exception as e:
                self.logger.error(f"Error creating category '{brand_name}': {e}")
                retry_attempts += 1
                if retry_attempts < max_attempts:
                    self.logger.info(f"Retrying category creation for '{brand_name}' (attempt {retry_attempts + 1}/{max_attempts})...")
                else:
                    self.logger.error(f"Failed to create category '{brand_name}' after {max_attempts} attempts.")
                    return None

        return None  # Return None if the category creation failed

    def publish_phone_to_woocommerce(self, phone_data, max_retries=2, retry_delay=5):
        """
        Publishes a phone as a WooCommerce product in draft status.
        Handles short description, attributes, category assignment, image linking, and SEO metadata.
        Retries on failure.
        """

        modelname = phone_data.get('modelname', 'Unknown Model')
        self.log(f"Preparing to publish phone: {modelname}", level=logging.DEBUG)

        # --- Parse short camera and memory specs ---
        main_camera_setup = phone_data.get('main_camera_setup', ' -')
        main_camera_specs = phone_data.get('main_camera_specs', ' -')
        main_camera_short_desc = self.extract_main_camera(phone_data.get('main_camera_short', ' -'))

        selfie_camera_setup = phone_data.get('selfie_camera_setup', ' -')
        selfie_camera_specs = phone_data.get('selfie_camera_specs', ' -')
        storage, ram = self.parse_internal_memory(phone_data.get('internal_memory', ' -'))

        display_summary = self.get_display_summary(phone_data)
        short_description = f'''
                <ul>
                    <li><strong>OS:</strong> {phone_data.get('os', ' -')}</li>
                    <li><strong>Chipset:</strong> {phone_data.get('chipset', ' -')}</li>
                    <li><strong>RAM:</strong> {ram}</li>
                    <li><strong>Storage:</strong> {storage}</li>
                    <li><strong>Display:</strong> {display_summary}</li>
                    <li><strong>Main Camera ({main_camera_setup}):</strong> {main_camera_short_desc or ' -'}</li>
                    <li><strong>Selfie Camera ({selfie_camera_setup}):</strong> {selfie_camera_specs or ' -'}</li>
                    <li><strong>Battery:</strong> {phone_data.get('battery_info', ' -')}</li>
                </ul>
                '''
        
        # --- Prepare WooCommerce attributes ---
        attributes = self.get_product_attributes(phone_data)
        for i, attr in enumerate(attributes):
            name = attr.get('name')
            options = attr.get('options', [])
            if not isinstance(name, str) or not all(isinstance(opt, str) for opt in options):
                self.logger.error(f"Invalid attribute at index {i}: {attr}. Skipping publish.")
                return

        # --- Assign categories (Device type + brand-specific category) ---
        brand = modelname.split()[0]
        phone_data['brand'] = brand
        brand_slug = brand.lower()

        # Brand category (Samsung, Apple, etc.)
        category_id = self.categories_map.get(brand_slug) or self.create_category(brand)
        if not category_id:
            self.log(f"Failed to create category for brand: {brand}", level=logging.ERROR)
            return

        # Device categories based on model name
        device_categories = self.detect_device_categories(modelname)

        # Safety fallback
        if not device_categories:
            device_categories = [{
                "id": 143,
                "name": "Mobile Phones",
                "slug": "mobile-phones"
            }]

        # Start with detected device categories (Mobile / Tablets / iPad / Smartwatch)
        categories = list(device_categories)

        # Add brand category as well
        categories.append({
            "id": category_id,
            "name": brand,
            "slug": brand_slug
        })

        # --- Validate required image data ---
        media_id = phone_data.get('media_id')
        image_url = phone_data.get('image_url')
        if not media_id or not image_url:
            self.logger.error(f"Missing image data for {modelname}. Cannot publish.")
            return

        # --- Prepare image metadata ---
        image_data = {
            "id": media_id,
            "alt": f"{modelname} Full Specs: A Detailed Overview",
            "caption": f"{modelname} Full Specs: A Detailed Overview",
            "description": f"{modelname} features and specifications."
        }

        # --- Assemble product data payload ---
        slug = self.generate_slug(modelname)
        permalink = f"https://gadgetph.com/{slug}/"
        release_date = self.extract_release_date(phone_data.get('status', ''))
        source_url = phone_data.get('source_url')

        if not source_url or not isinstance(source_url, str) or not source_url.startswith("http"):
            self.logger.error(f"Invalid source_url: {source_url}. Skipping product '{modelname}'.")
            return
        
        # Set release_date to current time in ISO 8601 UTC format
        now_date = datetime.utcnow().isoformat() + "Z"
        # categories_payload = self.build_categories_for_product(phone_name)
        categories_payload = self.build_categories_for_product(modelname)

        # 🔎 Brand guess (for CTAs and news page label)
        brand_name = self.guess_brand_from_modelname(modelname)

        # ✅ NEW: Ask OpenAI for long description + full SEO bundle
        ai_bundle = self.generate_openai_product_content_and_seo(
            modelname=modelname,
            brand_name=brand_name,
            phone_data=phone_data,
            slug=slug,
        )

        description_html = ai_bundle["description_html"]
        seo_title = ai_bundle["seo_title"]
        meta_description = ai_bundle["meta_description"]
        focus_keyphrase = ai_bundle["focus_keyphrase"]
        excerpt = ai_bundle["excerpt"]
        image_alt = ai_bundle["image_alt"]
        image_title = ai_bundle["image_title"]

        # ✅ Update image metadata using AI-generated text
        image_data = {
            "id": media_id,
            "alt": image_alt,
            "caption": image_title,
            "description": excerpt or image_title,
        }

        product_data = {
            "name": modelname,
            "slug": slug,
            "type": "simple",
            "status": "draft",
            "date_created": release_date,
            "permalink": permalink,
            "description": description_html,
            "short_description": short_description,
            "catalog_visibility": "visible",
            "categories": categories_payload,
            "images": [image_data],
            "attributes": attributes,
            "meta_data": [
                {"key": "_yoast_wpseo_title", "value": seo_title},
                {"key": "_yoast_wpseo_focuskw", "value": focus_keyphrase},
                {"key": "_yoast_wpseo_metadesc", "value": meta_description},
                {"key": "_wp_page_template", "value": "default"},
                {"key": "_rh_woo_product_layout", "value": "global"},
                {"key": "source_url", "value": source_url},
            ],
        }

        self.log(
            f"Product Data for '{modelname}': {json.dumps(product_data, indent=4)}",
            level=logging.DEBUG,
        )

        # --- Retry logic for WooCommerce POST ---
        for attempt in range(max_retries):
            try:
                response = self.wcapi.post("products", data=product_data)
                response.raise_for_status()
                if response.status_code == 201:
                    product_json = response.json()
                    posted_name = product_json.get('name', '').strip().lower()

                    if posted_name != modelname.strip().lower():
                        self.log(
                            f"Name mismatch after POST: expected '{modelname}', got '{posted_name}'",
                            level=logging.WARNING
                        )
                    else:
                        self.log(f"Phone '{modelname}' published successfully.", level=logging.INFO)

                    # ✅ Update in-memory product_cache
                    cache_key = (posted_name, source_url.strip().lower())
                    self.product_cache[cache_key] = {
                        'name': posted_name,
                        'id': product_json.get('id'),
                        'source_url': source_url.strip().lower(),
                        'data': product_json
                    }
                    self.cache_dirty = True  # mark cache as modified

                    if not any(p['name'] == modelname for p in self.successfully_published):
                        self.successfully_published.append({"name": modelname, "url": source_url})
                        self.published_phones += 1

                    self.log_phone_status(modelname, "success", phone_url=source_url)
                    return
                else:
                    self.log_to_json(f"Failed to publish '{modelname}'. Status: {response.status_code}, Response: {response.text}", "ERROR")

            except Exception as e:
                if self.phone_exists_in_woocommerce(modelname):
                    self.log(f"Timeout occurred, but '{modelname}' already exists. Marking as published.", level=logging.INFO)
                    if not any(p['name'] == modelname for p in self.successfully_published):
                        self.successfully_published.append({"name": modelname, "url": source_url})
                        self.published_phones += 1
                    self.log_phone_status(modelname, "success", phone_url=source_url)
                else:
                    self.errors_encountered += 1
                    self.log(f"Error publishing '{modelname}': {e}", level=logging.ERROR)
                    self.log_phone_status(modelname, "error", phone_url=source_url, error_message=str(e))

                if attempt < max_retries - 1:
                    self.log(f"Retrying '{modelname}' (Attempt {attempt + 2}/{max_retries})...", level=logging.INFO)
                    sleep(retry_delay)

        # --- All retries failed ---
        self.log(f"Failed to publish '{modelname}' after {max_retries} attempts.", level=logging.ERROR)
        self.log_phone_status(modelname, "error", phone_url=source_url, error_message="Max retry limit reached.")

    def update_phone_in_woocommerce(self, phone_data):
        """
        Updates an existing WooCommerce product with updated specs, short description,
        attributes, and Yoast SEO metadata. Adds source_url if missing.
        """

        product_name = (phone_data.get('modelname') or '').strip()
        if not product_name:
            self.logger.error("Product name is missing in phone_data. Skipping update.")
            return

        source_url = (phone_data.get('source_url') or '').strip()
        if not source_url:
            self.logger.error(f"source_url missing in phone_data for '{product_name}'. Skipping update.")
            return

        self.logger.info(f"Updating phone '{product_name}' in WooCommerce.")

        max_attempts = 2
        success = False

        for attempt in range(1, max_attempts + 1):
            try:
                # 🔍 Use the unified cache lookup + healing helper
                cache_key, product_summary = self.find_wc_product_for_update(product_name, source_url)

                if not product_summary:
                    self.logger.info(
                        f"Product '{product_name}' not found in cache "
                        f"(even after name-only fallback). Skipping update."
                    )
                    return

                product_id = product_summary.get('id')
                if not product_id:
                    self.logger.error(
                        f"Product ID missing for '{product_name}' in cache. Cannot proceed with update."
                    )
                    return

                # Full WooCommerce product JSON
                woo_data = product_summary.get('data') or {}

                existing_name = woo_data.get('name', '').strip().lower()
                existing_slug = woo_data.get('slug', '').strip().lower()
                expected_slug = self.generate_slug(product_name)

                if existing_name != product_name.strip().lower() or existing_slug != expected_slug:
                    self.logger.warning(
                        f"Slug/name mismatch for '{product_name}'. "
                        f"(existing_name='{existing_name}', existing_slug='{existing_slug}', "
                        f"expected_slug='{expected_slug}') Skipping update. Attempt {attempt}"
                    )
                    continue

                # Determine SEO focus keyword based on price availability
                price = woo_data.get('price') or woo_data.get('regular_price')
                phone_data['yoast_wpseo_focuskw'] = (
                    f"{product_name} Price and Specs" if price else f"{product_name} Specs"
                )

                # Existing meta (for Yoast)
                existing_meta = {
                    m['key']: m['value']
                    for m in woo_data.get('meta_data', [])
                    if 'key' in m
                }

                yoast_title = existing_meta.get(
                    '_yoast_wpseo_title',
                    f"{phone_data['yoast_wpseo_focuskw']}: A Detailed Overview"
                )
                yoast_desc = existing_meta.get(
                    '_yoast_wpseo_metadesc',
                    f"Compare {phone_data['yoast_wpseo_focuskw']}: OS, Chipset, Memory, "
                    f"Display, Camera, Battery, and more."
                )

                # Generate short description
                storage, ram = self.parse_internal_memory(phone_data.get('internal_memory', ' -'))
                display_summary = self.get_display_summary(phone_data)
                short_description = f"""
                <ul>
                    <li><strong>OS:</strong> {phone_data.get('os', ' -')}</li>
                    <li><strong>Chipset:</strong> {phone_data.get('chipset', ' -')}</li>
                    <li><strong>RAM:</strong> {ram}</li>
                    <li><strong>Storage:</strong> {storage}</li>
                    <li><strong>Display:</strong> {display_summary}</li>
                    <li><strong>Main Camera ({phone_data.get('main_camera_setup', ' -')}):</strong> {self.extract_main_camera(phone_data.get('main_camera_short', ' -'))}</li>
                    <li><strong>Selfie Camera ({phone_data.get('selfie_camera_setup', ' -')}):</strong> {phone_data.get('selfie_camera_specs', ' -')}</li>
                    <li><strong>Battery:</strong> {phone_data.get('battery_info', ' -')}</li>
                </ul>
                """
 
                # --- 🔍 NEW DEBUG: Check camera data before building attributes ---
                self.logger.info(
                    "[WC_ATTR_DATA] %s | phone_data.main_camera_specs=%r",
                    product_name,
                    phone_data.get("main_camera_specs"),
                )

                # --- Prepare attributes from phone_data ---
                attributes = self.get_product_attributes(phone_data)

                # 🔍 NEW DEBUG: What are we actually sending for Main Camera?
                main_cam_attr_payloads = [
                    a for a in attributes
                    if a.get("id") == 26 or a.get("slug") == "pa_main-camera"
                ]
                self.logger.info(
                    "[WC_ATTR_PRE] %s | main_cam_attr_payloads=%r",
                    product_name,
                    main_cam_attr_payloads,
                )

                update_data = {
                    'id': product_id,
                    'description': woo_data.get('description') or
                                f"OS: {phone_data.get('os', ' -')}, Chipset: {phone_data.get('chipset', ' -')}",
                    'short_description': short_description,
                    'attributes': attributes,
                    'meta_data': [
                        {'key': '_yoast_wpseo_title', 'value': yoast_title},
                        {'key': '_yoast_wpseo_focuskw', 'value': phone_data['yoast_wpseo_focuskw']},
                        {'key': '_yoast_wpseo_metadesc', 'value': yoast_desc},
                    ]
                }

                # Ensure source_url meta is present & consistent
                existing_source_url = None
                for meta in woo_data.get('meta_data', []):
                    if meta.get('key') == 'source_url':
                        existing_source_url = meta.get('value')
                        break

                if not existing_source_url:
                    self.logger.info(f"Adding missing source_url for '{product_name}'...")
                    update_data['meta_data'].append({'key': 'source_url', 'value': source_url})
                elif existing_source_url != source_url:
                    msg = (
                        f"source_url mismatch for '{product_name}':\n"
                        f" - Existing: {existing_source_url}\n"
                        f" - New: {source_url}\n"
                        "Existing will be retained to preserve data integrity."
                    )
                    self.logger.warning(msg)
                    self.log_to_json(msg, "WARNING")

                # Send update request
                response = self.wcapi.put(f'products/{product_id}', update_data)

                if response.status_code == 200:
                    updated_json = response.json()
                    self.logger.info(f"Phone '{product_name}' updated successfully.")

                    # 🔍 NEW DEBUG: See what WooCommerce actually saved for attributes
                    updated_attrs = updated_json.get('attributes', [])
                    main_cam_attr_after = [
                        a for a in updated_attrs
                        if a.get("id") == 26 or a.get("slug") == "pa_main-camera"
                    ]
                    self.logger.info(
                        "[WC_ATTR_POST] %s | main_cam_attr_after=%r",
                        product_name,
                        main_cam_attr_after,
                    )

                    self.successfully_updated.append({
                        "name": product_name,
                        "url": updated_json.get('permalink', '')
                    })

                    # ✅ Update in-memory cache entry
                    norm_name = product_name.strip().lower()
                    norm_url = source_url.strip().lower()
                    normalized_cache_key = (norm_name, norm_url)

                    if cache_key in self.product_cache:
                        self.product_cache[cache_key]['data'] = updated_json
                    else:
                        # In case the key shape changed, keep it consistent
                        self.product_cache[normalized_cache_key] = {
                            'name': norm_name,
                            'id': updated_json.get('id'),
                            'source_url': norm_url,
                            'data': updated_json
                        }

                    self.cache_dirty = True
                    success = True
                    break

                else:
                    self.logger.error(
                        f"Update failed for '{product_name}' (HTTP {response.status_code}). Attempt {attempt}"
                    )

            except Exception as e:
                self.logger.error(f"Unexpected error during update of '{product_name}': {e}")
                # loop will retry

        if not success:
            self.logger.error(f"Failed to update '{product_name}' after {max_attempts} attempts.")
            self.failed_phones.append(phone_data)

    def get_product_attributes(self, phone_data):
        """
        Generates the WooCommerce attributes array from phone_data using a centralized attribute map.
        Each attribute must include:
            - id: WooCommerce attribute ID
            - key: field in phone_data
            - name/slug: for reference
        Handles multi-lens cameras by splitting into multiple options.
        """

        ATTRIBUTE_MAP = [
            {"id": 65, "key": "technology", "name": "Network Technology", "slug": "pa_network-technology"},
            {"id": 77, "key": "announced", "name": "Launch", "slug": "pa_launch"},
            {"id": 22, "key": "status", "name": "Status", "slug": "pa_status"},
            {"id": 32, "key": "dimension", "name": "Body Dimension", "slug": "pa_body-dimension"},
            {"id": 33, "key": "weight", "name": "Body Weight", "slug": "pa_body-weight"},
            {"id": 69, "key": "build", "name": "Body Build", "slug": "pa_body-build"},
            {"id": 55, "key": "sim_body_combined", "name": "Body SIM", "slug": "pa_body-sim"},
            {"id": 35, "key": "display_type", "name": "Display Type", "slug": "pa_display-type"},
            {"id": 36, "key": "display_size", "name": "Display Size", "slug": "pa_display-size"},
            {"id": 37, "key": "display_resolution", "name": "Display Resolution", "slug": "pa_display-resolution"},
            {"id": 70, "key": "display_protection", "name": "Display Protection", "slug": "pa_display-protection"},
            {"id": 79, "key": "os", "name": "OS", "slug": "pa_operating-systemos"},
            {"id": 49, "key": "chipset", "name": "Chipset", "slug": "pa_chipset"},
            {"id": 80, "key": "cpu", "name": "CPU", "slug": "pa_central-processing-unitcpu"},
            {"id": 81, "key": "gpu", "name": "GPU", "slug": "pa_graphics-processing-unitgpu"},
            {"id": 38, "key": "memory_slot", "name": "Memory Card Slot", "slug": "pa_memory-card-slot"},
            {"id": 25, "key": "internal_memory", "name": "Internal Memory", "slug": "pa_internal-memory"},
            {"id": 26, "key": "main_camera_specs", "name": "Main Camera", "slug": "pa_main-camera"},
            {"id": 27, "key": "cam1_features", "name": "Main Camera Features", "slug": "pa_main-camera-features"},
            {"id": 28, "key": "cam1_video", "name": "Main Camera Video", "slug": "pa_main-camera-video"},
            {"id": 82, "key": "selfie_camera_specs", "name": "Selfie Camera", "slug": "pa_selfie-camera"},
            {"id": 83, "key": "cam2_features", "name": "Selfie Camera Features", "slug": "pa_selfie-camera-features"},
            {"id": 84, "key": "cam2_video", "name": "Selfie Camera Video", "slug": "pa_selfie-camera-video"},
            {"id": 42, "key": "loudspeaker", "name": "LoudSpeaker", "slug": "pa_loudspeaker"},
            {"id": 43, "key": "3_5mm_jack", "name": "3_5mm Speaker jack", "slug": "pa_3_5mm-speaker-jack"},
            {"id": 39, "key": "wlan", "name": "WLAN", "slug": "pa_wlan"},
            {"id": 40, "key": "bluetooth", "name": "Bluetooth", "slug": "pa_bluetooth"},
            {"id": 41, "key": "gps", "name": "GPS", "slug": "pa_gps"},
            {"id": 85, "key": "nfc", "name": "NFC", "slug": "pa_nfc"},
            {"id": 44, "key": "radio", "name": "Radio", "slug": "pa_radio"},
            {"id": 45, "key": "usb_type", "name": "USB", "slug": "pa_usb"},
            {"id": 46, "key": "sensors", "name": "Sensors", "slug": "pa_sensors"},
            {"id": 30, "key": "battery_type", "name": "Battery Type", "slug": "pa_battery-type"},
            {"id": 73, "key": "battery_charging", "name": "Battery Charging", "slug": "pa_battery-charging"},
            {"id": 47, "key": "colors", "name": "Colors", "slug": "pa_colors"},
            {"id": 56, "key": "models", "name": "Models", "slug": "pa_models"},
        ]

        attributes = []
        modelname = phone_data.get("modelname", "UNKNOWN_MODEL")

        for idx, attr in enumerate(ATTRIBUTE_MAP):
            key = attr["key"]
            value = phone_data.get(key, " -")

            if not (isinstance(value, str) and value.strip()):
                self.logger.debug(
                    "[WC_ATTR_SKIP] %s | key=%s slug=%s reason='empty or invalid value'",
                    modelname, key, attr["slug"]
                )
                continue

            # --- Special handling: split multi-lens MAIN camera into multiple options ---
            if key == "main_camera_specs":
                raw = value.strip()
                # split on <br> (from structured camera extraction) or line breaks if any
                lenses = [p.strip() for p in re.split(r"<br>|\\n", raw) if p.strip()]
                self.logger.info(
                    "[WC_ATTR_MAIN_CAMERA_SPLIT] %s | raw=%r | lenses=%r",
                    modelname, raw, lenses
                )

                attributes.append({
                    "id": attr["id"],
                    "name": attr["name"],
                    "slug": attr["slug"],
                    "position": idx,
                    "visible": True,
                    "variation": False,
                    "options": lenses,  # ONE option per lens
                })
                continue

            # --- Special handling: split multi-lens SELFIE camera into multiple options ---
            if key == "selfie_camera_specs":
                raw = value.strip()
                lenses = [p.strip() for p in re.split(r"<br>|\\n", raw) if p.strip()]
                self.logger.info(
                    "[WC_ATTR_SELFIE_CAMERA_SPLIT] %s | raw=%r | lenses=%r",
                    modelname, raw, lenses
                )

                attributes.append({
                    "id": attr["id"],
                    "name": attr["name"],
                    "slug": attr["slug"],
                    "position": idx,
                    "visible": True,
                    "variation": False,
                    "options": lenses,
                })
                continue

            # --- Default case: single-value attributes ---
            attributes.append({
                "id": attr["id"],
                "name": attr["name"],
                "slug": attr["slug"],
                "position": idx,
                "visible": True,
                "variation": False,
                "options": [value.strip()],
            })
            self.logger.debug(
                "[WC_ATTR_DEFAULT] %s | key=%s slug=%s value=%r",
                modelname, key, attr["slug"], value.strip()
            )

        return attributes

    def get_meta_data(self, phone_data):
        meta_data = []

        if 'yoast_wpseo_title' in phone_data:
            meta_data.append({
                'key': '_yoast_wpseo_title',
                'value': phone_data['yoast_wpseo_title'] or "N/A"
            })

        if 'yoast_wpseo_focuskw' in phone_data:
            meta_data.append({
                'key': '_yoast_wpseo_focuskw',
                'value': phone_data['yoast_wpseo_focuskw'] or "N/A"
            })
        
        if 'yoast_wpseo_metadesc' in phone_data:
            meta_data.append({
                'key': '_yoast_wpseo_metadesc',
                'value': phone_data['yoast_wpseo_focuskw'] or "N/A"
            })

        return meta_data
    
    # Log the success
    def log_phone_status(self, phone_name, status, phone_url=None, error_message=None):
        if status == "success":
            # Check if the phone is already in the list before appending
            if not any(p['name'] == phone_name for p in self.successfully_published):
                self.successfully_published.append({
                    "name": phone_name,
                    "url": phone_url if phone_url else "N/A"
                })
            self.published_phones += 1  # Increment the published phones counter
        elif status == "error":
            self.errors_encountered += 1
            self.log_error(phone_name, error_message, phone_url)

    # Log errors and append them to the failed_phones list
    def log_error(self, phone_name, error_message, phone_url=None):
        """
        Logs phone error details and appends them to the failed_phones list.
        """
        # Log the error message
        with open("scraping_summary.txt", "a") as f:
            f.write(f"Error publishing phone {phone_name}: {error_message}\n")
        
        # Append failed phone details to the failed_phones list
        self.failed_phones.append({
            "name": phone_name,
            "url": phone_url if phone_url else "N/A",  # Ensure there is always a value for URL
            "error": error_message
        })

    # During spider closure, save the successful publications to a JSON file
    def closed(self, reason):
        # Define the logging directory (either as an absolute or relative path)
        logging_dir = os.path.join(os.getcwd(), "gsmarenaScraper", "logging")
        
        # Ensure the logging directory exists
        os.makedirs(logging_dir, exist_ok=True)

        # Save successful published phones to a JSON file in the logging directory
        published_file = os.path.join(logging_dir, f"published_phones_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
        with open(published_file, 'w', encoding='utf-8') as f:
            json.dump(self.successfully_published, f, ensure_ascii=False, indent=4)

        # Save successfully updated phones to a JSON file in the logging directory
        updated_file = os.path.join(logging_dir, f"updated_phones_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
        with open(updated_file, 'w', encoding='utf-8') as f:
            json.dump(self.successfully_updated, f, ensure_ascii=False, indent=4)

        # Save failed phones for further reprocessing in the logging directory
        failed_file = os.path.join(logging_dir, f"failed_phones_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
        with open(failed_file, 'w', encoding='utf-8') as f:
            json.dump(self.failed_phones, f, ensure_ascii=False, indent=4)

        # Log the number of items in each file
        self.log(f"Successfully published phones {len(self.successfully_published)} saved to {published_file}", level=logging.INFO)
        self.log(f"Successfully updated phones {len(self.successfully_updated)} saved to {updated_file}", level=logging.INFO)
        self.log(f"Failed phones {len(self.failed_phones)} saved to {failed_file}", level=logging.INFO)

        # ✅ New: persist updated WooCommerce cache if needed
        if getattr(self, "cache_dirty", False):
            self.logger.info("Products were created/updated during this run. Saving updated WooCommerce cache...")
            self.save_product_cache_to_file()
        else:
            self.logger.info("No product changes detected; WooCommerce cache not updated.")
