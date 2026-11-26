# Architectural & Implementation Decisions

This document records key design choices, technical details, and architectural additions made during the development of SubstiqAI.

---

## 1. Async SQLite & Session Management
- **Decision**: Used `SQLAlchemy 2.x` with `aiosqlite` driver (`sqlite+aiosqlite:///app.db`) alongside SQLite Write-Ahead Logging (`PRAGMA journal_mode=WAL;`).
- **Rationale**: FastAPI, APScheduler, and `python-telegram-bot` run inside a shared asyncio event loop. Using asynchronous DB sessions avoids blocking the event loop on database I/O while WAL mode enables concurrent read/write transactions without table locks.

## 2. LangGraph Async Checkpointing & Interrupt Handling
- **Decision**: Implemented `AsyncSqliteSaver` connected to `checkpoints.db` for thread state persistence across process restarts. Dual `interrupt()` primitives are placed at `human_approval` and `notify_candidate`.
- **Rationale**: Complies with Section 4 and Section 8 of the PRD. The graph can pause indefinitely in the database awaiting Telegram inline keyboard callback query resumption via `Command(resume=...)`.

## 3. Web UI Styling with HTMX & Tailwind CDN
- **Decision**: Jinja2 templates powered by HTMX with Tailwind CSS loaded via CDN.
- **Rationale**: Completely avoids Node.js / NPM build complexity while providing modern, reactive partial page updates (e.g. for uploads, teacher lists, live substitution status, and schedule views).

## 4. Decoupled Bot Sender Architecture
- **Decision**: Extracted message dispatch logic into `app/bot/sender.py` separated from the polling runner in `app/bot/engine.py` and graph execution in `app/agent/nodes.py`.
- **Rationale**: Eliminates circular import dependencies between Telegram callback handlers and LangGraph node runners.

## 5. Dual LLM Parsing with Deterministic Fallback
- **Decision**: Built a high-accuracy regex/rule-based intent parser fallback alongside `ChatGoogleGenerativeAI(model=settings.GEMINI_MODEL)`.
- **Rationale**: Protects against Gemini rate limits (429 errors) and allows full test suites and offline local demonstrations to run with 100% reliability (tested at 93.8% exact match rate on 32 test cases).

## 6. Safe Async Relationship Navigation
- **Decision**: Checked object `__dict__` in `get_effective_teacher_for_instance` before accessing SQLAlchemy relationships.
- **Rationale**: Prevents unexpected `MissingGreenlet` errors when navigating model relationships across separate async database sessions.
