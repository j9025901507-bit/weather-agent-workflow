import argparse
import html
import io
import json
import os
import re
import smtplib
import sys
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import requests
from dotenv import dotenv_values, load_dotenv

# Load environment variables from .env when running locally
load_dotenv()

# Optional fallback if a user stored dotenv lines in a single GitHub Secret named WEATHER
_WEATHER_SECRET_RAW = (os.getenv("WEATHER_ENV") or "").strip()
_WEATHER_SECRET_MAP = dotenv_values(stream=io.StringIO(_WEATHER_SECRET_RAW)) if "=" in _WEATHER_SECRET_RAW else {}


def _get_config(key, default=""):
    """Read config from env var first, falling back to WEATHER_ENV dotenv block or default."""
    val = os.getenv(key)
    if val is not None and val.strip():
        return val.strip()
    fallback = _WEATHER_SECRET_MAP.get(key)
    if fallback is not None and str(fallback).strip():
        return str(fallback).strip()
    return default


# -------- CONFIGURATION --------
LOCATION_NAME = _get_config("LOCATION_NAME", "Coimbatore, Tamil Nadu, India")
LATITUDE = float(_get_config("LATITUDE", "11.0168"))
LONGITUDE = float(_get_config("LONGITUDE", "76.9558"))

GROQ_API_KEY = _get_config("GROQ_API_KEY")
GROQ_MODEL = _get_config("GROQ_MODEL", "openai/gpt-oss-20b")

SMTP_SERVER = _get_config("SMTP_SERVER", "smtp.gmail.com")
SMTP_PORT = int(_get_config("SMTP_PORT", "587"))
SENDER_EMAIL = _get_config("SENDER_EMAIL")
SENDER_PASSWORD = (_get_config("SENDER_PASSWORD") or _get_config("EMAIL_PASSWORD")).replace(" ", "")
RECEIVER_EMAIL = _get_config("RECEIVER_EMAIL") or SENDER_EMAIL

DEFAULT_SCHEDULED_TIME = _get_config("SCHEDULED_TIME", "07:30")

IST = timezone(timedelta(hours=5, minutes=30))
REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; WeatherNewsBot/1.0)"}

WMO_CODES = {
    0: ("Clear Sky", "☀️"),
    1: ("Mainly Clear", "🌤️"),
    2: ("Partly Cloudy", "⛅"),
    3: ("Overcast", "☁️"),
    45: ("Fog", "🌫️"),
    48: ("Depositing Rime Fog", "🌫️"),
    51: ("Light Drizzle", "🌦️"),
    53: ("Moderate Drizzle", "🌦️"),
    55: ("Dense Drizzle", "🌧️"),
    61: ("Slight Rain", "🌦️"),
    63: ("Moderate Rain", "🌧️"),
    65: ("Heavy Rain", "🌧️"),
    71: ("Slight Snow", "❄️"),
    73: ("Moderate Snow", "❄️"),
    75: ("Heavy Snow", "❄️"),
    80: ("Slight Rain Showers", "🌦️"),
    81: ("Moderate Rain Showers", "🌧️"),
    82: ("Violent Rain Showers", "⛈️"),
    95: ("Thunderstorm", "⛈️"),
    96: ("Thunderstorm with Hail", "⛈️"),
    99: ("Severe Thunderstorm", "⛈️"),
}

INTERNATIONAL_FEEDS = [
    ("BBC World News", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("NPR World", "https://feeds.npr.org/1004/rss.xml"),
    ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
]

INDIAN_FEEDS = [
    ("The Hindu", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("NDTV India", "https://feeds.feedburner.com/ndtvnews-india-news"),
    ("Times of India", "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms"),
]


def _now_hms():
    """Return local HH:MM:SS timestamp for console status lines."""
    return datetime.now().strftime("%H:%M:%S")


def describe_weather(code):
    """Return (condition_label, emoji) for an Open-Meteo WMO weather code."""
    return WMO_CODES.get(code, ("Weather Update", "🌡️"))


def _clean_text(raw_text, max_len=200):
    """Strip HTML tags, unescape entities, and normalize whitespace."""
    if not raw_text:
        return ""
    unescaped = html.unescape(raw_text)
    stripped = re.sub(r"<[^>]+>", " ", unescaped)
    normalized = re.sub(r"\s+", " ", stripped).strip()
    if len(normalized) <= max_len:
        return normalized
    return normalized[: max_len - 3].rstrip() + "..."


def geocode_city(city_name):
    """Look up (latitude, longitude, display_label) for a city name."""
    url = "https://geocoding-api.open-meteo.com/v1/search"
    try:
        response = requests.get(
            url,
            params={"name": city_name, "count": 1, "language": "en", "format": "json"},
            timeout=15,
        )
        response.raise_for_status()
        results = response.json().get("results") or []
        if not results:
            return None
        top = results[0]
        parts = [top.get("name"), top.get("admin1"), top.get("country")]
        label = ", ".join(p for p in parts if p)
        return top["latitude"], top["longitude"], label
    except Exception as exc:
        print(f"City lookup failed: {exc}")
        return None


# -------- WEATHER INFORMATION --------
def fetch_current_weather(lat=LATITUDE, lon=LONGITUDE, location_label=LOCATION_NAME):
    """Fetch current weather conditions from Open-Meteo."""
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
        "timezone": "Asia/Kolkata",
    }

    try:
        response = requests.get(url, params=params, timeout=20)
        response.raise_for_status()
        current = response.json().get("current") or {}
        condition, emoji = describe_weather(current.get("weather_code"))
        observed_at = datetime.now(IST).strftime("%A, %d %b %Y • %I:%M %p IST")
        return {
            "location": location_label,
            "datetime": observed_at,
            "temperature": current.get("temperature_2m", "N/A"),
            "condition": condition,
            "emoji": emoji,
            "humidity": current.get("relative_humidity_2m", "N/A"),
            "wind_speed": current.get("wind_speed_10m", "N/A"),
            "error": None,
        }
    except Exception as exc:
        print(f"Weather fetch failed: {exc}")
        return {
            "location": location_label,
            "datetime": datetime.now(IST).strftime("%A, %d %b %Y • %I:%M %p IST"),
            "temperature": "N/A",
            "condition": "Unavailable",
            "emoji": "⚠️",
            "humidity": "N/A",
            "wind_speed": "N/A",
            "error": "Unable to fetch current weather data right now.",
        }


# -------- NEWS FETCHING --------
def _parse_rss_items(xml_bytes, source_name, limit):
    """Extract up to `limit` clean news items from RSS 2.0 or Atom XML."""
    root = ET.fromstring(xml_bytes)
    stories = []

    for item in root.findall(".//item"):
        title = _clean_text(item.findtext("title"), max_len=160)
        link = (item.findtext("link") or "").strip()
        desc = _clean_text(item.findtext("description"), max_len=210)
        if not title or not link.startswith(("http://", "https://")):
            continue
        stories.append(
            {
                "headline": title,
                "description": desc or "Read the full story at the source.",
                "source": source_name,
                "url": link,
            }
        )
        if len(stories) == limit:
            return stories

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns):
        title = _clean_text(entry.findtext("atom:title", default="", namespaces=ns), max_len=160)
        link_el = entry.find("atom:link", ns)
        link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        desc = _clean_text(
            entry.findtext("atom:summary", default="", namespaces=ns)
            or entry.findtext("atom:content", default="", namespaces=ns),
            max_len=210,
        )
        if not title or not link.startswith(("http://", "https://")):
            continue
        stories.append(
            {
                "headline": title,
                "description": desc or "Read the full story at the source.",
                "source": source_name,
                "url": link,
            }
        )
        if len(stories) == limit:
            return stories

    return stories


def fetch_top_news(feeds, count=2, category_label="News"):
    """Fetch exactly `count` top stories by trying reliable RSS feeds in order."""
    for source_name, feed_url in feeds:
        try:
            response = requests.get(feed_url, headers=REQUEST_HEADERS, timeout=8)
            response.raise_for_status()
            items = _parse_rss_items(response.content, source_name, count)
            if len(items) == count:
                return items
        except Exception as exc:
            print(f"{category_label} feed failed ({source_name}): {exc}")
    return []


# -------- HTML EMAIL BUILDER --------
def _render_news_cards(stories, empty_message):
    """Render a list of news story dicts as email-safe dark UI cards."""
    if not stories:
        return (
            '<div style="background-color:#2a1215; border:1px solid #7f1d1d; border-radius:12px; '
            f'padding:14px; color:#fecaca; font-size:14px;">{html.escape(empty_message)}</div>'
        )

    cards = []
    for idx, story in enumerate(stories, start=1):
        headline = html.escape(story["headline"])
        desc = html.escape(story["description"])
        source = html.escape(story["source"])
        url = html.escape(story["url"], quote=True)
        cards.append(
            f"""
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="width:100%; border-collapse:separate; background-color:#162033; border:1px solid #293548; border-radius:12px; margin-bottom:12px;">
              <tr>
                <td style="padding:16px;">
                  <div style="font-size:11px; font-weight:700; color:#38bdf8; text-transform:uppercase; letter-spacing:0.6px; margin-bottom:6px;">
                    #{idx} &bull; {source}
                  </div>
                  <div style="font-size:15px; font-weight:700; line-height:1.4; margin:0 0 8px 0;">
                    <a href="{url}" style="color:#f8fafc; text-decoration:none;">{headline}</a>
                  </div>
                  <p style="margin:0 0 12px 0; font-size:13px; line-height:1.55; color:#cbd5e1;">
                    {desc}
                  </p>
                  <a href="{url}" style="display:inline-block; background-color:#1d4ed8; color:#ffffff; font-size:12px; font-weight:600; text-decoration:none; padding:8px 14px; border-radius:8px;">
                    Read full article &rarr;
                  </a>
                </td>
              </tr>
            </table>
            """
        )
    return "".join(cards)


def build_email_html(weather, international_news, indian_news):
    """Build one mobile-friendly UI-styled HTML email for weather and news."""
    location = html.escape(str(weather["location"]))
    observed_at = html.escape(str(weather["datetime"]))
    condition = html.escape(str(weather["condition"]))
    emoji = weather["emoji"]

    weather_error_html = ""
    if weather.get("error"):
        weather_error_html = (
            '<div style="background-color:#451a03; border-left:4px solid #f59e0b; padding:10px 12px; '
            f'border-radius:8px; margin-bottom:14px; font-size:13px; color:#fde68a;">{html.escape(weather["error"])}</div>'
        )

    intl_html = _render_news_cards(
        international_news,
        "International news is temporarily unavailable.",
    )
    india_html = _render_news_cards(
        indian_news,
        "Indian news is temporarily unavailable.",
    )

    return f"""\
<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  </head>
  <body style="font-family:'Segoe UI', Arial, sans-serif; background-color:#070d1a; margin:0; padding:16px; color:#f8fafc;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px; margin:0 auto; background-color:#0f172a; border:1px solid #1e293b; border-radius:16px; overflow:hidden;">
      <tr>
        <td style="background:linear-gradient(135deg,#1d4ed8,#0284c7); background-color:#1d4ed8; color:#ffffff; padding:24px;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <td>
                <span style="display:inline-block; background-color:rgba(255,255,255,0.18); color:#e0f2fe; font-size:11px; font-weight:700; padding:4px 10px; border-radius:999px; letter-spacing:0.5px; text-transform:uppercase;">
                  Live Briefing
                </span>
                <div style="font-size:20px; font-weight:700; margin-top:10px; color:#ffffff;">{location}</div>
                <div style="font-size:13px; color:#dbeafe; margin-top:4px;">{observed_at}</div>
              </td>
            </tr>
            <tr>
              <td style="padding-top:18px;">
                <span style="font-size:42px; font-weight:800; color:#ffffff; vertical-align:middle;">{emoji} {weather['temperature']} °C</span>
                <div style="font-size:15px; color:#e0f2fe; margin-top:6px;">{condition}</div>
              </td>
            </tr>
          </table>
        </td>
      </tr>

      <tr>
        <td style="padding:20px;">
          <div style="font-size:16px; font-weight:700; color:#f8fafc; margin-bottom:12px; padding-bottom:8px; border-bottom:1px solid #1e293b;">
            Current Weather
          </div>
          {weather_error_html}

          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="width:100%; margin-bottom:20px;">
            <tr>
              <td width="50%" style="padding:0 6px 10px 0; vertical-align:top;">
                <div style="background-color:#162033; border:1px solid #293548; border-radius:12px; padding:14px;">
                  <div style="font-size:11px; color:#94a3b8; text-transform:uppercase; letter-spacing:0.5px;">Temperature</div>
                  <div style="font-size:20px; font-weight:700; color:#38bdf8; margin-top:6px;">{weather['temperature']} °C</div>
                </div>
              </td>
              <td width="50%" style="padding:0 0 10px 6px; vertical-align:top;">
                <div style="background-color:#162033; border:1px solid #293548; border-radius:12px; padding:14px;">
                  <div style="font-size:11px; color:#94a3b8; text-transform:uppercase; letter-spacing:0.5px;">Condition</div>
                  <div style="font-size:18px; font-weight:700; color:#f8fafc; margin-top:6px;">{emoji} {condition}</div>
                </div>
              </td>
            </tr>
            <tr>
              <td width="50%" style="padding:0 6px 0 0; vertical-align:top;">
                <div style="background-color:#162033; border:1px solid #293548; border-radius:12px; padding:14px;">
                  <div style="font-size:11px; color:#94a3b8; text-transform:uppercase; letter-spacing:0.5px;">Humidity</div>
                  <div style="font-size:20px; font-weight:700; color:#f8fafc; margin-top:6px;">{weather['humidity']} %</div>
                </div>
              </td>
              <td width="50%" style="padding:0 0 0 6px; vertical-align:top;">
                <div style="background-color:#162033; border:1px solid #293548; border-radius:12px; padding:14px;">
                  <div style="font-size:11px; color:#94a3b8; text-transform:uppercase; letter-spacing:0.5px;">Wind Speed</div>
                  <div style="font-size:20px; font-weight:700; color:#f8fafc; margin-top:6px;">{weather['wind_speed']} km/h</div>
                </div>
              </td>
            </tr>
          </table>

          <div style="font-size:16px; font-weight:700; color:#f8fafc; margin-bottom:12px; padding-bottom:8px; border-bottom:1px solid #1e293b;">
            &#127757; International News <span style="font-size:12px; color:#94a3b8; font-weight:400;">&bull; Top 2</span>
          </div>
          {intl_html}

          <div style="font-size:16px; font-weight:700; color:#f8fafc; margin:20px 0 12px 0; padding-bottom:8px; border-bottom:1px solid #1e293b;">
            &#127470;&#127475; Indian News <span style="font-size:12px; color:#94a3b8; font-weight:400;">&bull; Top 2</span>
          </div>
          {india_html}

          <div style="margin-top:20px; padding-top:14px; border-top:1px solid #1e293b; font-size:12px; color:#64748b; text-align:center;">
            Automated Daily Weather &amp; News Briefing &bull; Coimbatore, India
          </div>
        </td>
      </tr>
    </table>
  </body>
</html>
"""


# -------- GMAIL SMTP SENDING --------
def send_email(html_body, location_label=LOCATION_NAME, recipient=RECEIVER_EMAIL):
    """Send the combined HTML briefing using the configured Gmail SMTP settings."""
    target_email = (recipient or RECEIVER_EMAIL or SENDER_EMAIL).strip()
    missing = [
        name
        for name, val in [
            ("SENDER_EMAIL", SENDER_EMAIL),
            ("SENDER_PASSWORD", SENDER_PASSWORD),
            ("RECEIVER_EMAIL", target_email),
        ]
        if not val
    ]
    if missing:
        print(f"Email configuration error: missing {', '.join(missing)} in environment / GitHub Secrets.")
        return False

    date_str = datetime.now(IST).strftime("%Y-%m-%d")
    subject = f"Daily Weather & News Briefing ({location_label}) - {date_str}"

    msg = MIMEMultipart("alternative")
    msg["From"] = SENDER_EMAIL
    msg["To"] = target_email
    msg["Subject"] = subject
    msg.attach(MIMEText(html_body, "html"))

    try:
        try:
            with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=10) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(SENDER_EMAIL, SENDER_PASSWORD)
                server.send_message(msg)
        except (smtplib.SMTPServerDisconnected, OSError) as first_err:
            print(f"Port {SMTP_PORT} failed ({type(first_err).__name__}: {first_err}); retrying via SSL port 465...")
            with smtplib.SMTP_SSL(SMTP_SERVER, 465, timeout=15) as server:
                server.login(SENDER_EMAIL, SENDER_PASSWORD)
                server.send_message(msg)

        print(f"[{_now_hms()}] Email sent successfully to {target_email}.")
        return True
    except smtplib.SMTPAuthenticationError as exc:
        print(
            f"Gmail SMTP authentication failed ({exc.smtp_code}): "
            "check SENDER_EMAIL and ensure SENDER_PASSWORD is a valid 16-letter Google App Password."
        )
        return False
    except Exception as exc:
        print(f"Gmail SMTP error ({type(exc).__name__}): {exc}")
        return False


def run_briefing(
    lat=LATITUDE,
    lon=LONGITUDE,
    location_label=LOCATION_NAME,
    dry_run=False,
    save_html=None,
    recipient=RECEIVER_EMAIL,
):
    """Fetch weather and news, build HTML briefing, and send or preview."""
    weather = fetch_current_weather(lat=lat, lon=lon, location_label=location_label)
    international_news = fetch_top_news(INTERNATIONAL_FEEDS, count=2, category_label="International news")
    indian_news = fetch_top_news(INDIAN_FEEDS, count=2, category_label="Indian news")

    print(
        f"[{_now_hms()}] {weather['location']} | {weather['temperature']} °C, "
        f"{weather['condition']}, Humidity {weather['humidity']}%, Wind {weather['wind_speed']} km/h"
    )
    print(f"[{_now_hms()}] News loaded: {len(international_news)} international, {len(indian_news)} Indian")

    html_body = build_email_html(weather, international_news, indian_news)

    if save_html:
        Path(save_html).write_text(html_body, encoding="utf-8")
        print(f"Saved HTML preview to {save_html}")

    if dry_run:
        print("Dry-run mode enabled: skipping SMTP email send.")
        return True

    return send_email(html_body, location_label=location_label, recipient=recipient)


# -------- NATURAL LANGUAGE + INTERACTIVE MENU --------
def _parse_instruction_local(instruction):
    """Parse city, HH:MM schedule, and send intent locally without LLM."""
    text = instruction.strip()
    lower = text.lower()

    time_match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    scheduled_time = f"{int(time_match.group(1)):02d}:{time_match.group(2)}" if time_match else None

    city_match = re.search(r"\b(?:in|for|at)\s+([A-Za-z][A-Za-z\s]{1,30}?)(?:\s+(?:at|to|and|now|every)\b|$)", text, re.I)
    city = city_match.group(1).strip() if city_match else None
    if city and city.lower() in {"morning", "evening", "night", "today"}:
        city = None

    action = "schedule" if scheduled_time and "send" not in lower else "send_now"
    if any(word in lower for word in ("preview", "check only", "show", "display")) and "send" not in lower:
        action = "preview"

    return {"action": action, "city": city, "time": scheduled_time}


def interpret_instruction(instruction):
    """Interpret a natural-language user instruction via Groq (with local fallback)."""
    if not GROQ_API_KEY:
        return _parse_instruction_local(instruction)

    prompt = (
        "Extract intent from this Weather & News Email Agent instruction as strict JSON with keys: "
        '"action" ("send_now" | "preview" | "schedule"), "city" (string or null), "time" ("HH:MM" 24h or null).\n'
        f'Instruction: "{instruction}"'
    )
    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": GROQ_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": 120,
            },
            timeout=15,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        match = re.search(r"\{.*\}", content, re.S)
        if match:
            parsed = json.loads(match.group(0))
            return {
                "action": parsed.get("action") or "send_now",
                "city": parsed.get("city"),
                "time": parsed.get("time"),
            }
    except Exception:
        pass
    return _parse_instruction_local(instruction)


class AutonomousAgent:
    """Background daily scheduler for sending weather and news emails."""

    def __init__(self):
        self.scheduled_time = DEFAULT_SCHEDULED_TIME
        self.lat = LATITUDE
        self.lon = LONGITUDE
        self.location_label = LOCATION_NAME
        self._stop_event = threading.Event()
        self._thread = None
        self._last_sent_date = None

    @property
    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        """Start the autonomous email loop in a background thread."""
        if self.is_running:
            print(f"[{_now_hms()}] Email agent is already running (daily at {self.scheduled_time})")
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        print(f"[{_now_hms()}] Email agent started (scheduled daily at {self.scheduled_time})")

    def stop(self):
        """Stop the autonomous email loop if active."""
        if self.is_running:
            self._stop_event.set()
            self._thread.join(timeout=2)
            self._thread = None
            print(f"[{_now_hms()}] Email agent stopped")

    def _loop(self):
        while not self._stop_event.is_set():
            now = datetime.now()
            today_str = now.strftime("%Y-%m-%d")
            if now.strftime("%H:%M") == self.scheduled_time and self._last_sent_date != today_str:
                self._last_sent_date = today_str
                run_briefing(lat=self.lat, lon=self.lon, location_label=self.location_label)
            self._stop_event.wait(15)


def run_interactive_console():
    """Run the interactive AI Weather Agent console menu."""
    agent = AutonomousAgent()

    while True:
        print("\n=====================================")
        print("       AI WEATHER AGENT")
        print("=====================================")
        print("1. Enter natural-language instruction")
        print("2. Set scheduled time & send weather")
        print("3. Start autonomous email agent")
        print("4. Exit")
        print()

        try:
            choice = input("Select an option: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            agent.stop()
            break

        if choice == "1":
            try:
                instruction = input("Enter instruction: ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if not instruction:
                continue

            intent = interpret_instruction(instruction)
            lat, lon, label = agent.lat, agent.lon, agent.location_label
            if intent.get("city"):
                geo = geocode_city(intent["city"])
                if geo:
                    lat, lon, label = geo
                else:
                    print(f"[{_now_hms()}] City '{intent['city']}' not found; using {label}.")

            if intent.get("time"):
                agent.scheduled_time = intent["time"]
                print(f"[{_now_hms()}] Scheduled time updated to {agent.scheduled_time}")

            if intent.get("action") == "preview":
                run_briefing(lat=lat, lon=lon, location_label=label, dry_run=True)
            elif intent.get("action") == "send_now":
                run_briefing(lat=lat, lon=lon, location_label=label, dry_run=False)

        elif choice == "2":
            try:
                new_time = input(f"Enter scheduled time (HH:MM, current {agent.scheduled_time}): ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if new_time:
                if re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", new_time):
                    hh, mm = new_time.split(":")
                    agent.scheduled_time = f"{int(hh):02d}:{mm}"
                    print(f"[{_now_hms()}] Scheduled time set to {agent.scheduled_time}")
                else:
                    print("Invalid time format. Use 24-hour HH:MM (e.g. 07:30).")
                    continue
            run_briefing(lat=agent.lat, lon=agent.lon, location_label=agent.location_label)

        elif choice == "3":
            agent.start()
            print("Press Enter to stop the autonomous agent and return to menu...")
            try:
                input()
            except (EOFError, KeyboardInterrupt):
                print()
            agent.stop()

        elif choice == "4":
            agent.stop()
            print(f"[{_now_hms()}] Goodbye!")
            break

        else:
            print("Invalid option. Please choose 1, 2, 3, or 4.")


def parse_args():
    """Parse CLI flags for headless GitHub Actions runs vs local console mode."""
    parser = argparse.ArgumentParser(description="Automated Weather and News Email System")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run once headlessly and exit (used by GitHub Actions)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch weather and news and verify HTML generation without sending email",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Start the interactive terminal menu",
    )
    parser.add_argument(
        "--save-html",
        type=str,
        default=None,
        help="Optional file path to save the generated HTML email preview",
    )
    return parser.parse_args()


def main():
    """Run headless briefing in CI/flags or interactive console locally."""
    args = parse_args()
    dry_run = args.dry_run or os.getenv("DRY_RUN", "").strip().lower() in ("1", "true", "yes")
    is_ci = os.getenv("GITHUB_ACTIONS", "").strip().lower() == "true"

    if args.once or dry_run or is_ci or (not args.interactive and not sys.stdin.isatty()):
        ok = run_briefing(dry_run=dry_run, save_html=args.save_html)
        return 0 if ok else 1

    run_interactive_console()
    return 0


if __name__ == "__main__":
    sys.exit(main())
