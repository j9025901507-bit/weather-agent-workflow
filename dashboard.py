import argparse
import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import main as app

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_HTML = BASE_DIR / "dashboard.html"


def _collect_briefing(city_name=""):
    """Fetch current weather plus top 2 international and Indian news stories."""
    lat, lon, location_label = app.LATITUDE, app.LONGITUDE, app.LOCATION_NAME
    if city_name:
        geo = app.geocode_city(city_name)
        if not geo:
            return None, f"Could not find city '{city_name}'."
        lat, lon, location_label = geo

    weather = app.fetch_current_weather(lat=lat, lon=lon, location_label=location_label)
    international_news = app.fetch_top_news(app.INTERNATIONAL_FEEDS, count=2, category_label="International news")
    indian_news = app.fetch_top_news(app.INDIAN_FEEDS, count=2, category_label="Indian news")

    return {
        "weather": weather,
        "international_news": international_news,
        "indian_news": indian_news,
        "receiver_email": app.RECEIVER_EMAIL,
    }, None


class BriefingHandler(BaseHTTPRequestHandler):
    """HTTP request handler for the Weather & News Briefing web UI."""

    def _send_bytes(self, status, content_type, data):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status, payload):
        self._send_bytes(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path == "/":
            self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", DASHBOARD_HTML.read_bytes())
            return

        if parsed.path in ("/api/briefing", "/api/email-preview"):
            params = parse_qs(parsed.query)
            city = (params.get("city") or [""])[0].strip()
            data, err = _collect_briefing(city)
            if err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                return

            if parsed.path == "/api/email-preview":
                html_body = app.build_email_html(
                    data["weather"], data["international_news"], data["indian_news"]
                )
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html_body.encode("utf-8"))
                return

            self._send_json(HTTPStatus.OK, data)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/send-email":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}

        city = (body.get("city") or "").strip()
        data, err = _collect_briefing(city)
        if err:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": err})
            return

        html_body = app.build_email_html(
            data["weather"], data["international_news"], data["indian_news"]
        )
        sent = app.send_email(html_body, location_label=data["weather"]["location"])
        if sent:
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "message": f"Email sent to {app.RECEIVER_EMAIL}!"},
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
    """Start the Weather & News Briefing web dashboard."""
    parser = argparse.ArgumentParser(description="Weather & News Briefing Web UI")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), BriefingHandler)
    print(f"Weather & News UI running at http://127.0.0.1:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
