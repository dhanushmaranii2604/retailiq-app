# RetailIQ: AI Sales and Stock Assistant

An AI assistant and dashboard for small retail shops. The owner asks questions in English, Hindi, Kannada or Telugu, on the web or on Telegram, and gets answers from live sales and stock data.

**Live demo:** open the app and press **Try demo mode** (safe sample data).

## Features
- **Dashboard (10 pages):** health score, KPIs with trends, 7-day forecast, smart insights, monthly goal, alerts.
- **AI assistant (MCP + LLM):** sales, profit, low stock, stock-out prediction, dead stock, udhaar, "why did sales change".
- **Telegram bot (owner only):** 9 AM and 9 PM reports, `/expense`, `/offers`, `/feedback`, `/mood`, bill photo to stock.
- **Inventory:** status, days left, reorder quantity, dead-stock value.
- **Billing, products, credit (udhaar) with WhatsApp reminders, expenses and net profit.**
- **Offers:** discounts for dead stock, bundles, festival ideas, price what-if simulator.
- **Sentiment analysis:** customer feedback and owner tone.
- **Anomaly alerts** and a "Why?" explanation for any day.
- **CSV import** (Ginesys or Excel exports), **backup download**, **activity log**, **system health page**.
- **Demo mode:** separate sample database, nothing touches real data.

## Architecture
```mermaid
flowchart LR
  U[Owner: browser or Telegram] --> W[FastAPI app]
  W -->|REST /api/*| DB[(SQLite)]
  W -->|chat| A[Groq LLM agent]
  A -->|tool calls| M[MCP server, read-only DB]
  M --> DB
  T[Telegram bot] --> A
  T --> DB
  DB -->|sync every 20s| S[(Supabase Storage)]
  W --> D[Dashboard: HTML, JS, Chart.js]
```

## Design decisions
- **MCP tools, read-only database for the AI:** the model can query but cannot corrupt shop data. Writes go through PIN-protected APIs.
- **Security:** PIN with lockout (5 wrong tries, 5 minutes), owner-only bot, stock ledger and activity log for audit.
- **Free-tier hosting:** Render free plan sleeps and has an ephemeral disk, so `persist.py` syncs the SQLite file to Supabase Storage and restores it on start. A keep-awake ping covers the sleep.
- **Rule-based analytics** (insights, anomalies, forecast, offers) run without LLM calls, so they are fast, free and explainable.

## Run locally
```bash
pip install -r requirements.txt
cp .env.example .env     # GROQ_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_ID, APP_PIN
uvicorn web_chat:app --port 8000
```

## Environment variables
`GROQ_API_KEY`, `APP_PIN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID`, optional `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`.

## Limits and next steps
Single SQLite file (next: PostgreSQL), single shop, PIN-only login (next: user accounts and roles), automated tests to add.

Built by Dhanush M.
