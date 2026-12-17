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

Academic institutions typically manage timetables in static spreadsheets, leaving faculty to track classes manually and coordinators to arrange substitutes through ad-hoc phone calls. **SubstiqAI** turns a multi-semester department Excel timetable into a live coordination workflow:

1. **Automated Period Reminders & Snooze**: Teachers receive a Telegram reminder 5 minutes before each scheduled period (automatically routed to the covering substitute when a substitution is active) with a **Yes, I'm on it** confirmation button and a 10-minute snooze follow-up if unacknowledged.
2. **Agentic Substitute Coordination**: Teachers request coverage in plain English on Telegram (e.g., *"I have fever today third period"* or *"I'm on leave tomorrow"*). A **LangGraph** workflow parses the request, checks cross-semester availability, ranks eligible faculty by fairness, drafts a request message, lets the requester **Approve**, **Edit Message**, **Pick Another**, or **Cancel**, and waits for the candidate to **Accept** or **Decline**.

### Core Design Principle
> **Minimal, Isolated AI with Deterministic Safety**: The LLM is used strictly for natural-language intent extraction (`parse_intent`) and message drafting (`draft_message`) with untrusted fields isolated in `<request_data>` tags. All schedule conflict checks, fairness scoring, authorization checks, and database writes are 100% deterministic Python/SQLite code.

---

## Key Features

### Website & Admin Dashboard (`/`)
- **Today's Schedule (`/today`)**: Live view of all scheduled classes for the current day with class/semester filter pills (`All`, `AIML-III`, `AIML-V`, `AIML-VII`), showing assigned vs. effective covering teacher and `Substituted` / `Locked` status.
- **Faculty Directory & Onboarding (`/teachers`)**: Lists all faculty, department/subjects, Telegram connection status (`Connected` / `Pending`), one-click copyable registration links (`https://t.me/<bot>?start=<code>`), and a coordinator **Reset** action to disconnect an old Telegram account and rotate the registration code.
- **Timetable & Faculty Manager (`/manage`)**: Filterable by class and day (`Mon`–`Sat`) with modals to **Add Faculty**, **Add Slot**, **Edit Slot**, or **Delete Slot**, plus **Export Excel** (`/export-excel`). Every edit updates `app.db` and syncs directly back to the styled `seed/official_timetable.xlsx` workbook.
- **Substitutions Log (`/substitutions`)**: Real-time audit table of all substitution requests (`Accepted`, `Awaiting Candidate`, `Declined`, `Cancelled`).
- **Fairness & Metrics (`/fairness`)**: Displays total substitutions filled, average turnaround time, approval rate, and 30-day load distribution per faculty member.
- **Excel Timetable Uploader (`/upload`)**: Validates uploaded `.xlsx` workbooks (`Teachers` and `Timetable` sheets) with 5 MB size cap, `PK\x03\x04` signature check, formula-injection protection, atomic rollback, and history-preserving slot upserts. Downloadable template at `/sample-template`.
- **Self-Service Telegram Recovery (`/telegram-recovery`)**: Allows a teacher to disconnect an old Telegram account and generate a fresh registration link using their faculty code and `/recovery` password.
- **Gated Prototype Demo Console (`/demo`)**: Enabled only when `DEMO_MODE=true` (returns `404` otherwise). Allows one-click demo faculty connection, simulated teacher requests with a live **Agent Workflow Inspector**, inline draft editing, simulated approvals/accepts/declines, and manual reminder ticks.

### Telegram Bot Features & Commands
- **Slash Commands** (also registered in Telegram's `/` menu):
  - `/start` or `/start <CODE>` — Link Telegram account (also supports pasting the full `t.me/...?start=CODE` link or 8-char code directly in chat)
  - `/nextclass` — Current class in progress + next upcoming class with live countdown (or next working day)
  - `/today` & `/tomorrow` — Formatted daily schedule with room numbers, subject codes, and coverage badges
  - `/free` — Free periods for today
  - `/mycovers` — Upcoming confirmed substitutions (covering for others / covered for you)
  - `/mystatus` — Deduplicated status of recent substitution requests
  - `/cancel` — Cancel active/pending substitution requests
  - `/recovery` — Generate a one-time recovery password for `/telegram-recovery`
  - `/help` — Show all commands and natural-language examples
- **Context-Aware Intelligence**:
  - Instant local fast path for greetings (`"hi"`, `"hello"`), help, status, and schedule queries.
  - Supports word/spaced ordinals (`"third period"`, `"3 rd period"`), clock-time hints (`"1:50pm"`), and auto-resolves single-class days without unnecessary clarification.
  - **Full-Day / Multi-Period Leave**: Phrases like `"I'm on leave tomorrow"` dispatch independent proposal cards (`Class 1 of N`, `Class 2 of N`, ...) so each period can be approved and answered concurrently.
  - **In-Chat Proposal Editing**: Tap **✏️ Edit Message** on any proposal card to rewrite the outreach message before sending.
  - **Non-Substitutable Guardrail**: Fixed/external sessions (`Placement Training`, `Library`, `is_substitutable=false`) are locked and cannot be reassigned.

### Security & Guardrails
- **Web Auth & CSRF**: HMAC-SHA256 signed session cookies (12h TTL), `secrets.compare_digest` password verification, per-IP login rate limiting (5 attempts/min → `429`), and signed double-submit CSRF tokens on all POST forms.
- **Input & AI Safety**: Prompt-injection isolation (`<request_data>`), `sanitize_parsed_intent` date/period/confidence bounds, Telegram Markdown escaping with plain-text fallback, strict `chat_id` authorization on all inline callbacks (`appr:*`, `cand:*`, `rem:*`), and timeout-resilient bot startup.

---

## Architecture

```mermaid
flowchart TD
    subgraph Admin ["Admin Web UI (FastAPI + Jinja2 + Tailwind + Lucide)"]
        UI["/today · /teachers · /manage · /substitutions · /fairness · /upload · /demo"]
        Sync["Excel Validator & Styled Sync (pandas + openpyxl)"]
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

    Sync <-->|Import / Live Sync| DB
    Sched -->|Check Upcoming Slots & Snooze| Services
    Services -->|Effective Teacher Rule| DB
    Services -->|Send Reminders + Ack Button| TG
    TG -->|Requests, Edits & Callbacks| LG
    LG <-->|Pause / Resume State| CP
    LG -->|Query / Update Schedule| Services
```

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Language** | Python 3.11+ |
| **Web & API** | FastAPI, Uvicorn, Jinja2, Tailwind CSS (CDN), Lucide Icons |
| **Database** | SQLite with SQLAlchemy 2.x (`aiosqlite`, WAL mode) |
| **Agent Orchestration** | LangGraph (`StateGraph`, `AsyncSqliteSaver`, `interrupt` / `Command`) |
| **LLM** | Google Gemini (`langchain-google-genai`) with deterministic fallback |
| **Messaging** | `python-telegram-bot` v22+ (long polling, no webhook required) |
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
| `SESSION_SECRET` | Secret key for HMAC session/CSRF signing | *(random per boot)* |
| `DATABASE_URL` | SQLAlchemy async database URL | `sqlite+aiosqlite:///app.db` |
| `TZ` | IANA timezone for schedules and reminders | `Asia/Kolkata` |
| `REMINDER_LEAD_MINUTES` | Minutes before period start to send reminder | `5` |
| `REMINDER_SNOOZE_MINUTES` | Minutes before unacknowledged reminder follow-up | `10` |
| `CANDIDATE_TIMEOUT_MINUTES` | Minutes before unanswered request reroutes | `30` |
| `MAX_UPLOAD_BYTES` | Max Excel upload size in bytes | `5242880` (5 MB) |
| `DEMO_MODE` | Enables `/demo` console (defaults clock to Fri `08:50` if `FAKE_NOW` unset) | `false` |
| `FAKE_NOW` | Optional ISO timestamp to override clock for testing/demos | `""` |

### 4. Seed Official Timetable Data

```bash
python seed/make_seed.py
```

Generates the styled 5-sheet `seed/official_timetable.xlsx` (16 faculty/coordinator entries, 126 slots across `AIML-III`, `AIML-V`, and `AIML-VII`, Mon–Sat, 7 periods/day) and prints each teacher's Telegram deep-link.

### 5. Run the Application

```bash
./run
```
*(Or `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload`.)*

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser and sign in with your `ADMIN_PASSWORD`.

---

## Timetable Excel Format (`seed/official_timetable.xlsx`)

The official workbook uses 5 color-styled sheets (auto-filters, frozen headers, class & lock badges):

- **`Teachers`** *(required)*: `teacher_id`, `name`, `department`, `subjects` (semicolon-separated), plus optional `role`, `max_subs_per_week`, `is_active`.
- **`Timetable`** *(required)*: `teacher_id`, `day` (`Mon`–`Sat`), `period` (`1`–`8`), `start_time` (`HH:MM`), `end_time` (`HH:MM`), `class_name`, `subject`, plus optional `subject_code`, `room`, `slot_type`, `is_substitutable` (`true`/`false`).
- **`Metadata`**, **`Subjects`**, **`Breaks_And_Holidays`** *(optional)*: Institutional metadata, subject catalog, and break/holiday records.

---

## Testing & Evaluation

### Run Automated Tests
Tests run against an isolated `test_app.db` database (`tests/conftest.py`):

```bash
.venv/bin/pytest -v
```

Covers Excel validation, history-preserving re-imports, cross-semester availability, reminder lead-time/snooze/idempotency, LangGraph multi-period & edit workflows, auth/CSRF/rate-limiting, and Telegram callback authorization (**40 tests**).

### Run Intent Parser Benchmark
Evaluate intent extraction accuracy against 32 labeled conversational test cases (`eval/parser_cases.jsonl`):

```bash
.venv/bin/python eval/run_parser_eval.py
```

---

## Project Structure

```text
SubstiqAi/
├── run                      # One-command dev server launcher (./run)
├── app/
│   ├── main.py              # FastAPI app & unified async lifespan (bot + scheduler)
│   ├── config.py            # Environment settings via pydantic-settings
│   ├── db/                  # SQLAlchemy 2.x async models & SQLite WAL session
│   ├── services/            # Importer, Excel sync, schedule, availability, ranking, reminders
│   ├── agent/               # LangGraph state, nodes, prompts, LLM client, checkpointer
│   ├── bot/                 # Telegram commands, callbacks, formatting, resilient polling
│   └── web/                 # FastAPI routes & Jinja2 + Tailwind + Lucide templates
├── eval/                    # Parser benchmark dataset (JSONL) & evaluation script
├── seed/                    # Official 3-semester workbook (official_timetable.xlsx) & seeder
├── tests/                   # Pytest unit, security & workflow test suite (40 tests)
├── docs/DECISIONS.md        # Architectural decision records
├── requirements.txt
└── .env.example
```

---

## Contributing

1. Fork or branch from `main` (`git checkout -b feat/your-feature`).
2. Write tests alongside any new service or route changes.
3. Ensure `.venv/bin/pytest -v` passes before opening a PR.

---

## License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.
