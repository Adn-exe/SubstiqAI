<div align="center">

# SubstiqAI

**Agentic Period-Reminder & Substitute-Teacher Coordination System**

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-009688.svg)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2+-1C3C3C.svg)](https://langchain-ai.github.io/langgraph/)
[![Telegram Bot](https://img.shields.io/badge/Telegram-Bot%20API-26A5E4.svg)](https://core.telegram.org/bots)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

*Automated class reminders and human-in-the-loop substitute teacher coordination over Telegram, powered by FastAPI, LangGraph, and Google Gemini.*

</div>

---

## Overview

Academic institutions typically manage timetables in static spreadsheets, leaving faculty to track classes manually and coordinators to arrange substitutes through ad-hoc phone calls. **SubstiqAI** turns a static Excel timetable into an active coordination workflow:

1. **Automated Period Reminders**: Every teacher receives a Telegram notification 5 minutes before each scheduled period, automatically routing to the covering substitute when a substitution is active.
2. **Agentic Substitute Coordination**: Teachers request coverage in plain English on Telegram (e.g., *"I'm unwell tomorrow, can someone cover my period 2 class?"*). A **LangGraph** workflow parses the request, checks real-time schedule availability, ranks eligible faculty by fairness, drafts a request message, and **pauses for explicit human approval** before contacting any candidate.

### Core Design Principle
> **Minimal, Isolated AI with Deterministic Safety**: The LLM is used strictly for natural language intent extraction (`parse_intent`) and message drafting (`draft_message`). All schedule conflict checks, fairness scoring, and database writes are 100% deterministic Python/SQLite code.

---

## Key Features

- **Excel Timetable Importer**: Validates `Teachers` and `Timetable` sheets with row-level error reporting and atomic all-or-nothing rollback. Re-uploading updates the master schedule while preserving Telegram registrations and substitution history.
- **Deep-Link Teacher Registration**: Generates unique `https://t.me/<bot>?start=<code>` onboarding links for each faculty member.
- **Idempotent Period Reminders**: APScheduler runs every 60 seconds in the configured timezone (`Asia/Kolkata`), guaranteeing exactly-once delivery via `reminder_log` and supporting `FAKE_NOW` clock simulation for testing and demos.
- **Human-in-the-Loop (HITL) LangGraph Workflow**: Uses `AsyncSqliteSaver` checkpointing (`checkpoints.db`) and dual `interrupt()` gates (requester approval + candidate accept/decline) that survive process restarts.
- **Fairness-Aware Ranking**: Deterministic scoring rewards subject/department match while penalizing recent 30-day and same-day substitution load:
  $$\text{Score} = +3\,(\text{Subject Match}) + 1\,(\text{Same Dept}) - 1\,(\text{30-Day Substitutions}) - 2\,(\text{Covering Today})$$
- **Resilient Offline Fallback**: Automatically falls back to a deterministic rule-based parser on Gemini API rate limits or missing API keys (`100%` date/period accuracy, `93.8%` exact match on 32 benchmark cases).
- **Admin Dashboard**: Server-rendered FastAPI + Jinja2 + HTMX interface (`/upload`, `/teachers`, `/today`, `/substitutions`, `/fairness`) with zero frontend build step.

---

## Architecture

```mermaid
flowchart TD
    subgraph Admin ["Admin Web UI (FastAPI + Jinja2 + HTMX)"]
        UI["/upload · /teachers · /today · /substitutions · /fairness"]
        Excel["Excel Validator (pandas + openpyxl)"]
    end

    subgraph Runtime ["Single-Process Async Core"]
        DB[(SQLite + WAL Mode)]
        Sched["APScheduler (60s tick)"]
        Services["Schedule · Availability · Ranking · Reminders"]
    end

    subgraph Agent ["LangGraph Agent + Gemini"]
        CP[(AsyncSqliteSaver Checkpointer)]
        LG["parse_intent → resolve → find → rank → draft → interrupt"]
    end

    subgraph Bot ["Telegram Bot (Long Polling)"]
        TG["python-telegram-bot v22+"]
    end

    Excel -->|Atomic Import| DB
    Sched -->|Check Upcoming Slots| Services
    Services -->|Effective Teacher Rule| DB
    Services -->|Send Reminders| TG
    TG -->|Plain-Text Request & Callbacks| LG
    LG <-->|Pause / Resume State| CP
    LG -->|Query / Override Schedule| Services
```

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Language** | Python 3.11+ |
| **Web & API** | FastAPI, Uvicorn, Jinja2, HTMX, Tailwind CSS (CDN) |
| **Database** | SQLite with SQLAlchemy 2.x (`aiosqlite`, WAL mode) |
| **Agent Orchestration** | LangGraph (`StateGraph`, `AsyncSqliteSaver`, `interrupt` / `Command`) |
| **LLM** | Google Gemini (`langchain-google-genai`) with deterministic fallback |
| **Messaging** | `python-telegram-bot` v22+ (long polling, no public webhook required) |
| **Scheduler** | APScheduler 3.x (`AsyncIOScheduler`) |
| **Excel Processing** | `pandas` + `openpyxl` |
| **Testing** | `pytest`, `pytest-asyncio`, `httpx` |

---

## Quick Start

### 1. Prerequisites
- Python **3.11+**
- A Telegram Bot Token from [@BotFather](https://t.me/BotFather)
- *(Optional)* A Google Gemini API Key from [Google AI Studio](https://aistudio.google.com/)

### 2. Installation

```bash
git clone https://github.com/Adn-exe/SubstiqAI.git
cd SubstiqAI

python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

### 3. Configuration

```bash
cp .env.example .env
```

Configure the variables in `.env`:

| Variable | Description | Default |
| :--- | :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Bot token from `@BotFather` | `""` |
| `TELEGRAM_BOT_USERNAME` | Bot handle without `@` | `SubstiqBot` |
| `GEMINI_API_KEY` | Google Gemini API key (uses fallback if blank) | `""` |
| `GEMINI_MODEL` | Gemini model identifier | `gemini-2.5-flash` |
| `ADMIN_PASSWORD` | Password for the admin web dashboard | `admin123` |
| `DATABASE_URL` | SQLAlchemy async database URL | `sqlite+aiosqlite:///app.db` |
| `TZ` | IANA timezone for schedules and reminders | `Asia/Kolkata` |
| `REMINDER_LEAD_MINUTES` | Minutes before period start to send reminder | `5` |
| `CANDIDATE_TIMEOUT_MINUTES` | Minutes before unanswered request reroutes | `30` |
| `FAKE_NOW` | Optional ISO timestamp to fast-forward clock for demos | `""` |

### 4. Seed Sample Data

```bash
python seed/make_seed.py
```

Generates `seed/sample_timetable.xlsx` (8 teachers across CSE & ECE, Mon–Fri, 6 periods/day) and prints each teacher's Telegram deep-link.

### 5. Run the Application

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser and sign in with your `ADMIN_PASSWORD`.

---

## Timetable Excel Format

The importer expects an `.xlsx` workbook with two sheets (a downloadable template is available at `/sample-template`):

- **`Teachers`**: `teacher_id`, `name`, `department`, `subjects` (semicolon-separated, e.g., `Maths;DSA;Python`)
- **`Timetable`**: `teacher_id`, `day` (`Mon`–`Sat`), `period` (positive integer), `start_time` (`HH:MM`), `end_time` (`HH:MM`), `class_name`, `subject`

---

## Testing & Evaluation

### Run Automated Tests
Tests run against an isolated `test_app.db` database (`tests/conftest.py`):

```bash
pytest tests/ -v
```

Covers Excel validation, effective-teacher substitution overrides, reminder idempotency, candidate ranking, LangGraph interrupt/resume persistence, and web admin routes (`21` tests).

### Run Intent Parser Benchmark
Evaluate intent extraction accuracy against 32 labeled conversational test cases (`eval/parser_cases.jsonl`):

```bash
python -m eval.run_parser_eval
```

---

## Project Structure

```text
SubstiqAi/
├── app/
│   ├── main.py              # FastAPI app & unified async lifespan (bot + scheduler)
│   ├── config.py            # Environment settings via pydantic-settings
│   ├── db/                  # SQLAlchemy 2.x async models & SQLite WAL session
│   ├── services/            # Timetable import, schedule, availability, ranking, reminders
│   ├── agent/               # LangGraph state, nodes, prompts, LLM client, checkpointer
│   ├── bot/                 # Telegram command handlers, inline callbacks, polling engine
│   └── web/                 # FastAPI routes & Jinja2 + HTMX templates
├── eval/                    # Parser benchmark dataset (JSONL) & evaluation script
├── seed/                    # Sample timetable generator & DB seeder
├── tests/                   # Pytest unit & integration test suite
├── docs/DECISIONS.md        # Architectural decision records
├── requirements.txt
└── .env.example
```

---

## Contributing

Contributions are welcome! Please open an issue to discuss major changes before submitting a pull request:

1. Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
2. Write tests alongside any new service or route changes.
3. Ensure `pytest tests/ -v` passes before opening a PR.

---

## License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.
