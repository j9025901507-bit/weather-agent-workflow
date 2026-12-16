# Weather & Travel AI Agent

Daily weather and AI travel guidance agent powered by Open-Meteo, Groq, Gmail SMTP, and a built-in web dashboard.

## Features
- Live weather conditions, Feels Like, Humidity, Wind Speed, UV Index, Sunrise/Sunset, and 7-day forecast via Open-Meteo
- Weather alerts for high rain probability, heat, UV, and strong wind
- AI travel guidance via Groq (`openai/gpt-oss-20b`) with local fallback
- Responsive HTML email reports via Gmail SMTP
- Interactive local web dashboard (`dashboard.py`) with city search and one-click email sending

## Setup
1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your credentials (using a 16-letter Google App Password for `SENDER_PASSWORD`):
   ```bash
   cp .env.example .env
   ```

## Usage
- Run once and send email:
  ```bash
  python weather_agent.py --once
  ```
- Preview in terminal without sending email:
  ```bash
  python weather_agent.py --once --no-email --city "Chennai"
  ```
- Run daily scheduler (`07:30`):
  ```bash
  python weather_agent.py
  ```
- Launch web dashboard (`http://127.0.0.1:8000`):
  ```bash
  python dashboard.py
  ```
