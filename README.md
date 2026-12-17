# Automated Weather & News Email System

Sends a single combined daily HTML email containing **Coimbatore current weather**, the **top 2 international news headlines**, and the **top 2 Indian news headlines** via Gmail SMTP and GitHub Actions.

## Features
- **Current Weather (Open-Meteo API):** Location (`Coimbatore, Tamil Nadu, India`), IST date/time, temperature (°C), weather condition, humidity (%), and wind speed (km/h) — no API key required.
- **Top 2 International News:** Headline, short description, source, and clickable article URL from reliable international RSS feeds (`BBC World News` with `NPR World` and `Al Jazeera` fallbacks).
- **Top 2 Indian News:** Headline, short description, source, and clickable article URL from reliable Indian RSS feeds (`The Hindu` with `NDTV India` and `Times of India` fallbacks).
- **Combined Responsive HTML Email:** Three clean sections (**Current Weather**, **International News**, **Indian News**) sent through Gmail SMTP (`smtp.gmail.com:587` STARTTLS with port `465` SSL fallback).
- **GitHub Actions Automation:** Runs automatically at **07:30 AM IST** (`02:00 UTC` cron) and supports manual runs via `workflow_dispatch`.

## Project Structure
- `main.py` — Main entry point (weather, international & Indian news, HTML email builder, Gmail SMTP sender, local interactive menu)
- `dashboard.py` & `dashboard.html` — Local glassmorphic web UI (`http://127.0.0.1:8000`) with city search, HTML email preview modal, and one-click email sending
- `.github/workflows/weather_news.yml` — Scheduled (`0 2 * * *` UTC) and manual GitHub Actions workflow
- `requirements.txt` — Python dependencies (`requests`, `python-dotenv`)
- `.env.example` — Environment variable template for local runs
- `README.md` — Setup and deployment instructions

## Local Setup & Safe Testing
1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your Gmail address and 16-letter Google App Password:
   ```bash
   cp .env.example .env
   ```
3. Run a safe dry-run test (fetches live weather + news and writes an HTML preview without sending email):
   ```bash
   python main.py --dry-run --save-html preview.html
   ```
4. Open the interactive terminal menu (or run `--once` headlessly):
   ```bash
   python main.py
   ```
5. Launch the local Web UI dashboard (`http://127.0.0.1:8000`):
   ```bash
   python dashboard.py
   ```

## GitHub Actions Setup
1. In your GitHub repository, open **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `SENDER_EMAIL` — your Gmail address
   - `SENDER_PASSWORD` — your 16-letter Google App Password (without spaces)
   - `RECEIVER_EMAIL` — receiver Gmail address
2. Push your code to the `main` branch.
3. Open the **Actions** tab, enable workflows if prompted, select **Daily Weather and News Email**, and click **Run workflow** to test immediately.
