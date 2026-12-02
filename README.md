<div align="center">

# RetailIQ — AI Sales & Stock Assistant

**Ask your shop's data a question in English, Hindi, Kannada or Telugu and get a verified answer, on a web dashboard or on Telegram.**

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram_Bot-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)
![Groq](https://img.shields.io/badge/Groq_LLM-F55036?style=for-the-badge)

</div>

---

## Overview

RetailIQ is an AI assistant for small retail shops. The owner asks about **sales, profit and stock** in plain language and gets answers on a web dashboard or through a private Telegram bot. The system also runs routine work automatically, such as scheduled reports and supplier-wise reordering.

It is built around problems seen in day-to-day retail ERP/POS support: stock-outs, manual purchase orders and unexplained sales changes.

## Features

| Feature | What it does |
|---|---|
| **Dashboard** | Business health score, revenue and profit trends, top sellers, low-stock bars and a daily action plan |
| **AI chat in 4 languages** | Answers in English, Hindi, Kannada and Telugu, using database tools only, so there are no invented numbers |
| **"Why?" engine** | Explains sales changes using only facts found in the data |
| **Owner-only Telegram bot** | Questions, reports, and automatic reports at 9 AM and 9 PM |
| **Autopilot reorder** | Groups low-stock items by supplier, asks for approval, then creates a purchase order PDF and a ready WhatsApp message |
| **Bill photo to entry** | A vision model reads a bill photo and the owner confirms before anything is saved |
| **Manage page (PIN protected)** | Products, restock, sales entry and stock ledger |

## Architecture

```
Browser / Telegram ──► FastAPI ──► AI agent (Groq, tool calling) ──► MCP server tools ──► SQLite (read-only for the AI)
```

Writes happen only through the PIN-protected Manage API or confirmed Telegram actions, so the AI can read data but can never change it.

## Tech Stack

Python · FastAPI · MCP (FastMCP) · SQLite · Groq API · python-telegram-bot · Chart.js · reportlab

## Project Structure

| File | Purpose |
|---|---|
| `groq_agent.py` | AI agent with tool calling |
| `mcp_server.py` | MCP tools that give the AI read-only data access |
| `web_chat.py` | Web chat API |
| `telegram_bot.py` | Owner-only Telegram bot |
| `autopilot.py` | Low-stock detection, supplier grouping, purchase order PDFs |
| `reports.py` | Scheduled reports |
| `bill_photo.py` | Bill photo to entry |
| `manage.py` / `manage.html` | PIN-protected management API and page |
| `dashboard.html` | Owner dashboard |
| `import_data.py` | Data import |
| `tools/` | Helper scripts, including sample data generator |

## Getting Started

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   pip install reportlab
   ```
2. Create a `.env` file with these settings:
   ```
   GROQ_API_KEY=
   TELEGRAM_BOT_TOKEN=
   TELEGRAM_OWNER_ID=
   APP_PIN=
   ```
3. Create sample data:
   ```bash
   python tools/make_sales.py
   ```
4. Run `start.bat` and open [http://localhost:8000](http://localhost:8000)

## Screenshots

<!-- Add 2-3 screenshots here, for example:
![Dashboard](docs/dashboard.png)
![Telegram bot](docs/telegram.png)
-->

## Notes

Sample data is for demos only. Use real shop data only with the owner's written permission.

## Roadmap

Login and roles · always-on hosting · expenses and net profit · GST summary · POS/ERP import

## Author

**Dhanush M** — IT Support Executive | ERP & Application Support
[LinkedIn](https://www.linkedin.com/in/dhanush-thetechie/) · [GitHub](https://github.com/dhanushmaranii2604) · dhanushmaranii@gmail.com
