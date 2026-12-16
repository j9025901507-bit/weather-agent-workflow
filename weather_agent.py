import argparse
import html
import os
import re
import smtplib
import time
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests
import schedule
from dotenv import load_dotenv

# Load credentials from .env
load_dotenv()

# -------- CONFIGURATION --------
DEFAULT_CITY = "Coimbatore, Tamil Nadu"
LATITUDE = 11.0168
LONGITUDE = 76.9558

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = "openai/gpt-oss-20b"

SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 587

SENDER_EMAIL = os.getenv("SENDER_EMAIL")
SENDER_PASSWORD = (os.getenv("SENDER_PASSWORD") or "").replace(" ", "")
RECEIVER_EMAIL = os.getenv("RECEIVER_EMAIL")

SCHEDULED_TIME = "07:30"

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


def describe_weather(code):
    """Return (label, emoji) for an Open-Meteo WMO weather code."""
    return WMO_CODES.get(code, ("Weather Update", "🌡️"))


# -------- CITY GEOCODING --------
def geocode_city(city_name):
    """Look up latitude, longitude, and display label for a city name."""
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
    except Exception as e:
        print("Geocoding Error:", e)
        return None


# -------- FETCH WEATHER --------
def fetch_weather_data(lat, lon):
    """Fetch current conditions and 7-day forecast from Open-Meteo."""
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max,sunrise,sunset",
        "timezone": "auto",
    }

    try:
        response = requests.get(url, params=params, timeout=20)
        response.raise_for_status()
        print("Weather data fetched successfully!")
        return response.json()
    except Exception as e:
        print("Weather Error:", e)
        return None


# -------- WEATHER ALERTS --------
def get_weather_alerts(weather_data):
    """Return a list of caution messages for high rain, heat, UV, or wind."""
    current = weather_data["current"]
    daily = weather_data["daily"]
    alerts = []

    rain = daily["precipitation_probability_max"][0]
    temp_max = daily["temperature_2m_max"][0]
    uv_max = daily.get("uv_index_max", [0])[0]
    wind = current["wind_speed_10m"]

    if rain >= 50:
        alerts.append(f"High rain chance ({rain}%): carry an umbrella or raincoat.")
    if temp_max >= 35:
        alerts.append(f"High heat expected ({temp_max} °C): stay hydrated and avoid midday sun.")
    if uv_max >= 8:
        alerts.append(f"Very high UV index ({uv_max}): wear sunscreen and sunglasses.")
    if wind >= 30:
        alerts.append(f"Strong winds ({wind} km/h): drive carefully on two-wheelers.")
    return alerts


# -------- GROQ AI GUIDANCE --------
def _fallback_guidance(weather_data):
    """Return concise local guidance when Groq is unavailable."""
    current = weather_data["current"]
    daily = weather_data["daily"]
    rain = daily["precipitation_probability_max"][0]
    temp = current["temperature_2m"]
    wind = current["wind_speed_10m"]

    umbrella = "Carry an umbrella today." if rain >= 40 else "No umbrella needed today."
    transport = (
        "A car or cab is preferable."
        if rain >= 50 or wind >= 25 or temp >= 35
        else "A bike or car is comfortable for travel."
    )
    return f"{umbrella} {transport}"


def get_llm_guidance(weather_data, city_label=DEFAULT_CITY):
    """Generate travel advice from weather data using the Groq API."""
    if not GROQ_API_KEY:
        return _fallback_guidance(weather_data)

    current = weather_data["current"]
    daily = weather_data["daily"]
    condition, _ = describe_weather(current.get("weather_code"))

    prompt = (
        f"Weather in {city_label}:\n"
        f"Condition: {condition}\n"
        f"Temperature: {current['temperature_2m']} °C (Feels like {current['apparent_temperature']} °C)\n"
        f"Min/Max: {daily['temperature_2m_min'][0]} °C / {daily['temperature_2m_max'][0]} °C\n"
        f"Humidity: {current['relative_humidity_2m']}%\n"
        f"Wind Speed: {current['wind_speed_10m']} km/h\n"
        f"Rain Probability: {daily['precipitation_probability_max'][0]}%\n"
        f"Max UV Index: {daily.get('uv_index_max', ['N/A'])[0]}\n\n"
        "Provide brief, structured, professional travel guidance as 3 short bullet points (no Markdown tables):\n"
        "- Umbrella recommendation\n"
        "- Best transport (bike vs car)\n"
        "- Clothing and hydration tip"
    )

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": GROQ_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.5,
        "max_tokens": 600,
    }

    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=60,
        )
        response.raise_for_status()
        guidance = response.json()["choices"][0]["message"]["content"]
        print("AI guidance generated successfully!")
        return guidance
    except Exception as e:
        print("Groq Error:", e)
        return _fallback_guidance(weather_data)


# -------- HTML FORMATTERS --------
def markdown_to_html(text):
    """Convert basic LLM Markdown (**bold**, headings, bullets) to clean HTML."""
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    lines = []
    for raw in escaped.splitlines():
        stripped = raw.strip()
        if stripped.startswith(("- ", "* ")):
            lines.append(f"&bull; {stripped[2:]}")
        else:
            lines.append(stripped)
    return "<br>".join(lines)


def _format_time_hhmm(iso_str):
    """Extract HH:MM from an ISO timestamp string."""
    return iso_str.split("T")[1][:5] if "T" in iso_str else iso_str


def build_email_html(weather_data, guidance, city_label=DEFAULT_CITY):
    """Build a styled, mobile-friendly HTML weather report with 7-day forecast."""
    current = weather_data["current"]
    daily = weather_data["daily"]
    condition, emoji = describe_weather(current.get("weather_code"))
    alerts = get_weather_alerts(weather_data)

    sunrise = _format_time_hhmm(daily["sunrise"][0])
    sunset = _format_time_hhmm(daily["sunset"][0])
    uv_max = daily.get("uv_index_max", ["-"])[0]
    advice_html = markdown_to_html(guidance)

    alert_banner = ""
    if alerts:
        items = "".join(f"<li>{html.escape(a)}</li>" for a in alerts)
        alert_banner = f"""
        <div style="background:#fff4e5; border-left:4px solid #f59e0b; padding:12px 14px; border-radius:8px; margin:16px 0;">
          <strong style="color:#b45309;">Weather Alerts</strong>
          <ul style="margin:6px 0 0 18px; padding:0; color:#78350f;">{items}</ul>
        </div>"""

    forecast_rows = []
    for idx, day_str in enumerate(daily["time"]):
        day_label = datetime.strptime(day_str, "%Y-%m-%d").strftime("%a, %d %b")
        d_cond, d_emoji = describe_weather(daily["weather_code"][idx])
        d_min = daily["temperature_2m_min"][idx]
        d_max = daily["temperature_2m_max"][idx]
        d_rain = daily["precipitation_probability_max"][idx]
        bg = "#f9fafb" if idx % 2 else "#ffffff"
        forecast_rows.append(
            f'<tr style="background:{bg};">'
            f'<td style="padding:8px 10px; border-bottom:1px solid #e5e7eb;">{day_label}</td>'
            f'<td style="padding:8px 10px; border-bottom:1px solid #e5e7eb;">{d_emoji} {d_cond}</td>'
            f'<td style="padding:8px 10px; border-bottom:1px solid #e5e7eb;">{d_min}° / {d_max}°C</td>'
            f'<td style="padding:8px 10px; border-bottom:1px solid #e5e7eb;">{d_rain}%</td>'
            "</tr>"
        )
    forecast_html = "".join(forecast_rows)

    return f"""\
<html>
  <body style="font-family: 'Segoe UI', Arial, sans-serif; background:#f3f4f6; margin:0; padding:16px; color:#1f2937;">
    <div style="max-width:620px; margin:0 auto; background:#ffffff; border-radius:14px; overflow:hidden; box-shadow:0 4px 16px rgba(0,0,0,0.08);">
      <div style="background:linear-gradient(135deg,#1d4ed8,#0ea5e9); color:#ffffff; padding:24px;">
        <div style="font-size:13px; opacity:0.9;">{html.escape(city_label)} &bull; {datetime.now().strftime('%A, %d %b %Y')}</div>
        <div style="font-size:36px; font-weight:700; margin:8px 0 4px 0;">{emoji} {current['temperature_2m']} °C</div>
        <div style="font-size:15px; opacity:0.95;">{condition} &bull; Feels like {current['apparent_temperature']} °C</div>
      </div>

      <div style="padding:20px 24px;">
        {alert_banner}

        <table style="width:100%; border-collapse:collapse; margin-top:8px;">
          <thead>
            <tr style="background:#f2f4f8; text-align:left;">
              <th style="padding:10px; border:1px solid #e5e7eb; text-align:left;">Metric</th>
              <th style="padding:10px; border:1px solid #e5e7eb; text-align:left;">Today's Value</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td style="padding:10px; border:1px solid #e5e7eb;">Min / Max Temperature</td>
              <td style="padding:10px; border:1px solid #e5e7eb;">{daily['temperature_2m_min'][0]} °C / {daily['temperature_2m_max'][0]} °C</td>
            </tr>
            <tr>
              <td style="padding:10px; border:1px solid #e5e7eb;">Humidity</td>
              <td style="padding:10px; border:1px solid #e5e7eb;">{current['relative_humidity_2m']} %</td>
            </tr>
            <tr>
              <td style="padding:10px; border:1px solid #e5e7eb;">Wind Speed</td>
              <td style="padding:10px; border:1px solid #e5e7eb;">{current['wind_speed_10m']} km/h</td>
            </tr>
            <tr>
              <td style="padding:10px; border:1px solid #e5e7eb;">Rain Probability</td>
              <td style="padding:10px; border:1px solid #e5e7eb;">{daily['precipitation_probability_max'][0]} %</td>
            </tr>
            <tr>
              <td style="padding:10px; border:1px solid #e5e7eb;">Max UV Index</td>
              <td style="padding:10px; border:1px solid #e5e7eb;">{uv_max}</td>
            </tr>
            <tr>
              <td style="padding:10px; border:1px solid #e5e7eb;">Sunrise / Sunset</td>
              <td style="padding:10px; border:1px solid #e5e7eb;">{sunrise} / {sunset}</td>
            </tr>
          </tbody>
        </table>

        <div style="background:#eff6ff; border:1px solid #bfdbfe; border-radius:10px; padding:16px; margin-top:20px;">
          <h3 style="margin:0 0 8px 0; color:#1e40af; font-size:16px;">AI Travel Guidance</h3>
          <div style="font-size:14px; line-height:1.6; color:#1f2937;">{advice_html}</div>
        </div>

        <h3 style="margin:22px 0 8px 0; font-size:16px; color:#111827;">7-Day Forecast</h3>
        <table style="width:100%; border-collapse:collapse; font-size:13px;">
          <thead>
            <tr style="background:#f2f4f8; text-align:left;">
              <th style="padding:8px 10px; border-bottom:1px solid #d1d5db; text-align:left;">Day</th>
              <th style="padding:8px 10px; border-bottom:1px solid #d1d5db; text-align:left;">Condition</th>
              <th style="padding:8px 10px; border-bottom:1px solid #d1d5db; text-align:left;">Min / Max</th>
              <th style="padding:8px 10px; border-bottom:1px solid #d1d5db; text-align:left;">Rain</th>
            </tr>
          </thead>
          <tbody>{forecast_html}</tbody>
        </table>

        <p style="color:#6b7280; font-size:12px; margin-top:20px; text-align:center;">
          Automated Weather &amp; Travel AI Agent Update
        </p>
      </div>
    </div>
  </body>
</html>
"""


# -------- SEND GMAIL --------
def send_email(weather_data, guidance, city_label=DEFAULT_CITY):
    """Send an HTML weather report via Gmail SMTP."""
    if not all([SENDER_EMAIL, SENDER_PASSWORD, RECEIVER_EMAIL]):
        print("Gmail Error: Missing SENDER_EMAIL, SENDER_PASSWORD, or RECEIVER_EMAIL in .env")
        return False

    subject = f"Daily Weather & Travel Guidance ({city_label}) - {datetime.now().strftime('%Y-%m-%d')}"
    html_body = build_email_html(weather_data, guidance, city_label)

    msg = MIMEMultipart("alternative")
    msg["From"] = SENDER_EMAIL
    msg["To"] = RECEIVER_EMAIL
    msg["Subject"] = subject
    msg.attach(MIMEText(html_body, "html"))

    try:
        try:
            with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=15) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(SENDER_EMAIL, SENDER_PASSWORD)
                server.send_message(msg)
        except (smtplib.SMTPServerDisconnected, OSError):
            with smtplib.SMTP_SSL(SMTP_SERVER, 465, timeout=15) as server:
                server.login(SENDER_EMAIL, SENDER_PASSWORD)
                server.send_message(msg)

        print("SUCCESS: Email sent successfully!")
        return True
    except Exception as e:
        print("Gmail Error:", e)
        return False


# -------- MAIN JOB --------
def job(lat=LATITUDE, lon=LONGITUDE, city_label=DEFAULT_CITY, send_mail=True):
    """Fetch weather, print summary, generate guidance, and optionally send email."""
    print("\n================================")
    print("Starting Weather AI Agent")
    print(datetime.now())
    print("================================")

    data = fetch_weather_data(lat, lon)
    if data:
        current = data["current"]
        daily = data["daily"]
        condition, _ = describe_weather(current.get("weather_code"))
        alerts = get_weather_alerts(data)

        print("--------------------------------")
        print(f"City        : {city_label}")
        print(f"Condition   : {condition}")
        print(f"Temperature : {current['temperature_2m']} °C (Feels like {current['apparent_temperature']} °C)")
        print(f"Min / Max   : {daily['temperature_2m_min'][0]} °C / {daily['temperature_2m_max'][0]} °C")
        print(f"Humidity    : {current['relative_humidity_2m']} %")
        print(f"Wind Speed  : {current['wind_speed_10m']} km/h")
        print(f"Rain Prob   : {daily['precipitation_probability_max'][0]} %")
        print(f"Max UV      : {daily.get('uv_index_max', ['-'])[0]}")
        if alerts:
            print("Alerts      :", " | ".join(alerts))

        guidance = get_llm_guidance(data, city_label)
        print("--------------------------------")
        print("AI Travel Guidance:\n" + guidance)
        print("--------------------------------")

        if send_mail:
            send_email(data, guidance, city_label)

    print("Weather Agent Task Completed!")


# -------- MAIN PROGRAM --------
def parse_args():
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Weather & Travel AI Agent")
    parser.add_argument("--once", action="store_true", help="Run once and exit without starting the scheduler")
    parser.add_argument("--no-email", action="store_true", help="Print weather & guidance without sending email")
    parser.add_argument("--city", type=str, default=None, help="City name to check instead of Coimbatore")
    return parser.parse_args()


def main():
    """Validate configuration, run once immediately, and optionally run daily scheduler."""
    args = parse_args()

    lat, lon, city_label = LATITUDE, LONGITUDE, DEFAULT_CITY
    if args.city:
        geo = geocode_city(args.city)
        if not geo:
            print(f"ERROR: Could not find city '{args.city}'.")
            return
        lat, lon, city_label = geo

    print("================================")
    print(" WEATHER & TRAVEL AI AGENT")
    print("================================")

    if not args.no_email and not all([SENDER_EMAIL, SENDER_PASSWORD, RECEIVER_EMAIL]):
        print("ERROR: Missing email credentials in .env file")
        return

    print("Location      :", city_label)
    print("Sender        :", SENDER_EMAIL or "(not set)")
    print("Receiver      :", RECEIVER_EMAIL or "(not set)")
    print("Scheduled Time:", SCHEDULED_TIME)

    job(lat=lat, lon=lon, city_label=city_label, send_mail=not args.no_email)

    if args.once:
        return

    schedule.every().day.at(SCHEDULED_TIME).do(
        job, lat=lat, lon=lon, city_label=city_label, send_mail=not args.no_email
    )

    print("Scheduler is running...")
    while True:
        schedule.run_pending()
        time.sleep(10)


if __name__ == "__main__":
    main()
