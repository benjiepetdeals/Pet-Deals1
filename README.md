# Benjie's Daily Pet Deals

A free, hands-off deal site. Every 30 minutes GitHub Actions runs `bot.py`, which:

1. reads the RSS feeds listed at the top of `bot.py`
2. keeps pet deals that link to an Amazon product, and adds your affiliate tag
3. saves the newest 100 in `data/deals.json`
4. rebuilds the website: all deals, dog deals, cat deals and a sitemap, in `docs/`
5. posts brand-new deals to your Telegram channel
6. makes an image for each deal and lists them in `docs/feed.xml`, which Pinterest turns into Pins

## 1. Test on your computer

You need Python 3.10 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python bot.py
```

Open `docs/index.html` in your browser. Without a Telegram token, the bot skips Telegram and still updates the site.

Deals found in this test count as already seen, so they will not be posted to Telegram later. To start fresh before you push:

```bash
echo "[]" > data/deals.json
```

To run the automated tests: `pip install pytest && pytest`

## 2. Push to GitHub

Create an empty **public** repository named `Pet-Deals1` at <https://github.com/new>. Public repositories get free Actions and Pages. Then, in this folder:

```bash
git init -b main
git add .
git commit -m "Pet deals bot"
git remote add origin https://github.com/YOUR-USERNAME/Pet-Deals1.git
git push -u origin main
```

## 3. Turn on GitHub Pages

**Settings > Pages > Build and deployment**: set Source to **Deploy from a branch**, Branch to **main**, and folder to **/docs**, then **Save**.

Your site will be at `https://YOUR-USERNAME.github.io/Pet-Deals1/`.

## 4. Set up Telegram

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token.
2. Create a public channel.
3. Add your bot to the channel as an **administrator** that can post messages.

## 5. Add the GitHub Secrets

**Settings > Secrets and variables > Actions > New repository secret**:

| Name | Value |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | the token from BotFather |
| `TELEGRAM_CHAT_ID` | your channel's name with the @, like `@benjiepetdeals` |
| `AMAZON_TAG` | `benjie13-20` |

Never put the bot token in a file in this repository.

## 6. Start it

**Actions > Pet deal miner > Run workflow**. After that it runs by itself. GitHub sometimes starts scheduled runs late.

## 7. Connect Pinterest (optional, free)

Pinterest reads your feed and creates the Pins itself, usually within 24 hours of a new deal. You need a computer for this step.

1. Create a free Pinterest **business** account and a board, such as "Daily Pet Deals".
2. In Pinterest, go to **Settings > Link to Pinterest > Websites > Claim > Add HTML tag**. Copy only the code inside `content="..."`.
3. In `bot.py`, put that code in `PINTEREST_VERIFY`, push, and run the workflow. (Do not edit `docs/index.html` by hand: the bot rewrites it.)
4. Back in Pinterest, enter `https://benjiepetdeals.github.io/Pet-Deals1/` and click **Verify**.
5. Go to **Settings > Create Pins in bulk > Auto-publish > Connect RSS feed**, enter `https://benjiepetdeals.github.io/Pet-Deals1/feed.xml`, and choose your board.

If you rename or move the site, change `SITE_URL` in `bot.py`. Pins show no price, because they stay up long after a deal ends.

## 8. Connect Bluesky (optional, free)

1. Create an account at <https://bsky.app>.
2. In Bluesky, go to **Settings > Privacy and security > App passwords** and add one. Do not use your real password.
3. Add two GitHub Secrets, as in step 5: `BLUESKY_HANDLE` (like `benjiepetdeals.bsky.social`) and `BLUESKY_APP_PASSWORD`.

Only deals found after this are posted, up to 5 per run. The run log says "Bluesky: signed in" when the secrets are right.

## 9. Daily Top 5

Once a day, on the first run after 17:00 UTC, the bot posts the 5 recent deals with the most Slickdeals votes to Telegram and Bluesky. A deal is never featured twice, and days with fewer than 3 fresh deals are skipped. Change the `ROUNDUP_` settings in `bot.py` to adjust it.

## 10. Get found on Google (optional, free)

1. In [Google Search Console](https://search.google.com/search-console), add `https://benjiepetdeals.github.io/Pet-Deals1/` as a **URL prefix** property and choose **HTML tag**.
2. Put the code from inside `content="..."` in `GOOGLE_VERIFY` in `bot.py`, push, run the workflow, then click **Verify**.
3. Under **Sitemaps**, submit `sitemap.xml`.

The follow buttons on the website come from `FOLLOW_LINKS` in `bot.py`.

## 11. Brand rule and guides

- **Brands:** `BLOCKED_BRANDS` in `bot.py` are never posted. Food and treats are posted only if the title names one of the `APPROVED_FOOD_BRANDS`. Toys, beds, litter and other gear can be any brand that isn't blocked.
- **Guides:** each file in `guides/` becomes a page. Add one by copying an existing file. The optional `deals:` line picks which current deals to show under the guide.
- **Weekly guide post:** once a week the bot shares the next guide on Telegram and Bluesky, then starts over after the last one. In each guide, `post:` is the text it shares and `order:` is its place in line.

## Getting more deals

- **Slickdeals:** the front-page feed ignores its search words and returns every kind of deal, so few of its entries are Amazon pet deals. The two search feeds in `RSS_FEEDS` (dog and cat) find more. Copy one and change `q=dog` to search for something else.
- **Reddit:** it often blocks cloud servers. If a run shows a "Skipped feed" warning for Reddit, the bot carries on with the other feeds.
- **Your own feeds:** add a URL to `RSS_FEEDS`. If the feed is only about pets, also add part of its URL to `PET_ONLY_FEEDS`; otherwise only titles with a pet word are kept.

## Check the rules

- **Amazon Associates:** add your website and Telegram channel to your account's website list. Amazon's Operating Agreement also limits showing prices that did not come from its own tools, so the website and posts never show one. Prices from the feeds stay only in `data/deals.json`.
- **Feed sites:** Slickdeals' `robots.txt` asks automated crawlers not to fetch its RSS search URLs. Check each site's terms, and remove a feed if you are not comfortable using it.

## If something goes wrong

| Problem | Fix |
| --- | --- |
| "Telegram rejected ... chat not found" | Check `TELEGRAM_CHAT_ID` and that the bot is a channel administrator. Failed posts are retried for 24 hours. |
| "Pages rebuild failed" | Do step 3, then run the workflow again when there are new deals. |
| Push is denied in the workflow | **Settings > Actions > General > Workflow permissions**: choose **Read and write permissions**. |
