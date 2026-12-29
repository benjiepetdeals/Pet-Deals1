import json
import re
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot

NOW = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
A, B = "B0ABCDEFG1", "B0ABCDEFG2"


def deal(asin=A, title="Dog bed $20", **extra):
    return {"asin": asin, "title": title, "amazon_url": bot.affiliate_url(asin),
            "source": "test", "timestamp": NOW.isoformat(), **extra}


def reply(status=200, body=None, headers=None):
    return SimpleNamespace(status_code=status, ok=status < 400, headers=headers or {}, json=lambda: body or {})


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "DEALS_FILE", tmp_path / "data/deals.json")
    monkeypatch.setattr(bot, "SITE_FILE", tmp_path / "docs/index.html")
    monkeypatch.setattr(bot, "ROUNDUP_FILE", tmp_path / "data/roundup.json")
    monkeypatch.setattr(bot, "GUIDE_POSTS_FILE", tmp_path / "data/guide_posts.json")
    monkeypatch.setattr(bot, "FEED_FILE", tmp_path / "docs/feed.xml")
    monkeypatch.setattr(bot, "PINS_FOLDER", tmp_path / "docs/pins")
    monkeypatch.setattr(bot, "AMAZON_TAG", "benjie13-20")
    monkeypatch.setattr(bot, "TELEGRAM_BOT_TOKEN", "SECRET")
    monkeypatch.setattr(bot, "TELEGRAM_CHAT_ID", "@chan")
    monkeypatch.setattr(bot, "BLUESKY_HANDLE", "")
    monkeypatch.setattr(bot, "BLUESKY_APP_PASSWORD", "")
    monkeypatch.setattr(bot.time, "sleep", lambda _: None)

    def no_network(*args, **kwargs):
        raise AssertionError("unexpected network call")

    for method in ("get", "head", "post"):
        monkeypatch.setattr(bot.requests, method, no_network)


@pytest.mark.parametrize("text, expected", [
    (f"https://www.amazon.com/Some-Dog-Bed/dp/{A}/ref=sr_1?tag=other-20&th=1", A),
    (f"https://amazon.com/gp/product/{A}", A),
    (f"https://smile.amazon.com/gp/aw/d/{A}?x=1", A),
    (f'<a href="https://x.com/?u=https%3A%2F%2Fwww.amazon.com%2Fdp%2F{A}%3Ftag%3Dz">x</a>', A),
    (f'<a href="https://slickdeals.net/click?x" data-aps-asin="{A}">Amazon</a>', A),
    (f"https://www.amazon.com/dp/{A} https://www.amazon.com/dp/{B}", A),
    ("https://www.amazon.com/s?k=dog+bed", None),
    (f"https://www.amazon.com.evil.com/dp/{A}", None),
    (f"https://notamazon.com/dp/{A}", None),
    ("https://chewy.com/dp/12345", None),
])
def test_find_asin(text, expected):
    assert bot.find_asin(text) == expected


def test_affiliate_url():
    assert bot.affiliate_url(A) == f"https://www.amazon.com/dp/{A}?tag=benjie13-20"


def test_short_link(monkeypatch):
    monkeypatch.setattr(bot.requests, "head", lambda url, **k: reply(
        301, headers={"Location": f"https://www.amazon.com/dp/{A}?tag=other-20"}))
    assert bot.find_asin("deal: https://amzn.to/3xYz") == A


def test_short_link_never_leaves_amazon(monkeypatch):
    calls = []

    def head(url, **kwargs):
        calls.append(url)
        return reply(301, headers={"Location": "http://169.254.169.254/"})

    monkeypatch.setattr(bot.requests, "head", head)
    assert bot.find_asin("https://amzn.to/4evil") is None
    assert calls == ["https://amzn.to/4evil"]


@pytest.mark.parametrize("title, expected", [
    ("Dog bed", True), ("Kittens love this", True), ("Hot dog buns", False),
    ("Cat6 cable", False), ("Cat 6 cable", False), ("Catalog printing", False),
    ("Hot dog costume for your dog", True),
])
def test_pet_filter(title, expected):
    assert bot.is_pet_deal(title, "https://slickdeals.net/rss") is expected


def test_pet_only_feed_needs_no_pet_word():
    assert bot.is_pet_deal("Great kibble", bot.RSS_FEEDS[0])


def rss(*items):
    body = "".join(f"<item><title>{t}</title><link>{u}</link></item>" for t, u in items)
    return f"<rss version='2.0'><channel>{body}</channel></rss>".encode()


def test_full_run_posts_once(monkeypatch):
    feed = rss(("Dog bed &amp;lt;big&amp;gt; $20", f"https://www.amazon.com/dp/{A}"),
               ("Dog toy without Amazon", "https://chewy.com/1"))

    def get(url, **kwargs):
        if "reddit" in url:
            raise requests.ConnectionError("blocked")
        return SimpleNamespace(content=feed, raise_for_status=lambda: None)

    posts = []
    monkeypatch.setattr(bot, "ROUNDUP_HOUR_UTC", 24)
    monkeypatch.setattr(bot.requests, "get", get)
    monkeypatch.setattr(bot.requests, "post", lambda url, json, **k: posts.append(json) or reply())
    bot.main()
    bot.main()
    assert len(posts) == 1
    assert posts[0]["disable_web_page_preview"] is False
    assert posts[0]["text"].count(f"/dp/{A}?tag=benjie13-20") == 1
    assert "#ad" in posts[0]["text"]
    saved = json.loads(bot.DEALS_FILE.read_text())
    assert [set(d) for d in saved] == [{"asin", "title", "amazon_url", "source", "timestamp"}]
    assert "$" not in bot.DEALS_FILE.read_text()
    page = bot.SITE_FILE.read_text()
    assert page.count(bot.DISCLOSURE) == 2
    assert 'rel="nofollow sponsored' in page


def test_no_token_skips_telegram(monkeypatch):
    monkeypatch.setattr(bot, "TELEGRAM_BOT_TOKEN", "")
    deals = [deal()]
    bot.post_to_telegram(deals, deals, NOW)
    assert "telegram_pending" not in deals[0]


def test_failed_post_is_retried_then_expires(monkeypatch, capsys):
    def down(*args, **kwargs):
        raise requests.ConnectionError("https://api.telegram.org/botSECRET/sendMessage")

    deals = [deal()]
    monkeypatch.setattr(bot.requests, "post", down)
    bot.post_to_telegram(deals, deals, NOW)
    assert "telegram_pending" in json.loads(bot.DEALS_FILE.read_text())[0]
    assert "SECRET" not in capsys.readouterr().out

    expired = [dict(deals[0])]
    bot.post_to_telegram(expired, [], NOW + timedelta(hours=25))
    assert "telegram_pending" not in expired[0]

    monkeypatch.setattr(bot.requests, "post", lambda *a, **k: reply())
    bot.post_to_telegram(deals, [], NOW + timedelta(minutes=30))
    assert "telegram_pending" not in deals[0]


def test_rate_limit_waits_and_retries(monkeypatch):
    answers = [reply(429, {"parameters": {"retry_after": 5}}), reply()]
    monkeypatch.setattr(bot.requests, "post", lambda *a, **k: answers.pop(0))
    assert bot.send_to_telegram("text", "label") and not answers


def test_post_limit_leaves_rest_pending(monkeypatch):
    monkeypatch.setattr(bot.requests, "post", lambda *a, **k: reply())
    deals = [deal(f"B{n:09d}") for n in range(25)]
    bot.post_to_telegram(deals, deals, NOW)
    assert sum("telegram_pending" in d for d in deals) == 5


def test_history_keeps_newest_100():
    history = [deal(f"B{n:09d}") for n in range(100)]
    deals, new = bot.merge_deals(history, [deal(A), deal(A), deal("B000000005")])
    assert len(deals) == 100 and deals[0]["asin"] == A and len(new) == 1
    assert deals[-1]["asin"] == "B000000098"


@pytest.mark.parametrize("title, expected", [
    ("3-Ct Catnip Mice Cat Toys 2 for $3", "3-Ct Catnip Mice Cat Toys"),
    ("[S&S, AC] $2.95: ARM & HAMMER Dog Chew Toy", "ARM & HAMMER Dog Chew Toy"),
    ("[SnS] $8.54 or $8.09 | Greenies Dog Treats, 12 Count at Amazon", "Greenies Dog Treats, 12 Count"),
    ("$10.70 S&S 35% off Clip Q AMZ: Nutrish Dry Dog Food, 13 lb. Bag (Rachael Ray", "Nutrish Dry Dog Food, 13 lb. Bag"),
    ("Senior Wet Dog Food (3 of Each Flavor)~$12.31 After Coupon", "Senior Wet Dog Food (3 of Each Flavor)"),
    ("$5", "Pet deal"),
    ("Extra $5 off dog food", "Extra dog food"),
    ("Orthopedic Dog Bed 35% off", "Orthopedic Dog Bed"),
    ("Dog Pajamas for Large Dogs $9.00-$12.49", "Dog Pajamas for Large Dogs"),
    ("Dog bed", "Dog bed"),
])
def test_product_name(title, expected):
    assert bot.product_name(title) == expected


def test_pinterest_feed():
    bot.write_pinterest_feed([deal(A, "Dog bed & <mat> $20"), deal(B)])
    items = bot.ET.parse(bot.FEED_FILE).findall("channel/item")
    assert [i.findtext("guid") for i in items] == [A, B]
    assert items[0].findtext("title") == "Dog bed & <mat>"
    assert items[0].findtext("link") == f"{bot.SITE_URL}?deal={A}#{A}"
    assert items[0].find("enclosure").get("url") == f"{bot.SITE_URL}pins/{A}.png"
    assert "#ad" in items[0].findtext("description") and "$" not in items[0].findtext("description")

    bot.write_pinterest_feed([deal(B)])  # A dropped out of the 100
    assert [p.stem for p in bot.PINS_FOLDER.iterdir()] == [B]


def test_long_names_fit_on_a_pin():
    bot.write_pinterest_feed([deal(A, "Extraordinarily " * 12), deal(B, "W" * 200)])


def test_pinterest_verification_survives_rebuilds(monkeypatch):
    monkeypatch.setattr(bot, "PINTEREST_VERIFY", "")
    bot.write_site([])
    assert "p:domain_verify" not in bot.SITE_FILE.read_text()
    monkeypatch.setattr(bot, "PINTEREST_VERIFY", "abc123")
    bot.write_site([])
    assert '<meta name="p:domain_verify" content="abc123">' in bot.SITE_FILE.read_text()


def test_damaged_history_is_not_overwritten():
    bot.write_file(bot.DEALS_FILE, "{broken")
    with pytest.raises(ValueError):
        bot.main()
    assert bot.DEALS_FILE.read_text() == "{broken"


def test_titles_are_escaped():
    nasty = deal(title="<script>alert(1)</script> & $5")
    bot.write_site([nasty])
    assert "<script>" not in bot.SITE_FILE.read_text()
    assert "<script>" not in bot.telegram_message(nasty)


@pytest.fixture
def bluesky(monkeypatch):
    """A fake Bluesky server. Set status[method] to make a call fail."""
    monkeypatch.setattr(bot, "BLUESKY_HANDLE", "@benjie")
    monkeypatch.setattr(bot, "BLUESKY_APP_PASSWORD", "APP-SECRET")
    server = SimpleNamespace(calls=[], status={})
    bodies = {"createSession": {"accessJwt": "JWT", "did": "did:plc:me"}, "uploadBlob": {"blob": {"$type": "blob"}}}

    def post(url, **kwargs):
        method = url.rsplit(".", 1)[1]
        server.calls.append((method, kwargs))
        status = server.status.get(method, 200)
        answer = reply(status, bodies.get(method))
        answer.text = "error"
        answer.raise_for_status = lambda: None
        return answer

    monkeypatch.setattr(bot.requests, "post", post)
    return server


def test_bluesky_post(bluesky):
    deals = [deal()]
    bot.write_pinterest_feed(deals)
    bot.post_to_bluesky(deals, deals, NOW)
    (_, login), (_, upload), (_, create) = bluesky.calls
    assert login["json"]["identifier"] == "benjie.bsky.social"
    assert upload["data"].startswith(b"\x89PNG")
    record = create["json"]["record"]
    assert create["json"]["repo"] == "did:plc:me" and create["headers"]["Authorization"] == "Bearer JWT"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", record["createdAt"])
    assert record["embed"]["external"]["uri"] == bot.affiliate_url(A) and record["embed"]["external"]["thumb"]
    assert "bluesky_pending" not in json.loads(bot.DEALS_FILE.read_text())[0]


@pytest.mark.parametrize("title", ["Dog bed $20", "Café #ad 🐶 See today's price on Amazon toy $5", "Very long dog toy 🐾 " * 30])
def test_bluesky_text(title):
    record = bot.bluesky_record(deal(title=title))
    raw = record["text"].encode()
    marked = [raw[f["index"]["byteStart"]:f["index"]["byteEnd"]].decode() for f in record["facets"]]
    assert marked == [bot.DEAL_BUTTON, "#ad"]
    assert len(record["text"]) <= 300 and record["text"].endswith(f"#ad {bot.DISCLOSURE}")


def test_bluesky_posts_have_different_times(bluesky, monkeypatch):
    # Profiles hide posts that share a time.
    real_sleep = threading.Event().wait
    monkeypatch.setattr(bot.time, "sleep", lambda seconds: real_sleep(0.005))
    deals = [deal(A), deal(B)]
    bot.post_to_bluesky(deals, deals, NOW)
    times = [call["json"]["record"]["createdAt"] for method, call in bluesky.calls if method == "createRecord"]
    assert len(times) == 2 and times[0] < times[1]


def test_bluesky_posts_without_a_picture(bluesky):
    deals = [deal()]  # no Pin image was drawn
    bot.post_to_bluesky(deals, deals, NOW)
    assert "thumb" not in bluesky.calls[-1][1]["json"]["record"]["embed"]["external"]


def test_bluesky_failures_are_retried(bluesky, capsys):
    deals = [deal()]
    bluesky.status["createSession"] = 401
    bot.post_to_bluesky(deals, deals, NOW)
    assert "bluesky_pending" in json.loads(bot.DEALS_FILE.read_text())[0]
    bluesky.status = {"createRecord": 500}
    bot.post_to_bluesky(deals, [], NOW)
    assert "bluesky_pending" in deals[0]
    assert "telegram_pending" not in deals[0]
    bluesky.status = {}
    bot.post_to_bluesky(deals, [], NOW)
    assert "bluesky_pending" not in deals[0]
    assert "APP-SECRET" not in capsys.readouterr().out


def test_bluesky_limit_and_old_deals_are_not_posted(bluesky):
    old, new = [deal(A)], [deal(f"B{n:09d}") for n in range(7)]
    bot.post_to_bluesky(new + old, new, NOW)
    assert [m for m, _ in bluesky.calls].count("createRecord") == 5
    assert sum("bluesky_pending" in d for d in new) == 2 and "bluesky_pending" not in old[0]


def test_no_bluesky_secrets_skips():
    deals = [deal()]
    bot.post_to_bluesky(deals, deals, NOW)
    assert "bluesky_pending" not in deals[0]


@pytest.mark.parametrize("text, expected", [
    ("Puppies love this", {"Dog"}), ("Catnip mice", {"Cat"}), ("Dog and cat brush", {"Dog", "Cat"}),
    ("Heated pet bed", {"Dog", "Cat"}), ("Aquarium filter", set()),
])
def test_animals_in(text, expected):
    assert bot.animals_in(text) == expected


def test_dog_and_cat_pages_and_sitemap():
    bot.write_site([deal(A, "Dog bed"), deal(B, "Cat tree")])
    folder = bot.SITE_FILE.parent
    index, dogs, cats = ((folder / name).read_text() for name in ("index.html", "dogs.html", "cats.html"))
    assert A in index and B in index
    assert A in dogs and B not in dogs
    assert B in cats and A not in cats
    for page in (index, dogs, cats):
        assert page.count(bot.DISCLOSURE) == 2 and page.count("aria-current") == 2  # one in the CSS
        assert "pinterest.com/BenjiePetDeals" in page
    assert f'<link rel="canonical" href="{bot.SITE_URL}dogs.html">' in dogs
    locations = [e.text for e in bot.ET.parse(folder / "sitemap.xml").iter() if e.tag.endswith("loc")]
    assert locations[:3] == [bot.SITE_URL, bot.SITE_URL + "dogs.html", bot.SITE_URL + "cats.html"]


def test_guides():
    bot.write_site([deal(A, "Clumping cat litter $9"), deal(B, "Dog leash")])
    folder = bot.SITE_FILE.parent
    guides = bot.load_guides()
    assert guides and all(g["file"] in (folder / "guides.html").read_text() for g in guides)
    assert all(g["file"] in (folder / "sitemap.xml").read_text() for g in guides)
    for guide in guides:
        page = (folder / guide["file"]).read_text()
        assert "{{" not in page and "haven't tested" in page
        # Every guide leads to Amazon, directly or through the brands page.
        assert f"tag={bot.AMAZON_TAG}" in page or 'href="guide-food-brands.html"' in page
        assert page.count(bot.DISCLOSURE) == 2 and "<h2>Sources</h2>" in page
    litter = (folder / "guide-cat-litter.html").read_text()
    assert f'id="{A}"' in litter and f'id="{B}"' not in litter


def test_site_works_without_guides(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "GUIDES_FOLDER", tmp_path / "none")
    bot.write_site([])
    assert "guides.html" not in bot.SITE_FILE.read_text()


def test_votes_are_read_from_the_feed():
    feed = rss(("Dog bed", f"https://www.amazon.com/dp/{A}")).replace(
        b"</item>", b"<description>Thumb Score: +42 </description></item>")
    assert bot.parse_feed(feed, "https://slickdeals.net/rss", NOW)[0]["votes"] == 42


def test_top_deals_are_recent_unused_and_most_upvoted():
    old = deal("B000000009")
    old["timestamp"] = (NOW - timedelta(days=4)).isoformat()
    deals = [deal(f"B{n:09d}") for n in range(8)] + [old]
    picks = bot.pick_top_deals(deals, {"B000000003": 50, "B000000006": 90, "B000000009": 999, "B000000001": 70},
                               ["B000000001"], NOW)
    assert [d["asin"] for d in picks[:2]] == ["B000000006", "B000000003"] and len(picks) == 5
    assert not {"B000000001", "B000000009"} & {d["asin"] for d in picks}


def test_roundup_posts_once_a_day_and_retries(bluesky, monkeypatch):
    evening = NOW.replace(hour=18)
    deals = [deal(f"B{n:09d}") for n in range(12)]
    session = {"accessJwt": "JWT", "did": "did:plc:me"}

    def sent():
        names = [m for m, _ in bluesky.calls]
        return names.count("telegram"), names.count("createRecord")

    bluesky_post = bot.requests.post
    monkeypatch.setattr(bot.requests, "post", lambda url, **k: bluesky_post(
        "x.telegram" if "telegram.org" in url else url, **k))

    bot.post_roundup(deals, {}, session, NOW)  # too early
    assert sent() == (0, 0)
    bluesky.status = {"createRecord": 500}
    bot.post_roundup(deals, {}, session, evening)
    assert sent() == (1, 1)
    bluesky.status = {}
    bot.post_roundup(deals, {}, session, evening)  # only Bluesky is retried
    bot.post_roundup(deals, {}, session, evening)  # all done
    assert sent() == (1, 2)
    first = json.loads(bot.ROUNDUP_FILE.read_text())["picks"]
    bot.post_roundup(deals, {}, session, evening + timedelta(days=1))
    assert not set(first) & set(json.loads(bot.ROUNDUP_FILE.read_text())["picks"])
    before = sent()
    bot.post_roundup(deals, {}, session, evening + timedelta(days=2))  # 2 left: too few
    assert sent() == before


@pytest.mark.parametrize("title", ["Dog bed $20", "🐶 Très long nom de jouet pour chien " * 8, "W" * 200])
def test_bluesky_roundup_text(title):
    record = bot.bluesky_roundup([deal(f"B{n:09d}", title) for n in range(5)])
    raw = record["text"].encode()
    marked = [raw[f["index"]["byteStart"]:f["index"]["byteEnd"]].decode() for f in record["facets"]]
    assert len(marked) == 6 and marked[-1] == "#ad" and all(m in record["text"] for m in marked)
    assert len(record["text"]) <= 300 and record["text"].endswith(bot.DISCLOSURE)
    assert "$" not in record["text"]


def test_telegram_roundup_escapes_and_fits():
    text = bot.telegram_roundup([deal(title="<b>Dog & " + "x" * 190)] * 5)
    assert "&lt;b&gt;Dog &amp;" in text and "#ad" in text and len(text) < 4096


@pytest.mark.parametrize("title, expected", [
    ("Blue Buffalo Senior Wet Dog Food", False), ("Purina Tidy Cats Litter", False), ("Answers Raw Dog Food", False), ("Friskies Dry Cat Food", False),
    ("Rachael Ray Nutrish Dog Food", False), ("Ol' Roy Dog Biscuits", False), ("Freshpet Dog Food", False),
    ("25-Oz Beggin' Fun Size Dog Treats", False), ("Beggin’ Strips Dog Treats", False), ("Blue Buffalo Dog Toy", False),
    ("Temptations Cat Treats", False), ("Generic Dog Food for Toy Breeds, 5 lb", False),
    ("Stella & Chewy's Freeze-Dried Dog Food", True), ("Orijen Original Dry Dog Food", False), ("Acana Cat Food", False),
    ("Royal Canin Dog Food", False), ("Hill's Science Diet Cat Food", False), ("Foothills Dog Bed", True),
    ("Dr. Marty’s Nature's Blend Dog Food", True), ("K9 Natural Lamb Dog Food", True), ("Ziwi Peak Cat Food", True),
    ("Shepherd's Farms Dog Treats", True), ("Shepherd Boy Farms Freeze Dried Dog Food", True), ("The Honest Kitchen Dog Food", True), ("Instinct Raw Boost Cat Food", True),
    ("54-Inch Cat Tree", True), ("Dog Food Storage Container", True), ("Dental Dog Chew Toy", True),
])
def test_brand_rule(title, expected):
    assert bot.follows_brand_rule(title) is expected


def test_brand_rule_cleans_up_old_deals(monkeypatch):
    monkeypatch.setattr(bot, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(bot, "fetch_deals", lambda now: [])
    bot.save_deals([deal(A, "Purina dog food"), deal(B, "Dog bed")])
    bot.main()
    assert [d["asin"] for d in json.loads(bot.DEALS_FILE.read_text())] == [B]


SESSION = {"accessJwt": "JWT", "did": "did:plc:me"}


@pytest.fixture
def guide_posts(monkeypatch):
    """Record guide posts. Put a channel in failing to make it fail."""
    server = SimpleNamespace(sent=[], failing=set())

    def send(channel, text):
        if channel in server.failing:
            return False
        server.sent.append((channel, text))
        return True

    monkeypatch.setattr(bot, "send_to_telegram", lambda text, label, preview=True: send("Telegram", text))
    monkeypatch.setattr(bot, "create_bluesky_post", lambda record, session, label: send("Bluesky", record["text"]))
    return server


def test_one_guide_a_week_then_start_over(guide_posts):
    guides = bot.load_guides()
    for hour in range(24 * 7 * (len(guides) + 1)):
        bot.post_guide(SESSION, NOW.replace(hour=0) + timedelta(hours=hour))
    telegram = [text for channel, text in guide_posts.sent if channel == "Telegram"]
    assert len(guide_posts.sent) == 2 * len(telegram) and len(telegram) == len(guides) + 1
    assert all(guide["file"] in text for guide, text in zip(guides, telegram))
    assert telegram[0] == telegram[-1]


def test_failed_guide_is_retried_without_doubling(guide_posts):
    guide_posts.failing = {"Bluesky"}
    bot.post_guide(SESSION, NOW.replace(hour=16))
    guide_posts.failing = set()
    bot.post_guide(SESSION, NOW + timedelta(days=1))
    bot.post_guide(SESSION, NOW + timedelta(days=2))
    assert [channel for channel, _ in guide_posts.sent] == ["Telegram", "Bluesky"]


@pytest.mark.parametrize("guide", bot.load_guides() + [
    {"title": "A & B <i>", "description": "Read the guide #ad 🐶 " * 30, "file": "guide-x.html"}
], ids=lambda guide: guide["file"])
def test_guide_post_text(guide):
    record = bot.bluesky_guide(guide)
    raw = record["text"].encode()
    marked = [raw[f["index"]["byteStart"]:f["index"]["byteEnd"]].decode() for f in record["facets"]]
    assert marked == ["Read the guide", "#ad"] and len(record["text"]) <= 300
    assert "…" not in record["text"] or guide["file"] == "guide-x.html"
    text = bot.telegram_guide(guide)
    assert bot.DISCLOSURE in text and "<i>" not in text


@pytest.mark.parametrize("title", [
    "Dog bed $20", "Extra $5 off cat food on orders $35+", "[S&S, AC] $2.95: Dog Chew Toy", "from $12 dog coats",
    "Cat Socks $2.99 + Free Shipping w/ Prime or on $35+", "$8.54 or $8.09 | Dog Treats, 12 Count", "Dog toy up to 40% off",
])
def test_no_prices_are_shown(title):
    deals = [deal(f"B{n:09d}", title) for n in range(5)]
    bot.write_site(deals)
    bot.write_pinterest_feed(deals)
    record, roundup = bot.bluesky_record(deals[0]), bot.bluesky_roundup(deals)
    shown = [bot.SITE_FILE.read_text().partition("<body>")[2], bot.FEED_FILE.read_text(), bot.telegram_message(deals[0]),
             bot.telegram_roundup(deals), json.dumps(record), json.dumps(roundup)]
    for text in shown:
        assert not re.search(r"\$\d|\d% off", text)


def test_prices_saved_earlier_are_removed():
    bot.write_file(bot.DEALS_FILE, json.dumps([deal(A, "[S&S] $2.95: Dog Chew Toy", price_text="$2.95")]))
    bot.save_deals(bot.load_deals())
    text = bot.DEALS_FILE.read_text()
    assert "$" not in text and "price_text" not in text and "Dog Chew Toy" in text


@pytest.mark.parametrize("title", ["Extra $5 off dog food", "[S&S] $2.95: ARM & HAMMER: Dog Toy", "Dog Bed 35% off", "$5"])
def test_product_name_is_stable(title):
    assert bot.product_name(bot.product_name(title)) == bot.product_name(title)
