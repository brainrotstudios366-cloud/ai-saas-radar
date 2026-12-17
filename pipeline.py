import hashlib
import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import feedparser
import requests

# --- KONFIGURATION ---
SITE_TITLE = "AI & SaaS Radar"
_repo = os.getenv("GITHUB_REPOSITORY", "")
_default_site_url = (
    f"https://{_repo.split('/', 1)[0].lower()}.github.io/{_repo.split('/', 1)[1]}"
    if "/" in _repo
    else ""
)
SITE_URL = (os.getenv("SITE_URL") or _default_site_url).rstrip("/")
TELEGRAM_CHANNEL_URL = os.getenv("TELEGRAM_CHANNEL_URL") or "#"
NEWSLETTER_FORM_URL = os.getenv("NEWSLETTER_FORM_URL") or "#"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "")
BREVO_LIST_ID = os.getenv("BREVO_LIST_ID", "")

RSS_FEEDS = [
    "https://www.producthunt.com/feed",
    "https://hnrss.org/show?points=15",
]

DATA_FILE = "data/tools.json"
AFFILIATES_FILE = "affiliates.json"
DOCS_DIR = "docs"
MAX_NEW_PER_RUN = 5
MAX_API_CALLS_PER_RUN = 12


def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] or "tool"


def escape_attr(url):
    return html.escape(str(url), quote=True)


def resolve_affiliate_url(raw_url, affiliates):
    try:
        domain = urlparse(raw_url).netloc.lower().removeprefix("www.")
        if domain in affiliates:
            return affiliates[domain]
    except Exception:
        pass
    sep = "&" if "?" in raw_url else "?"
    return f"{raw_url}{sep}utm_source=aisaasradar"


def analyze_with_gemini(title, summary, link):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY fehlt in den GitHub Secrets.")

    prompt = f"""
Analyze this newly launched software/AI product entry and return strictly valid JSON.
Title: {title}
Summary: {summary}
Link: {link}

Return a JSON object with these exact keys:
- "is_relevant": boolean (true ONLY if this is an actual software, SaaS, developer tool, or AI product; false for blog posts, opinion pieces, or non-software)
- "score": integer from 1 to 10 (commercial usefulness, novelty, and B2B/creator appeal)
- "clean_name": string (short, clean product name without taglines)
- "tagline": string (max 12 words, crisp value proposition in English)
- "category": string (one of: "AI Agents", "Developer Tools", "Marketing & SEO", "Productivity", "Design & Video", "Automation")
- "pricing_model": string (e.g., "Freemium", "Free / Open Source", "Paid (Free Trial)", "Usage-Based")
- "best_for": string (1 clear sentence describing the ideal user)
- "alternatives": array of 3 strings (well-known competing tools)
- "seo_review": string (2 concise, informative paragraphs in English comparing this tool to its alternatives, highlighting strengths and ideal use cases)
- "telegram_hook": string (2 punchy sentences in English explaining why this launch matters)
"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.3,
        },
    }
    resp = requests.post(url, json=payload, timeout=30)
    resp.raise_for_status()
    raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(raw_text)


def send_telegram_alert(tool, target_url):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False

    page_url = f"{SITE_URL}/tools/{tool['slug']}.html" if SITE_URL else ""
    alts = ", ".join(tool.get("alternatives", []))
    link_line = (
        f"👉 <a href=\"{escape_attr(target_url)}\">Try {html.escape(tool['clean_name'])}</a>"
    )
    if page_url:
        link_line += f" | <a href=\"{escape_attr(page_url)}\">Full Comparison</a>"

    msg = (
        f"🚀 <b>{html.escape(tool['clean_name'])}</b> ({html.escape(tool['category'])})\n"
        f"<i>{html.escape(tool['tagline'])}</i>\n\n"
        f"{html.escape(tool['telegram_hook'])}\n\n"
        f"💰 <b>Pricing:</b> {html.escape(tool['pricing_model'])}\n"
        f"🔄 <b>Alternatives:</b> {html.escape(alts)}\n\n"
        f"{link_line}"
    )
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": msg,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        },
        timeout=20,
    )
    return resp.ok


def build_static_site(tools, affiliates):
    os.makedirs(f"{DOCS_DIR}/tools", exist_ok=True)
    sorted_tools = sorted(tools, key=lambda x: x["discovered_at"], reverse=True)
    current_year = datetime.now(timezone.utc).year

    base_css = """
    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 920px; margin: 0 auto; padding: 24px; line-height: 1.6; color: #111827; background: #f9fafb; }
    header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; padding-bottom: 20px; border-bottom: 1px solid #e5e7eb; margin-bottom: 28px; }
    .brand { font-size: 1.4rem; font-weight: 800; text-decoration: none; color: #111827; }
    .nav-links a { margin-left: 14px; text-decoration: none; font-weight: 600; color: #2563eb; }
    .card { background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 20px; margin-bottom: 16px; }
    .badge { display: inline-block; background: #eff6ff; color: #1d4ed8; font-size: 0.78rem; font-weight: 600; padding: 3px 10px; border-radius: 999px; margin-right: 6px; }
    .btn { display: inline-block; background: #2563eb; color: #ffffff !important; padding: 10px 18px; border-radius: 8px; text-decoration: none; font-weight: 600; margin-top: 10px; }
    .btn-secondary { background: #f3f4f6; color: #111827 !important; margin-left: 8px; }
    table { width: 100%; border-collapse: collapse; margin: 18px 0; background: #fff; }
    th, td { border: 1px solid #e5e7eb; padding: 10px 12px; text-align: left; }
    th { background: #f3f4f6; }
    footer { margin-top: 48px; padding-top: 20px; border-top: 1px solid #e5e7eb; font-size: 0.85rem; color: #6b7280; }
    """

    cards_html = []
    sitemap_urls = [f"<url><loc>{escape_attr(SITE_URL)}/</loc></url>"] if SITE_URL else []

    for t in sorted_tools:
        target_url = resolve_affiliate_url(t["source_url"], affiliates)
        alts = t.get("alternatives", [])
        alts_str = ", ".join(alts)
        page_rel = f"tools/{t['slug']}.html"
        if SITE_URL:
            sitemap_urls.append(f"<url><loc>{escape_attr(SITE_URL)}/{page_rel}</loc></url>")

        cards_html.append(f"""
        <div class="card">
          <div>
            <span class="badge">{html.escape(t['category'])}</span>
            <span class="badge">{html.escape(t['pricing_model'])}</span>
            <span class="badge">Score: {t['score']}/10</span>
          </div>
          <h2 style="margin: 10px 0 4px;"><a href="{page_rel}" style="text-decoration:none;color:#111827;">{html.escape(t['clean_name'])}</a></h2>
          <p style="margin:0 0 10px;color:#4b5563;"><strong>{html.escape(t['tagline'])}</strong></p>
          <p style="margin:0 0 12px;font-size:0.92rem;"><strong>Top Alternatives:</strong> {html.escape(alts_str)}</p>
          <a class="btn" href="{escape_attr(target_url)}" target="_blank" rel="nofollow sponsored noopener">Visit Website →</a>
          <a class="btn btn-secondary" href="{page_rel}">Alternatives &amp; Review</a>
        </div>
        """)

        paragraphs = "".join(
            f"<p>{html.escape(p.strip())}</p>"
            for p in t.get("seo_review", "").split("\n")
            if p.strip()
        )
        alt_rows = "".join(
            f"<tr><td>{html.escape(a)}</td><td>Established competitor to {html.escape(t['clean_name'])}</td></tr>"
            for a in alts
        )
        schema_json = json.dumps(
            {
                "@context": "https://schema.org",
                "@type": "SoftwareApplication",
                "name": t["clean_name"],
                "applicationCategory": t["category"],
                "description": t["tagline"],
                "url": target_url,
            }
        )

        detail_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(t['clean_name'])} Review, Pricing &amp; Top Alternatives ({current_year}) | {SITE_TITLE}</title>
  <meta name="description" content="Explore {escape_attr(t['clean_name'])}: {escape_attr(t['tagline'])}. Compare pricing, ideal use cases, and top alternatives ({escape_attr(alts_str)}).">
  <style>{base_css}</style>
  <script type="application/ld+json">{schema_json}</script>
</head>
<body>
  <header>
    <a class="brand" href="../index.html">{SITE_TITLE}</a>
    <div class="nav-links">
      <a href="{escape_attr(TELEGRAM_CHANNEL_URL)}" target="_blank" rel="noopener">Telegram Alerts</a>
      <a href="{escape_attr(NEWSLETTER_FORM_URL)}">Weekly Digest</a>
    </div>
  </header>
  <main class="card">
    <span class="badge">{html.escape(t['category'])}</span>
    <span class="badge">{html.escape(t['pricing_model'])}</span>
    <h1>{html.escape(t['clean_name'])} – Review, Pricing &amp; Alternatives</h1>
    <p style="font-size:1.1rem;color:#374151;"><strong>{html.escape(t['tagline'])}</strong></p>
    <p><strong>Best For:</strong> {html.escape(t['best_for'])}</p>
    <a class="btn" href="{escape_attr(target_url)}" target="_blank" rel="nofollow sponsored noopener">Try {html.escape(t['clean_name'])} Official Site →</a>
    <hr style="margin:24px 0;border:none;border-top:1px solid #e5e7eb;">
    <h2>Overview &amp; Comparison</h2>
    {paragraphs}
    <h2>Top {html.escape(t['clean_name'])} Alternatives</h2>
    <table>
      <thead><tr><th>Alternative</th><th>Notes</th></tr></thead>
      <tbody>{alt_rows}</tbody>
    </table>
  </main>
  <footer>Disclosure: Some outbound links may be affiliate links that support this automated directory at no extra cost to you.</footer>
</body>
</html>"""
        with open(f"{DOCS_DIR}/{page_rel}", "w", encoding="utf-8") as f:
            f.write(detail_html)

    index_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{SITE_TITLE} – Daily Curated AI &amp; SaaS Launches + Alternatives</title>
  <meta name="description" content="Automated daily radar of vetted AI tools, B2B SaaS launches, pricing models, and top software alternatives.">
  <style>{base_css}</style>
</head>
<body>
  <header>
    <a class="brand" href="index.html">{SITE_TITLE}</a>
    <div class="nav-links">
      <a href="{escape_attr(TELEGRAM_CHANNEL_URL)}" target="_blank" rel="noopener">Instant Telegram Alerts</a>
      <a href="{escape_attr(NEWSLETTER_FORM_URL)}">Free Weekly Newsletter</a>
    </div>
  </header>
  <section class="card" style="background:#eff6ff;border-color:#bfdbfe;">
    <h1 style="margin-top:0;">Discover Vetted AI &amp; SaaS Tools Before Everyone Else</h1>
    <p>Updated automatically every 6 hours from top tech launch feeds. Get instant drops on Telegram or the top 5 tools every Sunday by email.</p>
    <a class="btn" href="{escape_attr(TELEGRAM_CHANNEL_URL)}" target="_blank" rel="noopener">Join Free Telegram Channel</a>
    <a class="btn btn-secondary" href="{escape_attr(NEWSLETTER_FORM_URL)}">Subscribe to Sunday Digest</a>
  </section>
  <main>
    {''.join(cards_html) if cards_html else '<p>No tools indexed yet. Run the pipeline to populate.</p>'}
  </main>
  <footer>Updated automatically • Disclosure: Outbound links may contain affiliate tracking.</footer>
</body>
</html>"""
    with open(f"{DOCS_DIR}/index.html", "w", encoding="utf-8") as f:
        f.write(index_html)

    sitemap_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(sitemap_urls)
        + "\n</urlset>"
    )
    with open(f"{DOCS_DIR}/sitemap.xml", "w", encoding="utf-8") as f:
        f.write(sitemap_xml)

    robots_lines = ["User-agent: *", "Allow: /"]
    if SITE_URL:
        robots_lines.append(f"Sitemap: {SITE_URL}/sitemap.xml")
    with open(f"{DOCS_DIR}/robots.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(robots_lines) + "\n")


def maybe_send_weekly_newsletter(tools, affiliates):
    now = datetime.now(timezone.utc)
    if now.weekday() != 6:  # Nur sonntags (6 = Sunday)
        return
    if not BREVO_API_KEY or not BREVO_LIST_ID:
        return

    cutoff = (now - timedelta(days=7)).isoformat()
    candidates = [
        t for t in tools
        if not t.get("sent_newsletter") and t["discovered_at"] >= cutoff
    ]
    if len(candidates) < 3:
        return

    top5 = sorted(candidates, key=lambda x: x["score"], reverse=True)[:5]
    items_html = []
    for t in top5:
        link = resolve_affiliate_url(t["source_url"], affiliates)
        items_html.append(
            f"<li><strong><a href='{escape_attr(link)}'>{html.escape(t['clean_name'])}</a></strong> "
            f"({html.escape(t['pricing_model'])}): {html.escape(t['tagline'])}<br>"
            f"<em>Best for:</em> {html.escape(t['best_for'])}</li><br>"
        )

    site_link = f"<a href='{escape_attr(SITE_URL)}'>{html.escape(SITE_URL)}</a>" if SITE_URL else SITE_TITLE
    html_content = (
        f"<h2>Top 5 AI &amp; SaaS Launches This Week</h2>"
        f"<p>Here are the highest-scoring tools discovered by {SITE_TITLE} over the past 7 days:</p>"
        f"<ul>{''.join(items_html)}</ul>"
        f"<p>Browse all tools &amp; alternatives at {site_link}.</p>"
    )

    resp = requests.post(
        "https://api.brevo.com/v3/emailCampaigns",
        headers={"api-key": BREVO_API_KEY, "Content-Type": "application/json"},
        json={
            "name": f"Weekly Digest {now.strftime('%Y-%m-%d')}",
            "subject": f"Top 5 New AI & SaaS Tools ({now.strftime('%b %d')})",
            "sender": {"name": SITE_TITLE, "email": os.getenv("SENDER_EMAIL") or "digest@example.com"},
            "type": "classic",
            "htmlContent": html_content,
            "recipients": {"listIds": [int(BREVO_LIST_ID)]},
        },
        timeout=25,
    )
    if resp.ok:
        campaign_id = resp.json().get("id")
        if campaign_id:
            send_resp = requests.post(
                f"https://api.brevo.com/v3/emailCampaigns/{campaign_id}/sendNow",
                headers={"api-key": BREVO_API_KEY},
                timeout=20,
            )
            if send_resp.ok:
                for t in top5:
                    t["sent_newsletter"] = True


def main():
    tools = load_json(DATA_FILE, [])
    affiliates = load_json(AFFILIATES_FILE, {})
    existing_ids = {t["id"] for t in tools}
    existing_slugs = {t["slug"] for t in tools}

    processed_count = 0
    api_calls = 0

    for feed_url in RSS_FEEDS:
        if processed_count >= MAX_NEW_PER_RUN or api_calls >= MAX_API_CALLS_PER_RUN:
            break
        feed = feedparser.parse(feed_url)
        for entry in feed.entries:
            if processed_count >= MAX_NEW_PER_RUN or api_calls >= MAX_API_CALLS_PER_RUN:
                break
            link = entry.get("link", "").strip()
            title = entry.get("title", "").strip()
            summary = re.sub(r"<[^>]+>", " ", entry.get("summary", ""))[:600]
            if not link or not title:
                continue

            item_id = hashlib.sha256(link.encode("utf-8")).hexdigest()[:16]
            if item_id in existing_ids:
                continue

            api_calls += 1
            try:
                analysis = analyze_with_gemini(title, summary, link)
            except Exception as exc:
                print(f"Fehler bei Analyse von {title}: {exc}")
                continue

            existing_ids.add(item_id)
            if not analysis.get("is_relevant"):
                continue

            clean_name = str(analysis.get("clean_name") or title).strip()
            base_slug = slugify(clean_name)
            slug = base_slug if base_slug not in existing_slugs else f"{base_slug}-{item_id[:4]}"
            existing_slugs.add(slug)

            try:
                score = int(float(analysis.get("score", 5)))
            except (TypeError, ValueError):
                score = 5

            tool_record = {
                "id": item_id,
                "slug": slug,
                "clean_name": clean_name,
                "tagline": str(analysis.get("tagline", "")),
                "category": str(analysis.get("category", "Productivity")),
                "pricing_model": str(analysis.get("pricing_model", "Freemium")),
                "best_for": str(analysis.get("best_for", "")),
                "alternatives": [str(a) for a in analysis.get("alternatives", [])],
                "seo_review": str(analysis.get("seo_review", "")),
                "telegram_hook": str(analysis.get("telegram_hook", "")),
                "score": score,
                "source_url": link,
                "discovered_at": datetime.now(timezone.utc).isoformat(),
                "sent_telegram": False,
                "sent_newsletter": False,
            }

            if tool_record["score"] >= 7:
                target_url = resolve_affiliate_url(link, affiliates)
                if send_telegram_alert(tool_record, target_url):
                    tool_record["sent_telegram"] = True

            tools.append(tool_record)
            processed_count += 1
            print(f"Hinzugefügt: {tool_record['clean_name']} (Score {tool_record['score']})")

    maybe_send_weekly_newsletter(tools, affiliates)
    build_static_site(tools, affiliates)
    save_json(DATA_FILE, tools)


if __name__ == "__main__":
    main()
