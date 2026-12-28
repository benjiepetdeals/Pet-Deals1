"""Benjie's Daily Pet Deals: RSS feeds -> data/deals.json -> website, Telegram, Bluesky, Pinterest feed."""

import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from functools import cache
from pathlib import Path
from string import Template
from urllib.parse import quote_plus, unquote, urljoin, urlparse

import feedparser
import requests

from pins import animals_in, card_image, draw_pin

# ---------------------------------------------------------------------------
# SETTINGS: edit these
# ---------------------------------------------------------------------------

# Add more feeds here, one URL per line.
RSS_FEEDS = [
    "https://www.reddit.com/r/frugalpetowners/new/.rss",
    "https://slickdeals.net/newsearch.php?mode=frontpage&searcharea=deals&searchin=first&q=pet+OR+dog+OR+cat&rss=1",
    # These search all Slickdeals posts, so they find more than the front page.
    "https://slickdeals.net/newsearch.php?mode=search&searcharea=deals&searchin=first&q=dog&rss=1",
    "https://slickdeals.net/newsearch.php?mode=search&searcharea=deals&searchin=first&q=cat&rss=1",
]

# Feeds whose URL contains one of these are entirely about pets, so every entry
# is accepted. Entries from any other feed need a pet word in the title.
PET_ONLY_FEEDS = ("reddit.com/r/frugalpetowners",)

PET_WORDS = re.compile(
    r"\b(pets?|dogs?|cats?|pupp(?:y|ies)|kittens?|kitty|canine|feline|catnip|"
    r"litter box|cat litter|aquariums?|hamsters?|guinea pigs?|parakeets?|"
    r"greenies|milk-?bone|purina|petsafe|furminator)\b",
    re.IGNORECASE,
)
NOT_PET_WORDS = re.compile(r"\b(?:hot|corn|chili)[ -]dogs?\b|\bcat[ -]?\d\w*", re.IGNORECASE)

# Brand rule: never post these brands, whatever the product.
BLOCKED_BRANDS = re.compile(
    r"\b(blue buffalo|ol'? ?roy|rach(?:ae|e)l ray\w*|nutrish|freshpet|"
    r"royal canin|science diet|prescription diet|hill'?s (?:pet|science|prescription)|acana|orijen|origen|"
    # Purina and the brands it owns
    r"purina|pro plan|friskies|fancy feast|beggin'?|beneful|dentalife|alpo|dog chow|cat chow|tidy cats?)(?!\w)",
    re.IGNORECASE,
)
# Food and treats are posted only if they are from one of these brands.
APPROVED_FOOD_BRANDS = re.compile(
    r"\b(nulo|open farm|natural balance|rawz|koha|farmina|fromm|(?:the )?honest kitchen|simple food project|"
    r"k9 natural|feline natural|petcurean|go! solutions|now fresh|zignature|first ?mate|nutri ?source|"
    r"stella (?:&|and) chewy'?s?|nature'?s logic|taste of the wild|diamond (?:pet|naturals|care)|"
    r"instinct|square ?pet|bixbi|dr\.? marty'?s?|shep\w*d'?s?(?: boy)? farms?|ziwi|oc raw|oma'?s|raised right|"
    r"earth animal|green juju|unconditional|dr\.? harvey'?s?|new zealand (?:natural )?pet|woof (?:&|and) purr|"
    r"steve'?s real food|small ?batch|primal|humbl)(?!\w)",
    re.IGNORECASE,
)
FOOD_WORDS = re.compile(
    r"\b(food|treats?|kibble|biscuits?|cookies?|chews?|jerky|toppers?|broth|rawhide|bully sticks?|bones?|"
    r"greenies|milk-?bone|temptations|churu)\b",
    re.IGNORECASE,
)
# "Dog food bowl" and "chew toy" are not food.
NOT_FOOD_WORDS = re.compile(
    r"\b(bowls?|feeders?|containers?|storage|dispensers?|dispensing|puzzles?|toys?(?! breed)|mats?|scoops?)\b",
    re.IGNORECASE,
)

SITE_TITLE = "Benjie's Daily Pet Deals"
SITE_URL = "https://benjiepetdeals.github.io/Pet-Deals1/"  # must end with /

# To claim the website, Pinterest shows a tag like
# <meta name="p:domain_verify" content="abc123"/>. Put only the abc123 part here.
PINTEREST_VERIFY = "d9bbe6f79af453d620f30fd1718f82f3"

# Google Search Console shows a similar tag, named "google-site-verification".
GOOGLE_VERIFY = "3RZe55cn4jPLtw8LeeHh4Rt-gvRq-KO5faeuLsO6hsY"

# Follow buttons on the website. To add Telegram, use your public channel link.
FOLLOW_LINKS = {
    "Telegram": "https://t.me/DailyPetSteals",
    "Pinterest": "https://www.pinterest.com/BenjiePetDeals/",
    "Bluesky": "https://bsky.app/profile/benjiepetdeals.bsky.social",
    "Facebook": "https://www.facebook.com/people/Benjies-Daily-Pet-Deals/61598382980966/",
}

DISCLOSURE = "As an Amazon Associate I earn from qualifying purchases."
MAX_DEALS = 100
MAX_POSTS_PER_RUN = 20  # Telegram allows about 20 messages a minute per channel
MAX_BLUESKY_POSTS_PER_RUN = 5  # bursts of links look like spam there
SECONDS_BETWEEN_POSTS = 3
RETRY_POSTS_FOR = timedelta(hours=24)

# The daily "Top 5" goes out on the first run after this time (17:00 UTC is noon in New York).
ROUNDUP_HOUR_UTC = 17
ROUNDUP_SIZE = 5
ROUNDUP_MINIMUM = 3  # skip the day if there are fewer deals than this
ROUNDUP_MAX_AGE = timedelta(days=3)
ROUNDUP_NOTE = "Some prices need a coupon or Subscribe & Save."
# One guide goes out each week, on the first run after this time (15:00 UTC is 10 AM in New York).
GUIDE_HOUR_UTC = 15
GUIDE_EVERY = timedelta(days=7)

# "or" matters: an unset GitHub Secret arrives as an empty string.
AMAZON_TAG = (os.getenv("AMAZON_TAG") or "").strip() or "benjie13-20"
TELEGRAM_BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
BLUESKY_HANDLE = (os.getenv("BLUESKY_HANDLE") or "").strip()
BLUESKY_APP_PASSWORD = (os.getenv("BLUESKY_APP_PASSWORD") or "").strip()

ROOT = Path(__file__).resolve().parent
DEALS_FILE = ROOT / "data" / "deals.json"
ROUNDUP_FILE = ROOT / "data" / "roundup.json"
GUIDE_POSTS_FILE = ROOT / "data" / "guide_posts.json"
SITE_FILE = ROOT / "docs" / "index.html"
GUIDES_FOLDER = ROOT / "guides"
FEED_FILE = ROOT / "docs" / "feed.xml"
PINS_FOLDER = ROOT / "docs" / "pins"

USER_AGENT = "Mozilla/5.0 (compatible; PetDealsBot/1.0; RSS reader)"
TIMEOUT = 20


def warn(message):
    """Print a warning, highlighted on the run page when in GitHub Actions."""
    print(f"::warning::{message}" if os.getenv("GITHUB_ACTIONS") else f"WARNING: {message}")


# ---------------------------------------------------------------------------
# AMAZON LINKS
# ---------------------------------------------------------------------------

ASIN = r"(?:B[A-Z0-9]{9}|\d{9}[\dX])"
ASIN_ONLY = re.compile(ASIN)
ASIN_IN_PATH = re.compile(
    rf"/(?:dp(?:/product)?|gp/product(?:/glance)?|gp/aw/d|gp/offer-listing|exec/obidos/asin)/({ASIN})(?![A-Z0-9])",
    re.IGNORECASE,
)
# In document order: full links, short links, and the product ID Slickdeals
# puts on its Amazon links (their visible URL is only a redirect).
AMAZON_REFERENCE = re.compile(
    rf"""(?P<url>https?://(?:[a-z0-9-]+\.)*amazon\.com/[^\s"'<>\]]+)
       |(?P<short>https?://(?:www\.)?amzn\.to/[A-Za-z0-9]+)
       |data-aps-asin=["'](?P<asin>{ASIN})["']""",
    re.IGNORECASE | re.VERBOSE,
)


def affiliate_url(asin):
    return f"https://www.amazon.com/dp/{asin}?tag={AMAZON_TAG}"


def is_host(url, domain):
    host = (urlparse(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def asin_from_url(url):
    if not is_host(url, "amazon.com"):
        return None
    match = ASIN_IN_PATH.search(urlparse(url).path)
    return match.group(1).upper() if match else None


@cache
def resolve_short_link(url):
    """Follow an amzn.to link until it shows a product ID, without loading Amazon."""
    for _ in range(5):
        asin = asin_from_url(url)
        if asin:
            return asin
        if not (is_host(url, "amzn.to") or is_host(url, "amazon.com")):
            return None
        try:
            response = requests.head(
                url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, allow_redirects=False
            )
        except requests.RequestException as error:
            warn(f"Could not expand {url}: {type(error).__name__}")
            return None
        location = response.headers.get("Location")
        if not location:
            return None
        url = urljoin(url, location)
    return None


def find_asin(text):
    """Return the first Amazon product ID found in some text or HTML."""
    text = html.unescape(text)
    # The second pass finds links wrapped inside another URL (?url=https%3A%2F%2F...).
    for candidate in dict.fromkeys((text, unquote(text))):
        for match in AMAZON_REFERENCE.finditer(candidate):
            if match["asin"]:
                return match["asin"].upper()
            asin = asin_from_url(match["url"]) if match["url"] else resolve_short_link(match["short"])
            if asin:
                return asin
    return None


# ---------------------------------------------------------------------------
# FEEDS
# ---------------------------------------------------------------------------

MONEY = r"\$\d[\d,]*(?:\.\d{1,2})?"
# Skips "$5 off" and free-shipping minimums ("on $35+", "orders $35+", "over $35").
PRICE = re.compile(
    rf"(?<!\bon )(?<!\borders )(?<!\bover )(?:\bfrom\s+|\b\d+\s+for\s+)?{MONEY}(?![\d.,]*\d)(?!\s*off\b)",
    re.IGNORECASE,
)
VOTES = re.compile(r"Thumb Score:\s*\+?(-?\d+)")  # Slickdeals users' votes
DISCOUNT = re.compile(rf"(?:up to\s+)?(?:\d{{1,2}}%|{MONEY})\s+off\b", re.IGNORECASE)


def price_from_title(title):
    price, discount = PRICE.search(title), DISCOUNT.search(title)
    return " · ".join(m.group(0) for m in (price, discount) if m) or "See price"


def clean_title(raw):
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    text = " ".join(text.split())
    return text if len(text) <= 200 else text[:199].rstrip() + "…"


def is_pet_deal(title, feed_url):
    if any(part in feed_url for part in PET_ONLY_FEEDS):
        return True
    return bool(PET_WORDS.search(NOT_PET_WORDS.sub(" ", title)))


def follows_brand_rule(title):
    title = title.replace("’", "'")
    if BLOCKED_BRANDS.search(title):
        return False
    is_food = FOOD_WORDS.search(title) and not NOT_FOOD_WORDS.search(title)
    return not is_food or bool(APPROVED_FOOD_BRANDS.search(title))


def entry_time(entry, now):
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    published = datetime(*parsed[:6], tzinfo=timezone.utc) if parsed else now
    return min(published, now).isoformat(timespec="seconds")


def parse_feed(content, feed_url, now):
    # Sanitizing would strip data-aps-asin. It is safe to turn off because feed
    # HTML is only searched for links; it is never published.
    feed = feedparser.parse(content, sanitize_html=False)
    if feed.bozo and not feed.entries:
        raise ValueError("the response was not a readable feed")

    deals = []
    for entry in feed.entries:
        title = clean_title(entry.get("title"))
        if not title or not is_pet_deal(title, feed_url) or not follows_brand_rule(title):
            continue
        body = [entry.get("link", ""), entry.get("summary", "")]
        body += [part.get("value", "") for part in entry.get("content", [])]
        votes = VOTES.search("\n".join(body))
        asin = find_asin("\n".join(body))
        if not asin:
            continue
        deals.append(
            {
                "asin": asin,
                "title": title,
                "price_text": price_from_title(title),
                "amazon_url": affiliate_url(asin),
                "source": (urlparse(feed_url).hostname or feed_url).removeprefix("www."),
                "timestamp": entry_time(entry, now),
                "votes": int(votes.group(1)) if votes else 0,  # not saved; see main()
            }
        )
    print(f"{urlparse(feed_url).hostname}: {len(feed.entries)} entries, {len(deals)} Amazon pet deals")
    return deals


def fetch_deals(now):
    deals = []
    for feed_url in RSS_FEEDS:
        # One broken feed must never stop the others.
        try:
            response = requests.get(feed_url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
            response.raise_for_status()
            deals += parse_feed(response.content, feed_url, now)
        except Exception as error:
            warn(f"Skipped feed {feed_url}: {error}")
    return deals


# ---------------------------------------------------------------------------
# HISTORY
# ---------------------------------------------------------------------------


def load_deals():
    """Load history. A damaged file raises, because starting over would repost everything."""
    if not DEALS_FILE.exists():
        return []
    deals = json.loads(DEALS_FILE.read_text(encoding="utf-8"))
    for deal in deals:
        if not ASIN_ONLY.fullmatch(deal["asin"]):
            raise ValueError(f"Invalid ASIN in {DEALS_FILE}: {deal['asin']!r}")
        deal["amazon_url"] = affiliate_url(deal["asin"])  # follow AMAZON_TAG changes
    return deals


def write_file(path, text):
    """Write through a temporary file so a crash cannot leave a half-written one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def save_deals(deals):
    write_file(DEALS_FILE, json.dumps(deals, indent=2, ensure_ascii=False) + "\n")


def merge_deals(history, found):
    """Return (updated history, new deals), both newest first."""
    seen = {deal["asin"] for deal in history}
    new = []
    for deal in found:
        if deal["asin"] not in seen:
            seen.add(deal["asin"])
            new.append(deal)
    new.sort(key=lambda deal: deal["timestamp"], reverse=True)
    new = new[:MAX_DEALS]
    return (new + history)[:MAX_DEALS], new


# ---------------------------------------------------------------------------
# POSTING QUEUE, shared by Telegram and Bluesky
# ---------------------------------------------------------------------------


def mark_pending(channel, deals, new, now):
    """Queue new deals for a channel, and give up on ones that failed for a day."""
    key = f"{channel.lower()}_pending"
    for deal in new:
        deal[key] = now.isoformat(timespec="seconds")
    for deal in deals:
        if key in deal and now - datetime.fromisoformat(deal[key]) > RETRY_POSTS_FOR:
            del deal[key]
    save_deals(deals)


def send_pending(channel, deals, send, limit):
    """Post queued deals, oldest first. Failed ones stay queued for the next run."""
    key = f"{channel.lower()}_pending"
    queue = [deal for deal in reversed(deals) if key in deal]
    sent = failures = 0
    for index, deal in enumerate(queue[:limit]):
        if index:
            time.sleep(SECONDS_BETWEEN_POSTS)
        # Cleared just before each send, so an interrupted run never posts twice.
        since = deal.pop(key)
        save_deals(deals)
        if send(deal):
            sent += 1
            failures = 0
            continue
        deal[key] = since
        save_deals(deals)
        failures += 1
        if failures == 3:
            warn(f"Three {channel} failures in a row: check its secrets and permissions")
            break
    print(f"{channel}: {sent} posted, {len(queue) - sent} left for the next run")


# ---------------------------------------------------------------------------
# TELEGRAM
# ---------------------------------------------------------------------------


def telegram_message(deal):
    url = html.escape(deal["amazon_url"])
    return (
        f"🐾 <b>{html.escape(deal['title'], quote=False)}</b>\n\n"
        f"💰 {html.escape(deal['price_text'], quote=False)}\n\n"
        f'🛒 <a href="{url}">View Deal on Amazon</a>\n\n'
        f"#ad {DISCLOSURE}"
    )


def send_to_telegram(text, label, preview=True):
    """Return True when done with this message, False to try again next run."""
    # Never log the exception text or URL here: both contain the bot token.
    for attempt in range(2):
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": not preview,
                },
                timeout=TIMEOUT,
            )
        except requests.ReadTimeout:
            # It may have been delivered, and a missed post beats a double post.
            warn(f"Telegram did not confirm {label}; not retrying")
            return True
        except requests.RequestException as error:
            warn(f"Telegram unreachable for {label}: {type(error).__name__}")
            return False
        if response.ok:
            return True
        try:
            details = response.json()
        except ValueError:
            details = {}
        wait = (details.get("parameters") or {}).get("retry_after", 0)
        if response.status_code == 429 and attempt == 0 and 0 < wait <= 60:
            time.sleep(wait)
            continue
        break
    warn(f"Telegram rejected {label}: {response.status_code} {details.get('description', '')}")
    return False


def post_to_telegram(deals, new, now):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set: skipping Telegram")
        return
    mark_pending("Telegram", deals, new, now)
    send_pending("Telegram", deals, lambda deal: send_to_telegram(telegram_message(deal), deal["asin"]), MAX_POSTS_PER_RUN)


# ---------------------------------------------------------------------------
# BLUESKY
# ---------------------------------------------------------------------------

BLUESKY_API = "https://bsky.social/xrpc/"
BLUESKY_MAX_LENGTH = 300


def bluesky_login():
    """Return the session, or None if signing in failed."""
    handle = BLUESKY_HANDLE.lstrip("@")
    if "." not in handle:
        handle += ".bsky.social"
    try:
        response = requests.post(
            BLUESKY_API + "com.atproto.server.createSession",
            json={"identifier": handle, "password": BLUESKY_APP_PASSWORD},
            timeout=TIMEOUT,
        )
        if response.ok:
            return response.json()
        warn(f"Bluesky sign-in failed ({response.status_code}): check BLUESKY_HANDLE and BLUESKY_APP_PASSWORD")
    except requests.RequestException as error:
        warn(f"Bluesky unreachable: {type(error).__name__}")
    return None


def bluesky_record(deal, thumb=None):
    """Build the post: text with a clickable link and #ad tag, plus a link card."""
    button = "View Deal on Amazon"
    ending = f"\n\n💰 {deal['price_text']}\n\n🛒 {button}\n\n#ad {DISCLOSURE}"
    title, room = deal["title"], BLUESKY_MAX_LENGTH - len(ending) - 2
    if len(title) > room:
        title = title[: room - 1].rstrip() + "…"
    text = f"🐾 {title}{ending}"

    def facet(part, feature):
        # Search from the end, so a title with the same words cannot be matched.
        start = len(text[: text.rindex(part)].encode())
        return {"index": {"byteStart": start, "byteEnd": start + len(part.encode())}, "features": [feature]}

    card = {"uri": deal["amazon_url"], "title": product_name(deal["title"]), "description": f"{SITE_TITLE} #ad"}
    if thumb:
        card["thumb"] = thumb
    return {
        "$type": "app.bsky.feed.post",
        "text": text,
        "langs": ["en"],
        "facets": [
            facet(button, {"$type": "app.bsky.richtext.facet#link", "uri": deal["amazon_url"]}),
            facet("#ad", {"$type": "app.bsky.richtext.facet#tag", "tag": "ad"}),
        ],
        "embed": {"$type": "app.bsky.embed.external", "external": card},
    }


def send_to_bluesky(deal, session):
    """Return True when done with this deal, False to try again next run."""
    headers = {"Authorization": f"Bearer {session['accessJwt']}"}
    thumb = None
    try:
        response = requests.post(
            BLUESKY_API + "com.atproto.repo.uploadBlob",
            data=card_image(PINS_FOLDER / f"{deal['asin']}.png"),
            headers={**headers, "Content-Type": "image/png"},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        thumb = response.json()["blob"]
    except Exception as error:  # a post without a picture is still useful
        warn(f"No Bluesky picture for {deal['asin']}: {type(error).__name__}")
    return create_bluesky_post(bluesky_record(deal, thumb), session, deal["asin"])


def create_bluesky_post(record, session, label):
    # Each post needs its own time: profiles hide posts that share one.
    sent_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    try:
        response = requests.post(
            BLUESKY_API + "com.atproto.repo.createRecord",
            json={
                "repo": session["did"],
                "collection": "app.bsky.feed.post",
                "record": {**record, "createdAt": sent_at},
            },
            headers={"Authorization": f"Bearer {session['accessJwt']}"},
            timeout=TIMEOUT,
        )
    except requests.ReadTimeout:
        # It may have been posted, and a missed post beats a double post.
        warn(f"Bluesky did not confirm {label}; not retrying")
        return True
    except requests.RequestException as error:
        warn(f"Bluesky unreachable for {label}: {type(error).__name__}")
        return False
    if not response.ok:
        warn(f"Bluesky rejected {label}: {response.status_code} {response.text[:200]}")
    return response.ok


def post_to_bluesky(deals, new, now):
    """Post new deals and return the session, or None if Bluesky is not available."""
    if not (BLUESKY_HANDLE and BLUESKY_APP_PASSWORD):
        print("BLUESKY_HANDLE / BLUESKY_APP_PASSWORD not set: skipping Bluesky")
        return None
    mark_pending("Bluesky", deals, new, now)
    # Sign in even with nothing to post, so a wrong password shows up right away.
    session = bluesky_login()
    if session:
        print("Bluesky: signed in")
        send_pending("Bluesky", deals, lambda deal: send_to_bluesky(deal, session), MAX_BLUESKY_POSTS_PER_RUN)
    return session


# ---------------------------------------------------------------------------
# DAILY TOP 5
# ---------------------------------------------------------------------------


def telegram_roundup(picks):
    lines = [
        f'{number}. <a href="{html.escape(deal["amazon_url"])}">{html.escape(product_name(deal["title"]), quote=False)}</a>'
        f" ({html.escape(deal['price_text'], quote=False)})"
        for number, deal in enumerate(picks, 1)
    ]
    return (
        f"🏆 <b>Today's top {len(picks)} pet deals</b>\n\n" + "\n\n".join(lines) + "\n\n"
        f'{html.escape(ROUNDUP_NOTE)}\n🐾 <a href="{SITE_URL}">See all deals</a>\n\n#ad {DISCLOSURE}'
    )


def bluesky_roundup(picks):
    text, facets = f"🏆 Today's top {len(picks)} pet deals\n", []
    ending = f"\n\n#ad {DISCLOSURE}"
    room = (BLUESKY_MAX_LENGTH - len(text) - len(ending)) // len(picks)

    def add(part, feature):
        nonlocal text
        start = len(text.encode())
        text += part
        facets.append({"index": {"byteStart": start, "byteEnd": len(text.encode())}, "features": [feature]})

    for number, deal in enumerate(picks, 1):
        price = PRICE.search(deal["price_text"])
        price = f" {price.group(0)}" if price else ""
        start = f"\n{number}. "
        name, size = product_name(deal["title"]), room - len(start) - len(price)
        text += start
        add(name if len(name) <= size else name[: size - 1].rstrip(" ,(-") + "…",
            {"$type": "app.bsky.richtext.facet#link", "uri": deal["amazon_url"]})
        text += price
    text += "\n\n"
    add("#ad", {"$type": "app.bsky.richtext.facet#tag", "tag": "ad"})
    text += f" {DISCLOSURE}"
    card = {"uri": SITE_URL, "title": SITE_TITLE, "description": f"{ROUNDUP_NOTE} See every deal here."}
    return {
        "$type": "app.bsky.feed.post",
        "text": text,
        "langs": ["en"],
        "facets": facets,
        "embed": {"$type": "app.bsky.embed.external", "external": card},
    }


def pick_top_deals(deals, votes, used, now):
    """Return the most upvoted recent deals that were not in an earlier Top 5."""
    recent = [
        deal for deal in deals
        if deal["asin"] not in used and now - datetime.fromisoformat(deal["timestamp"]) <= ROUNDUP_MAX_AGE
    ]
    recent.sort(key=lambda deal: (votes.get(deal["asin"], 0), deal["timestamp"]), reverse=True)
    return recent[:ROUNDUP_SIZE]


def post_roundup(deals, votes, session, now):
    """Post the Top 5 once a day on each connected channel."""
    if now.hour < ROUNDUP_HOUR_UTC:
        return
    channels = {}
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        channels["Telegram"] = lambda picks: send_to_telegram(telegram_roundup(picks), "Top 5", preview=False)
    if session:
        channels["Bluesky"] = lambda picks: create_bluesky_post(bluesky_roundup(picks), session, "Top 5")
    if not channels:
        return

    state = json.loads(ROUNDUP_FILE.read_text(encoding="utf-8")) if ROUNDUP_FILE.exists() else {"used": []}
    today = now.date().isoformat()
    if state.get("date") != today:
        picks = pick_top_deals(deals, votes, state["used"], now)
        if len(picks) < ROUNDUP_MINIMUM:
            print(f"Top 5: only {len(picks)} fresh deals, so none today yet")
            return
        asins = [deal["asin"] for deal in picks]
        state = {"date": today, "picks": asins, "sent": [], "used": (asins + state["used"])[:MAX_DEALS]}
    by_asin = {deal["asin"]: deal for deal in deals}
    picks = [by_asin[asin] for asin in state["picks"] if asin in by_asin]

    for channel, send in channels.items():
        if channel in state["sent"] or not picks:
            continue
        # Recorded before sending, so an interrupted run never posts it twice.
        state["sent"].append(channel)
        write_file(ROUNDUP_FILE, json.dumps(state, indent=2) + "\n")
        if send(picks):
            print(f"{channel}: Top 5 posted")
        else:
            state["sent"].remove(channel)
            write_file(ROUNDUP_FILE, json.dumps(state, indent=2) + "\n")


# ---------------------------------------------------------------------------
# WEEKLY GUIDE
# ---------------------------------------------------------------------------


def guide_teaser(guide):
    return guide.get("post", guide["description"])


def telegram_guide(guide):
    return (
        f"📖 <b>{html.escape(guide['title'], quote=False)}</b>\n\n{html.escape(guide_teaser(guide), quote=False)}\n\n"
        f'🐾 <a href="{page_url(guide["file"])}">Read the guide</a>\n\n#ad {DISCLOSURE}'
    )


def bluesky_guide(guide):
    url, button = page_url(guide["file"]), "Read the guide"
    ending = f"\n\n🐾 {button}\n\n#ad {DISCLOSURE}"
    teaser, room = guide_teaser(guide), BLUESKY_MAX_LENGTH - len(ending) - 2
    if len(teaser) > room:
        teaser = teaser[: room - 1].rstrip() + "…"
    text = f"📖 {teaser}{ending}"

    def facet(part, feature):
        start = len(text[: text.rindex(part)].encode())
        return {"index": {"byteStart": start, "byteEnd": start + len(part.encode())}, "features": [feature]}

    return {
        "$type": "app.bsky.feed.post",
        "text": text,
        "langs": ["en"],
        "facets": [
            facet(button, {"$type": "app.bsky.richtext.facet#link", "uri": url}),
            facet("#ad", {"$type": "app.bsky.richtext.facet#tag", "tag": "ad"}),
        ],
        "embed": {
            "$type": "app.bsky.embed.external",
            "external": {"uri": url, "title": guide["title"], "description": guide["description"]},
        },
    }


def post_guide(session, now):
    """Share one guide a week on each connected channel, then start over after the last one."""
    guides = {guide["file"]: guide for guide in load_guides()}
    channels = {}
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        channels["Telegram"] = lambda guide: send_to_telegram(telegram_guide(guide), "guide", preview=False)
    if session:
        channels["Bluesky"] = lambda guide: create_bluesky_post(bluesky_guide(guide), session, "guide")
    if not guides or not channels:
        return

    state = json.loads(GUIDE_POSTS_FILE.read_text(encoding="utf-8")) if GUIDE_POSTS_FILE.exists() else {"used": []}
    if "date" not in state or now.date() - datetime.fromisoformat(state["date"]).date() >= GUIDE_EVERY:
        if now.hour < GUIDE_HOUR_UTC:
            return
        fresh = [name for name in guides if name not in state["used"]]
        used = state["used"] if fresh else []
        name = (fresh or list(guides))[0]
        state = {"date": now.date().isoformat(), "guide": name, "sent": [], "used": used + [name]}
    guide = guides.get(state["guide"])

    for channel, send in channels.items():
        if channel in state["sent"] or not guide:
            continue
        # Recorded before sending, so an interrupted run never posts it twice.
        state["sent"].append(channel)
        write_file(GUIDE_POSTS_FILE, json.dumps(state, indent=2) + "\n")
        if send(guide):
            print(f"{channel}: guide posted")
        else:
            state["sent"].remove(channel)
            write_file(GUIDE_POSTS_FILE, json.dumps(state, indent=2) + "\n")


# ---------------------------------------------------------------------------
# WEBSITE
# ---------------------------------------------------------------------------

PAGE = Template("""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title</title>
<meta name="description" content="$description">
<link rel="canonical" href="$canonical">
<meta property="og:title" content="$title">
<meta property="og:description" content="$description">
<meta property="og:url" content="$canonical">
$verify<link rel="alternate" type="application/rss+xml" title="$site" href="feed.xml">
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🐾</text></svg>">
<style>
:root { color-scheme: light dark; --page: #f4f7f5; --card: #fff; --ink: #17251f; --muted: #56665e; --line: #dbe4df; --brand: #14573f; --badge: #ffe3a6; --badge-ink: #4d3300; --button: #14573f; --button-ink: #fff; }
@media (prefers-color-scheme: dark) { :root { --page: #101714; --card: #19231f; --ink: #e8f0ec; --muted: #a3b3ab; --line: #2c3a34; --brand: #0d3b2b; --badge: #4a3a12; --badge-ink: #ffdf9b; --button: #8fd9b6; --button-ink: #0b2a1d; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink); font: 1rem/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.disclosure { margin: 0; padding: .65rem 1rem; background: var(--badge); color: var(--badge-ink); text-align: center; font-size: .9rem; font-weight: 600; }
.hero { padding: 2.25rem 1rem; background: var(--brand); color: #fff; text-align: center; }
.hero h1 { margin: 0; font-size: clamp(1.75rem, 6vw, 2.75rem); line-height: 1.15; text-wrap: balance; }
.hero p { margin: .5rem 0 0; }
nav { display: flex; flex-wrap: wrap; justify-content: center; gap: .5rem; padding: 1rem 1rem 0; }
nav a, .follow a { padding: .5rem 1rem; border: 1px solid var(--line); border-radius: 2rem; background: var(--card); color: var(--ink); text-decoration: none; font-weight: 600; }
nav a:hover, .follow a:hover { text-decoration: underline; }
nav a[aria-current] { background: var(--button); border-color: var(--button); color: var(--button-ink); }
.follow { padding: 0 1rem 2.5rem; text-align: center; }
.follow h2 { margin: 0 0 .75rem; font-size: 1.15rem; }
.follow p { display: flex; flex-wrap: wrap; justify-content: center; gap: .5rem; margin: 0; }
main { max-width: 72rem; margin: 0 auto; padding: 1.5rem 1rem 3rem; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 17rem), 1fr)); gap: 1rem; margin: 0; padding: 0; list-style: none; }
.card { display: flex; flex-direction: column; align-items: flex-start; gap: .75rem; padding: 1.25rem; background: var(--card); border: 1px solid var(--line); border-radius: .9rem; }
.card:target { outline: 3px solid var(--button); outline-offset: 2px; }
.badge { padding: .2rem .65rem; border-radius: .5rem; background: var(--badge); color: var(--badge-ink); font-weight: 700; }
.card h2 { margin: 0; font-size: 1.05rem; line-height: 1.4; overflow-wrap: anywhere; }
.card time { margin-top: auto; color: var(--muted); font-size: .875rem; }
.button { width: 100%; padding: .75rem 1rem; border-radius: .6rem; background: var(--button); color: var(--button-ink); text-align: center; text-decoration: none; font-weight: 700; }
.button:hover { text-decoration: underline; }
.button:focus-visible { outline: 3px solid var(--ink); outline-offset: 2px; }
.guide { max-width: 44rem; margin: 0 auto; padding: 1.5rem; background: var(--card); border: 1px solid var(--line); border-radius: .9rem; line-height: 1.65; }
.guide h2 { margin: 2rem 0 .5rem; font-size: 1.3rem; line-height: 1.3; }
.guide a:not(.button) { color: inherit; }
.guide li { margin: .35rem 0; }
.guide .lead { margin-top: 0; font-size: 1.125rem; }
.guide .button { display: inline-block; width: auto; margin: .5rem 0; }
.guide .table { overflow-x: auto; }
.guide table { width: 100%; border-collapse: collapse; }
.guide th, .guide td { padding: .6rem .75rem .6rem 0; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
.guide .note { margin: 2rem 0; padding: 1rem; border-radius: .6rem; background: var(--badge); color: var(--badge-ink); }
.guide .method { color: var(--muted); font-size: .9rem; }
.more { margin: 2.5rem 0 1rem; font-size: 1.3rem; text-align: center; }
.empty { padding: 3rem 1rem; text-align: center; color: var(--muted); }
footer p:last-child { max-width: 45rem; margin: 0 auto; padding: 1.25rem 1rem 2rem; text-align: center; color: var(--muted); font-size: .875rem; }
</style>
</head>
<body>
<header>
<p class="disclosure">$disclosure</p>
<div class="hero"><h1>$heading</h1><p>$tagline</p></div>
</header>
<nav aria-label="Deals">$nav</nav>
<main>
$content
</main>
$follow<footer>
<p class="disclosure">$disclosure</p>
<p>Prices and availability were accurate when each deal was posted and can change at any time. The price shown on Amazon at checkout applies.</p>
</footer>
</body>
</html>
""")

CARD = Template("""<li class="card" id="$asin">
<span class="badge">$price</span>
<h2>$title</h2>
<time datetime="$iso">$date</time>
<a class="button" href="$url" target="_blank" rel="nofollow sponsored noopener">View Deal on Amazon</a>
</li>""")


def render_card(deal):
    posted = datetime.fromisoformat(deal["timestamp"])
    values = {
        "asin": deal["asin"],
        "price": deal["price_text"],
        "title": deal["title"],
        "iso": deal["timestamp"],
        "date": f"{posted:%b} {posted.day}, {posted:%Y, %H:%M} UTC",
        "url": deal["amazon_url"],
    }
    return CARD.substitute({key: html.escape(value) for key, value in values.items()})


# File name, button, heading, tagline, search description, animal (None for all deals)
PAGES = [
    ("index.html", "All deals", SITE_TITLE, "Fresh finds for dogs, cats and the people who feed them.",
     "Fresh Amazon deals on dog, cat and pet supplies, updated automatically.", None),
    ("dogs.html", "Dogs", "Today's Dog Deals", "Food, treats, toys and gear for good dogs.",
     "Current Amazon deals on dog food, treats, toys, beds and gear, updated automatically.", "Dog"),
    ("cats.html", "Cats", "Today's Cat Deals", "Food, litter, toys and trees for picky cats.",
     "Current Amazon deals on cat food, litter, treats, toys and cat trees, updated automatically.", "Cat"),
]


def load_guides():
    """Read guides/*.html: a few "name: value" lines, a blank line, then the article."""
    guides = []
    for path in sorted(GUIDES_FOLDER.glob("*.html")):
        head, body = path.read_text(encoding="utf-8").split("\n\n", 1)
        guide = dict(line.split(": ", 1) for line in head.splitlines())
        guides.append({**guide, "file": f"guide-{path.name}", "body": body})
    return sorted(guides, key=lambda guide: int(guide.get("order", 99)))


def shop_button(match):
    """Turn {{shop:search words|button text}} into a tagged Amazon search link."""
    url = f"https://www.amazon.com/s?k={quote_plus(match[1])}&tag={AMAZON_TAG}"
    return (
        f'<p><a class="button" href="{html.escape(url)}" target="_blank" '
        f'rel="nofollow sponsored noopener">{html.escape(match[2])}</a></p>'
    )


def guide_content(guide, deals):
    """The article, followed by any current deals that match it."""
    body = re.sub(r"\{\{shop:([^|}]+)\|([^}]+)\}\}", shop_button, guide["body"])
    method = (
        "This guide is based on the published advice listed above. We haven't tested these products ourselves, "
        "and it isn't a substitute for advice from your vet. Amazon links are affiliate links."
    )
    content = f'<article class="guide">\n{body}<p class="method">{method}</p>\n</article>'
    # "deals" is optional: a guide without it shows no deals.
    pattern = guide.get("deals")
    related = [deal for deal in deals if pattern and re.search(pattern, deal["title"], re.IGNORECASE)][:6]
    if related:
        content += '\n<h2 class="more">Current deals</h2>\n<ul class="grid">\n'
        content += "\n".join(map(render_card, related)) + "\n</ul>"
    return content


def guide_list(guides):
    cards = "".join(
        f'<li class="card"><h2>{html.escape(g["title"])}</h2><p>{html.escape(g["description"])}</p>'
        f'<a class="button" href="{g["file"]}">Read the guide</a></li>\n'
        for g in guides
    )
    return f'<ul class="grid">\n{cards}</ul>'


def page_url(file_name):
    return SITE_URL if file_name == "index.html" else SITE_URL + file_name


def write_site(deals):
    """Write the deal pages, the guides and the sitemap for search engines."""
    # No "last updated" time here: it would force a commit on every run.
    tags = (("p:domain_verify", PINTEREST_VERIFY), ("google-site-verification", GOOGLE_VERIFY))
    verify = "".join(f'<meta name="{name}" content="{html.escape(code)}">\n' for name, code in tags if code)
    links = "".join(
        f'<a href="{html.escape(url)}" target="_blank" rel="noopener">{html.escape(name)}</a>'
        for name, url in FOLLOW_LINKS.items()
    )
    follow = f'<section class="follow"><h2>Never miss a deal</h2><p>{links}</p></section>\n' if links else ""
    sitemap = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")

    guides = load_guides()
    menu = [(file_name, button) for file_name, button, *_ in PAGES] + ([("guides.html", "Guides")] if guides else [])

    # File name, menu entry to highlight, heading, tagline, search description, content, last change
    pages = []
    for file_name, _, heading, tagline, description, animal in PAGES:
        shown = [deal for deal in deals if animal is None or animal in animals_in(deal["title"])]
        if shown:
            content = '<ul class="grid">\n' + "\n".join(map(render_card, shown)) + "\n</ul>"
        else:
            content = '<p class="empty">No deals yet. New ones appear here automatically, so check back soon.</p>'
        changed = max((deal["timestamp"] for deal in shown), default=None)
        pages.append((file_name, file_name, heading, tagline, description, content, changed))
    if guides:
        text = "Short, practical buying guides for dog and cat owners, with sources."
        pages.append(("guides.html", "guides.html", "Pet Buying Guides", text, text, guide_list(guides), None))
    for guide in guides:
        content = guide_content(guide, deals)
        pages.append(
            (guide["file"], "guides.html", guide["title"], guide["description"], guide["description"], content, None)
        )

    for file_name, active, heading, tagline, description, content, changed in pages:
        nav = ""
        for name, button in menu:
            current = ' aria-current="page"' if name == active else ""
            nav += f'<a href="{"./" if name == "index.html" else name}"{current}>{button}</a>'
        title = heading if heading == SITE_TITLE else f"{heading} | {SITE_TITLE}"
        page = PAGE.substitute(
            title=html.escape(title),
            site=html.escape(SITE_TITLE),
            heading=html.escape(heading),
            tagline=html.escape(tagline),
            description=html.escape(description),
            canonical=page_url(file_name),
            disclosure=html.escape(DISCLOSURE),
            verify=verify,
            nav=nav,
            follow=follow,
            content=content,
        )
        write_file(SITE_FILE.with_name(file_name), page)

        entry = ET.SubElement(sitemap, "url")
        ET.SubElement(entry, "loc").text = page_url(file_name)
        if changed:
            ET.SubElement(entry, "lastmod").text = changed

    ET.indent(sitemap)
    declaration = '<?xml version="1.0" encoding="UTF-8"?>\n'
    write_file(SITE_FILE.with_name("sitemap.xml"), declaration + ET.tostring(sitemap, encoding="unicode") + "\n")


# ---------------------------------------------------------------------------
# PINTEREST: docs/feed.xml and one image per deal
# ---------------------------------------------------------------------------


def product_name(title):
    """Reduce a deal title to the product: no prices, coupon codes or shipping notes."""
    parts = re.split(r"\||:\s", re.sub(r"\[[^\]]*\]", " ", title))
    names = [re.split(rf"{PRICE.pattern}|{MONEY}", part, maxsplit=1, flags=re.IGNORECASE)[0] for part in parts]
    name = re.sub(r"\s+at Amazon\s*$", "", max(names, key=len), flags=re.IGNORECASE).strip(" -–,*+~")
    if name.count("(") > name.count(")"):  # Slickdeals cuts long titles short
        name = name.rpartition("(")[0].strip()
    return name or title


def write_pinterest_feed(deals):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    for tag, text in (("title", SITE_TITLE), ("link", SITE_URL), ("description", f"Fresh pet deals. {DISCLOSURE}")):
        ET.SubElement(channel, tag).text = text

    for deal in deals:
        asin, name = deal["asin"], product_name(deal["title"])
        image = PINS_FOLDER / f"{asin}.png"
        if not image.exists():
            draw_pin(image, asin, name, SITE_TITLE, SITE_URL.removeprefix("https://").rstrip("/"))
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = name[:100]  # Pinterest's limit
        # "?deal=" gives each Pin its own address; "#" scrolls to the deal's card.
        ET.SubElement(item, "link").text = f"{SITE_URL}?deal={asin}#{asin}"
        ET.SubElement(item, "description").text = (
            f"{name}. See today's price and more daily deals for dogs and cats. #ad {DISCLOSURE}"
        )
        ET.SubElement(item, "guid", isPermaLink="false").text = asin
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.fromisoformat(deal["timestamp"]))
        ET.SubElement(
            item, "enclosure", url=f"{SITE_URL}pins/{asin}.png", type="image/png", length=str(image.stat().st_size)
        )
    ET.indent(rss)
    write_file(FEED_FILE, ET.tostring(rss, encoding="unicode", xml_declaration=False) + "\n")

    current = {deal["asin"] for deal in deals}
    for image in PINS_FOLDER.glob("*.png"):
        if image.stem not in current:
            image.unlink()


# ---------------------------------------------------------------------------


def main():
    now = datetime.now(timezone.utc)
    # Checking old deals too means a change to the brand rule cleans up the website.
    history = [deal for deal in load_deals() if follows_brand_rule(deal["title"])]
    found = fetch_deals(now)
    # Votes change all the time, so saving them would force a commit on every run.
    votes = {}
    for deal in found:
        votes[deal["asin"]] = max(deal.pop("votes"), votes.get(deal["asin"], 0))
    deals, new = merge_deals(history, found)
    # Save and publish first, so a posting problem never holds up the website.
    save_deals(deals)
    write_site(deals)
    print(f"{len(new)} new deals, {len(deals)} on the website")
    try:
        write_pinterest_feed(deals)
    except Exception as error:  # never let Pinterest hold up posting
        warn(f"Pinterest feed not updated: {error}")
    post_to_telegram(deals, new, now)
    session = post_to_bluesky(deals, new, now)
    post_roundup(deals, votes, session, now)
    post_guide(session, now)


if __name__ == "__main__":
    sys.exit(main())
