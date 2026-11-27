import html
import re
import smtplib
import webbrowser
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import requests

from config import settings

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-().]{7,18}\d)")
IGNORED_EMAIL_DOMAINS = {"example.com", "sentry.io", "wixpress.com", "domain.com"}
IGNORED_EMAIL_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
SKIP_DOMAINS = {
    "wikipedia.org",
    "youtube.com",
    "pinterest.com",
    "reddit.com",
    "quora.com",
    "amazon.com",
}


def _extract_contacts_from_html(raw_html: str, base_url: str) -> dict[str, Any]:
    title = ""
    description = ""
    social_links: list[str] = []
    contact_page = ""

    if BeautifulSoup is not None:
        soup = BeautifulSoup(raw_html, "html.parser")
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        if meta and meta.get("content"):
            description = str(meta["content"]).strip()

        for tag in soup.find_all("a", href=True):
            href = tag["href"].strip()
            low = href.lower()
            if any(s in low for s in ("linkedin.com", "instagram.com", "facebook.com", "wa.me")):
                if href not in social_links:
                    social_links.append(href)
            if not contact_page and ("contact" in low or "contact" in tag.get_text(" ", strip=True).lower()):
                resolved = urljoin(base_url, href)
                if urlparse(resolved).netloc == urlparse(base_url).netloc:
                    contact_page = resolved
        visible_text = soup.get_text(" ", strip=True)
    else:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.I | re.S)
        if title_match:
            title = html.unescape(title_match.group(1)).strip()
        meta_match = re.search(
            r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
            raw_html,
            re.I | re.S,
        )
        if meta_match:
            description = html.unescape(meta_match.group(1)).strip()
        for href in re.findall(r'href=["\']([^"\']+)["\']', raw_html, re.I):
            low = href.lower()
            if any(s in low for s in ("linkedin.com", "instagram.com", "facebook.com", "wa.me")):
                if href not in social_links:
                    social_links.append(href)
            if not contact_page and "contact" in low:
                resolved = urljoin(base_url, href)
                if urlparse(resolved).netloc == urlparse(base_url).netloc:
                    contact_page = resolved
        visible_text = re.sub(r"<[^>]+>", " ", raw_html)

    emails: list[str] = []
    for match in EMAIL_RE.findall(raw_html + " " + visible_text):
        cleaned = match.strip().lower()
        domain = cleaned.split("@")[-1]
        if cleaned.endswith(IGNORED_EMAIL_EXTS) or domain in IGNORED_EMAIL_DOMAINS:
            continue
        if cleaned not in emails:
            emails.append(cleaned)

    phones: list[str] = []
    for match in PHONE_RE.findall(visible_text):
        digits = re.sub(r"\D", "", match)
        if 8 <= len(digits) <= 15:
            cleaned_phone = re.sub(r"\s+", " ", match).strip()
            if cleaned_phone not in phones:
                phones.append(cleaned_phone)
        if len(phones) >= 5:
            break

    return {
        "title": title[:160],
        "description": description[:300],
        "emails": emails[:5],
        "phones": phones[:5],
        "social_links": social_links[:6],
        "contact_page": contact_page,
    }


def scrape_website_contacts(url: str) -> dict[str, Any]:
    """Fetch a business website (and its contact page if needed) to extract email/phone/social info."""
    if not url:
        return {"ok": False, "error": "URL missing"}
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    try:
        resp = requests.get(url, headers=HEADERS, timeout=8, allow_redirects=True)
        resp.raise_for_status()
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc)}

    data = _extract_contacts_from_html(resp.text, resp.url)

    # Check contact page if homepage has no emails
    if not data["emails"] and data["contact_page"]:
        try:
            c_resp = requests.get(data["contact_page"], headers=HEADERS, timeout=6)
            if c_resp.ok:
                c_data = _extract_contacts_from_html(c_resp.text, c_resp.url)
                data["emails"] = c_data["emails"] or data["emails"]
                if not data["phones"]:
                    data["phones"] = c_data["phones"]
                for link in c_data["social_links"]:
                    if link not in data["social_links"]:
                        data["social_links"].append(link)
        except Exception:
            pass

    return {
        "ok": True,
        "url": resp.url,
        "title": data["title"],
        "description": data["description"],
        "emails": data["emails"],
        "phones": data["phones"],
        "social_links": data["social_links"][:6],
    }


def _search_via_serpapi(query: str, max_results: int) -> list[dict[str, Any]]:
    resp = requests.get(
        "https://serpapi.com/search.json",
        params={"engine": "google_maps", "q": query, "api_key": settings.serpapi_key},
        timeout=15,
    )
    resp.raise_for_status()
    results = []
    for item in resp.json().get("local_results", [])[:max_results]:
        results.append(
            {
                "business_name": item.get("title", ""),
                "website": item.get("website", ""),
                "phone": item.get("phone", ""),
                "email": "",
                "summary": item.get("address") or item.get("type") or "",
                "source": "serpapi_maps",
            }
        )
    return results


def _search_via_google_places(query: str, max_results: int) -> list[dict[str, Any]]:
    resp = requests.get(
        "https://maps.googleapis.com/maps/api/place/textsearch/json",
        params={"query": query, "key": settings.google_places_api_key},
        timeout=15,
    )
    resp.raise_for_status()
    results = []
    for item in resp.json().get("results", [])[:max_results]:
        results.append(
            {
                "business_name": item.get("name", ""),
                "website": "",
                "phone": "",
                "email": "",
                "summary": item.get("formatted_address", ""),
                "source": "google_places",
            }
        )
    return results


def _decode_ddg_redirect(href: str) -> str:
    if "uddg=" in href:
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    if href.startswith("//"):
        return f"https:{href}"
    return href


def _search_via_duckduckgo(query: str, max_results: int) -> list[dict[str, Any]]:
    resp = requests.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query},
        headers=HEADERS,
        timeout=12,
    )
    resp.raise_for_status()
    candidates: list[dict[str, Any]] = []

    if BeautifulSoup is not None:
        soup = BeautifulSoup(resp.text, "html.parser")
        for block in soup.select(".result"):
            link_tag = block.select_one("a.result__a")
            if not link_tag:
                continue
            href = _decode_ddg_redirect(link_tag.get("href", ""))
            title = link_tag.get_text(" ", strip=True)
            snippet_tag = block.select_one(".result__snippet")
            snippet = snippet_tag.get_text(" ", strip=True) if snippet_tag else ""
            candidates.append({"title": title, "url": href, "snippet": snippet})
    else:
        for href, title in re.findall(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            resp.text,
            re.I | re.S,
        ):
            clean_title = re.sub(r"<[^>]+>", "", html.unescape(title)).strip()
            candidates.append({"title": clean_title, "url": _decode_ddg_redirect(href), "snippet": ""})

    results: list[dict[str, Any]] = []
    seen_domains: set[str] = set()
    for item in candidates:
        url = item["url"]
        domain = urlparse(url).netloc.lower().lstrip("www.")
        if not domain or any(skip in domain for skip in SKIP_DOMAINS) or domain in seen_domains:
            continue
        seen_domains.add(domain)
        results.append(
            {
                "business_name": item["title"].split(" - ")[0].split(" | ")[0].strip()[:120],
                "website": url,
                "phone": "",
                "email": "",
                "summary": item["snippet"][:240],
                "source": "duckduckgo_web",
            }
        )
        if len(results) >= max_results:
            break

    return results


def search_business_leads(
    niche: str, location: str, max_results: int = 6, enrich_websites: bool = True
) -> dict[str, Any]:
    """Search for business leads by niche & location and optionally scrape contact info."""
    max_results = max(1, min(int(max_results), 15))
    query = f"{niche.strip()} in {location.strip()} contact"

    raw_leads: list[dict[str, Any]] = []
    provider_used = "duckduckgo_web"

    try:
        if settings.serpapi_key:
            provider_used = "serpapi_maps"
            raw_leads = _search_via_serpapi(f"{niche} in {location}", max_results)
        elif settings.google_places_api_key:
            provider_used = "google_places"
            raw_leads = _search_via_google_places(f"{niche} in {location}", max_results)
        else:
            raw_leads = _search_via_duckduckgo(query, max_results)
    except Exception as exc:
        return {"ok": False, "error": f"Lead search failed ({provider_used}): {exc}", "leads": []}

    enriched: list[dict[str, Any]] = []
    for item in raw_leads:
        lead = {
            **item,
            "niche": niche.strip(),
            "location": location.strip(),
            "social_links": [],
        }
        if enrich_websites and lead.get("website"):
            info = scrape_website_contacts(lead["website"])
            if info.get("ok"):
                if info.get("emails") and not lead["email"]:
                    lead["email"] = info["emails"][0]
                if info.get("phones") and not lead["phone"]:
                    lead["phone"] = info["phones"][0]
                if info.get("description") and not lead["summary"]:
                    lead["summary"] = info["description"]
                lead["social_links"] = info.get("social_links", [])
        enriched.append(lead)

    return {
        "ok": True,
        "provider": provider_used,
        "count": len(enriched),
        "leads": enriched,
    }


def open_whatsapp_chat(phone_number: str, message: str) -> dict[str, Any]:
    """Open WhatsApp Web with a properly URL-encoded pre-filled message."""
    digits = re.sub(r"\D", "", phone_number or "")
    if len(digits) < 8:
        return {"ok": False, "error": "Valid phone number (with country code, e.g. 923001234567) zaroori hai."}
    encoded_msg = quote(message or "")
    url = f"https://web.whatsapp.com/send?phone={digits}&text={encoded_msg}"
    webbrowser.open(url)
    return {"ok": True, "url": url, "phone": digits}


def send_smtp_email(to_email: str, subject: str, body: str) -> dict[str, Any]:
    """Send an outreach email using SMTP credentials configured in .env."""
    if not (settings.smtp_host and settings.smtp_user and settings.smtp_password):
        return {
            "ok": False,
            "error": "SMTP configured nahi hai. .env mein SMTP_HOST, SMTP_USER, aur SMTP_PASSWORD set karein.",
        }
    if not to_email or "@" not in to_email:
        return {"ok": False, "error": "Valid recipient email address zaroori hai."}

    msg = EmailMessage()
    msg["From"] = settings.smtp_user
    msg["To"] = to_email.strip()
    msg["Subject"] = subject.strip()
    msg.set_content(body)

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        return {"ok": True, "to": to_email, "subject": subject}
    except Exception as exc:
        return {"ok": False, "error": f"Email send failed: {exc}"}
