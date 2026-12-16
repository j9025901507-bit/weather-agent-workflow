import argparse
import json
import os
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import weather_agent as wa

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_HTML = BASE_DIR / "dashboard.html"


def _resolve_weather_payload(city_name=""):
    """Resolve city coordinates, fetch weather, and build dashboard payload."""
    lat, lon, city_label = wa.LATITUDE, wa.LONGITUDE, wa.DEFAULT_CITY
    if city_name:
        geo = wa.geocode_city(city_name)
        if not geo:
            return None, f"Could not find city '{city_name}'."
        lat, lon, city_label = geo

    raw = wa.fetch_weather_data(lat, lon)
    if not raw:
        return None, "Failed to fetch weather data from Open-Meteo."

    guidance = wa.get_llm_guidance(raw, city_label)
    current = raw["current"]
    daily = raw["daily"]
    condition, emoji = wa.describe_weather(current.get("weather_code"))

    forecast = []
    for idx, day_str in enumerate(daily["time"]):
        d_cond, d_emoji = wa.describe_weather(daily["weather_code"][idx])
        forecast.append(
            {
                "day": datetime.strptime(day_str, "%Y-%m-%d").strftime("%a %d"),
                "condition": d_cond,
                "emoji": d_emoji,
                "min": daily["temperature_2m_min"][idx],
                "max": daily["temperature_2m_max"][idx],
                "rain": daily["precipitation_probability_max"][idx],
            }
        )

    payload = {
        "city": city_label,
        "updated_at": datetime.now().strftime("%A, %d %b %Y • %I:%M %p"),
        "temperature": current["temperature_2m"],
        "feels_like": current["apparent_temperature"],
        "humidity": current["relative_humidity_2m"],
        "wind_speed": current["wind_speed_10m"],
        "condition": condition,
        "emoji": emoji,
        "temp_min": daily["temperature_2m_min"][0],
        "temp_max": daily["temperature_2m_max"][0],
        "rain_prob": daily["precipitation_probability_max"][0],
        "uv_max": daily.get("uv_index_max", ["-"])[0],
        "sunrise": daily["sunrise"][0].split("T")[1][:5],
        "sunset": daily["sunset"][0].split("T")[1][:5],
        "alerts": wa.get_weather_alerts(raw),
        "guidance": guidance,
        "guidance_html": wa.markdown_to_html(guidance),
        "receiver_email": wa.RECEIVER_EMAIL,
        "forecast": forecast,
        "_raw": raw,
    }
    return payload, None


class DashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler serving the dashboard UI and weather/email JSON APIs."""

    def _send_json(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            content = DASHBOARD_HTML.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return

        if parsed.path == "/api/weather":
            params = parse_qs(parsed.query)
            city = (params.get("city") or [""])[0].strip()
            payload, err = _resolve_weather_payload(city)
            if err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                return
            payload.pop("_raw", None)
            self._send_json(HTTPStatus.OK, payload)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/send-email":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            req = json.loads(raw_body.decode("utf-8"))
        except Exception:
            req = {}

        city = (req.get("city") or "").strip()
        payload, err = _resolve_weather_payload(city)
        if err:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": err})
            return

        sent = wa.send_email(payload["_raw"], payload["guidance"], payload["city"])
        if sent:
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "message": f"Email sent to {wa.RECEIVER_EMAIL} for {payload['city']}!"},
            )
        else:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "message": "Failed to send email. Check .env credentials."},
            )

    def log_message(self, format, *args):
        """Suppress noisy default HTTP access logs."""
        return


def main():
    """Start the local Weather & Travel AI web dashboard server."""
    parser = argparse.ArgumentParser(description="Weather & Travel AI Web Dashboard")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), DashboardHandler)
    print(f"Weather Dashboard running at http://127.0.0.1:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
