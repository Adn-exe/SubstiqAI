# PRD: Agentic Period-Reminder and Substitute-Teacher Coordination System

Prototype build spec for Antigravity. Target: a working prototype that is at least 50% complete, with the full end-to-end substitution flow demoable.

## 1. Overview

Colleges share timetables as static documents. Teachers track their own periods, and when a teacher is unavailable, a coordinator finds a substitute by phone or memory. This system does two things:

1. **Reminders:** an admin uploads a timetable and every teacher gets a Telegram message a few minutes before each of their periods.
2. **Substitute coordination:** a teacher messages the bot in plain English ("I'm sick tomorrow, can someone cover my 10am and 2pm?"). A LangGraph agent parses the request, finds free and subject-compatible teachers, ranks them fairly, drafts a request message, and pauses for **human approval** before anything is sent to a candidate.

Core principle: the agent assists and never acts unsupervised. Every outbound substitution request needs explicit approval.

## 2. Goals and non-goals

**Goals**

- Timetable upload from a fixed Excel template, parsed into a master schedule.
- Teacher registration on Telegram, linked to a teacher record.
- Automatic per-period reminders.
- Free-text substitution request, agent pipeline, human approval, candidate accept/decline, schedule override.
- Simple admin web page: upload, teacher status, today's schedule, substitution log.
- Fairness-aware ranking using substitution history.
- A small evaluation harness for the intent parser.

**Non-goals (prototype)**

- Authentication beyond a single admin password.
- Multi-college or multi-department tenancy.
- WhatsApp, SMS, or mobile app.
- Parsing arbitrary college timetable formats.
- Period swaps (two-way exchanges).
- Production deployment, HTTPS, or scaling.

## 3. Users

- **Admin / coordinator:** uploads timetable, monitors registrations and substitutions via the web page.
- **Teacher (requester):** receives reminders, reports unavailability, approves the agent's proposal.
- **Teacher (candidate):** receives a substitution request, accepts or declines with one tap.

## 4. Tech stack

| Layer | Choice |
| --- | --- |
| Language | Python 3.11+ |
| API and admin UI | FastAPI + Jinja2 templates + HTMX (no JS build step) |
| Database | SQLite via SQLAlchemy 2.x |
| Telegram | python-telegram-bot v21+ using **long polling** (no public URL needed) |
| Scheduler | APScheduler (AsyncIOScheduler), timezone `Asia/Kolkata` |
| Agent | LangGraph + `langchain-google-genai` |
| LLM | Gemini free tier, model name read from env `GEMINI_MODEL` (default a current Flash model; verify the current name and free-tier limits at build time) |
| Checkpointing | `langgraph-checkpoint-sqlite` (SqliteSaver), required for interrupt/resume |
| Excel parsing | pandas + openpyxl |
| Tests | pytest |

Run everything as one process: FastAPI app that starts the Telegram bot and scheduler in its lifespan handler.

## 5. Timetable template (fixed format)

An Excel workbook with two sheets. Provide a downloadable sample from the admin page.

**Sheet `Teachers`**

| teacher\_id | name | department | subjects |
| --- | --- | --- | --- |
| T01 | Anita Rao | CSE | Maths;DSA |

`subjects` is semicolon-separated.

**Sheet `Timetable`**

| teacher\_id | day | period | start\_time | end\_time | class\_name | subject |
| --- | --- | --- | --- | --- | --- | --- |
| T01 | Mon | 1 | 09:00 | 09:55 | CSE-3A | Maths |

Validation rules, with row-level error messages shown on the upload page:

- `day` in Mon..Sat; `period` positive integer; times in `HH:MM` 24h; `end_time` after `start_time`.
- Every `teacher_id` in Timetable exists in Teachers.
- No teacher has two overlapping slots on the same day.
- Reject the whole upload if any error exists; do not partially import.

Re-uploading replaces the master timetable (confirm dialog) but keeps the substitution history.

## 6. Data model

- `teachers(id, teacher_code, name, department, subjects_json, telegram_chat_id NULL, registration_code, registered_at NULL)`
- `master_slots(id, teacher_id, day_of_week, period, start_time, end_time, class_name, subject)` fixed weekly structure; never modified by substitutions.
- `schedule_instances(id, master_slot_id, date, status)` one row per slot per calendar date, created lazily when first needed (for reminders or a request). `status`: scheduled / substituted / cancelled.
- `substitutions(id, schedule_instance_id, original_teacher_id, substitute_teacher_id NULL, status, created_at, decided_at NULL)`; `status`: pending\_approval / awaiting\_candidate / accepted / declined / cancelled / completed / expired.
- `sub_requests(id, requester_teacher_id, raw_message, parsed_json, thread_id, state, created_at)` links a Telegram request to its LangGraph `thread_id`.
- `reminder_log(id, schedule_instance_id, teacher_id, sent_at)` ensures each reminder is sent once.

**Effective teacher for an instance** = the substitute from an `accepted` substitution for that instance if one exists, else the master slot's teacher. All reminder and schedule queries must use this rule.

## 7. Features and acceptance criteria

### F1. Timetable upload (admin page)

- Upload `.xlsx`; show validation errors by sheet and row, or a success summary (teacher count, slot count).
- Link to download the sample template.
- AC: a valid sample imports in under 3 seconds; an invalid file imports nothing.

### F2. Teacher registration

- After import, the admin page lists teachers with a registration status and a **deep link** `https://t.me/<bot>?start=<registration_code>` plus a copy button.
- Teacher opens the link, bot receives `/start <code>`, stores `telegram_chat_id`, replies with a confirmation showing the teacher's name.
- Invalid or reused code gets a clear error message.
- AC: after registering, the admin page shows the teacher as registered.

### F3. Period reminders

- A scheduler job runs every minute. It selects schedule instances (creating them lazily for today) whose effective teacher is registered, start time falls within the next `REMINDER_LEAD_MINUTES` (default 5), and no `reminder_log` row exists.
- Message: "Period {n} starting at {HH:MM}: {class\_name}, {subject}." Mark substituted periods with "(covering for {name})" for the substitute.
- AC: a seeded slot 5 minutes ahead produces exactly one message; restarting the app does not resend it.
- Add a hidden admin action "fast-forward clock" or env `FAKE_NOW` so the demo does not wait for real time.

### F4. Substitution request (the agent)

- A registered teacher sends any free-text message that is not a command. The bot routes it to the LangGraph agent. Teachers can also use `/sub` to start a guided prompt.
- See section 8 for the graph.

### F5. Human approval

- The requester receives a Telegram message with the parsed request, the top candidate, up to two alternates, and the drafted message, with inline buttons: **Approve**, **Edit message**, **Pick another**, **Cancel**.
- Nothing is sent to any candidate until the requester approves. Optional env `ADMIN_APPROVAL_REQUIRED=true` routes approval to a configured admin chat instead.
- AC: killing and restarting the app while a request waits for approval, then tapping Approve, still resumes correctly (checkpointer).

### F6. Candidate response

- Candidate receives the drafted message with **Accept** and **Decline** buttons.
- Accept: substitution becomes `accepted`, instance status becomes `substituted`, requester and candidate both get confirmations, and the substitute's reminder for that period fires from then on.
- Decline or no reply within `CANDIDATE_TIMEOUT_MINUTES` (default 30): loop back to the next-ranked candidate, re-seeking requester approval only if `REAPPROVE_ON_RERoute=true` (default false, to reduce friction after the first approval).
- AC: a decline automatically contacts the next candidate; exhausting all candidates notifies the requester and the admin.

### F7. Admin web page

- Pages: **Upload**, **Teachers** (registration status and links), **Today** (effective schedule for today with substitutions highlighted), **Substitutions** (log with status, filters by date), **Fairness** (count of substitutions covered per teacher this month).
- Single shared admin password from env, session cookie. Server-rendered with HTMX; no SPA.
- AC: every state change from the bot is visible after a page refresh.

### F8. Evaluation harness

- `eval/parser_cases.jsonl` with at least 30 labeled messages (English, informal, some with typos and relative dates like "tomorrow", "day after", "Friday afternoon").
- Script `python -m eval.run_parser_eval` prints field-level accuracy (date, periods, reason) and exact-match rate.
- Logging for the metrics the report needs: request created time, approval time, accepted time (turnaround), and approve vs edit vs reject counts. Expose them on the Fairness/Metrics page.

## 8. LangGraph agent specification

**State (`TypedDict`)**: `requester_id`, `raw_message`, `parsed` (date, periods list or ranges, reason, confidence), `affected_instances`, `candidates` (ordered list with scores), `current_candidate_index`, `draft_message`, `approval` (approve / edit / switch / cancel plus payload), `candidate_response`, `substitution_id`, `status`.

**Nodes**

1. `parse_intent` (Gemini, structured output via a Pydantic schema). Resolves relative dates against the current date in `Asia/Kolkata`. If date or periods are missing or ambiguous, set `needs_clarification` and route to `ask_clarification`.
2. `ask_clarification` sends one clarifying question to the requester and ends this run; the next message from that teacher resumes with merged context.
3. `resolve_instances` (plain code): map the parsed periods to the requester's actual schedule instances for that date. If none match, tell the requester and end.
4. `find_candidates` (plain code): for each affected instance, teachers with no slot and no accepted substitution at that time, registered on Telegram. Prefer same subject, then same department.
5. `rank_candidates` (plain code, deterministic): score = subject match (+3), same department (+1), minus 1 per substitution covered in the last 30 days, minus 2 if already covering earlier the same day. Tie-break by name. Keep this explainable; show the reason in the approval card.
6. `draft_message` (Gemini): short polite request naming class, subject, date, time, and requester.
7. `human_approval`: calls `interrupt(payload)` with the approval card data. Resume value is the button choice and optional edited text. Route: approve to `notify_candidate`, edit to `human_approval` (re-show), switch to `human_approval` with next candidate, cancel to END.
8. `notify_candidate`: create the `substitutions` row (`awaiting_candidate`), send the Telegram message, then `interrupt()` again waiting for the candidate's Accept/Decline (or timeout event from the scheduler).
9. `finalize`: on accept, mark instance `substituted`, notify both parties. On decline or timeout, increment `current_candidate_index` and go to `draft_message` for the next candidate, or to `escalate` when none remain.
10. `escalate`: notify requester and admin that no substitute was found.

**Rules**

- One `thread_id` per request, stored in `sub_requests`.
- Use `Command(resume=...)` from the Telegram callback handlers to resume the graph.
- LLM calls only in `parse_intent` and `draft_message`. Everything with consequences (availability, ranking, DB writes) is deterministic code.
- Handle Gemini rate-limit errors with retry and backoff; on repeated failure, fall back to asking the teacher to use `/sub` guided mode.
- Verify interrupt/resume API usage against the current LangGraph documentation before coding.

## 9. Telegram interaction design

Commands: `/start <code>`, `/today` (my schedule today), `/tomorrow`, `/sub` (guided request), `/mystatus` (my open requests), `/help`.

All buttons use callback data of the form `action:request_id[:arg]`. Validate that the user pressing a button is the expected participant (requester or the specific candidate); ignore others.

## 10. Edge cases the prototype must handle

- Candidate becomes busy between ranking and acceptance: re-check availability on Accept; if conflicted, auto-decline and move on.
- Two requests targeting the same candidate and slot: first accepted wins; the second is told the slot is taken and is re-routed.
- Requester cancels after the candidate already accepted: revert instance to `scheduled` and notify the substitute.
- Request for a past period or date: reject with an explanation.
- Teacher not registered on Telegram is never a candidate.
- Duplicate `/start` with the same code from a different chat: reject.
- Timezone: all comparisons in `Asia/Kolkata`.
- Period times that already started today: do not send reminders retroactively.

## 11. Configuration (env)

`TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `ADMIN_PASSWORD`, `DATABASE_URL` (default `sqlite:///app.db`), `TZ`, `REMINDER_LEAD_MINUTES`, `CANDIDATE_TIMEOUT_MINUTES`, `ADMIN_APPROVAL_REQUIRED`, `FAKE_NOW`. Provide `.env.example`; never commit secrets.

## 12. Suggested project structure

```
app/
  main.py              # FastAPI app, lifespan starts bot + scheduler
  config.py
  db/ (models.py, session.py)
  services/ (timetable_import.py, schedule.py, availability.py, ranking.py, reminders.py)
  agent/ (state.py, nodes.py, graph.py, prompts.py, llm.py)
  bot/ (handlers.py, callbacks.py, messages.py)
  web/ (routes.py, templates/, static/)
eval/ (parser_cases.jsonl, run_parser_eval.py)
tests/
seed/ (sample_timetable.xlsx, make_seed.py)
README.md
```

## 13. Seed data for the demo

Generate `seed/sample_timetable.xlsx`: 8 teachers across 2 departments with overlapping subjects, Mon-Fri, 6 periods per day, realistic gaps so free teachers exist in every slot. Include a script that loads it and prints each teacher's registration link.

## 14. Build order and the 50% line

Build in this order. After each phase, run tests and give a short demo script.

**Phase 1: Foundation (about 20%)** Project setup, config, DB models, Excel import with validation, seed data, admin Upload and Teachers pages, admin password.

**Phase 2: Telegram and reminders (about 20%)** Bot start, `/start <code>` registration, `/today`, schedule service with effective-teacher rule, minute-tick reminder job with `reminder_log`, `FAKE_NOW` support.

**Phase 3: Agent happy path (about 15%)** LangGraph with checkpointer, `parse_intent` to `find_candidates` to `rank_candidates` to `draft_message` to `human_approval` interrupt to `notify_candidate` to candidate Accept to `finalize`. Admin Substitutions and Today pages reflect the result.

**>>> 50% milestone reached here: a teacher can type a plain-English request, approve a drafted message, a candidate accepts, and the substitute then gets the reminder.**

**Phase 4: Robustness (about 20%)** Decline and timeout loop, clarification flow, edit/switch/cancel buttons, conflict re-checks, revert on cancel, escalate node, Gemini retry and fallback.

**Phase 5: Evaluation and polish (about 15%)** Parser eval set and script, metrics page, fairness page, README with setup and demo steps, screenshots.

## 15. Definition of done for the prototype (50% target)

- Phases 1 to 3 complete and demoable with the seed data.
- `pytest` passes for: timetable validation, effective-teacher rule, availability, ranking, reminder idempotency.
- A written demo script: upload, register two Telegram accounts, wait or fast-forward for a reminder, send "I'm unwell tomorrow, please arrange cover for my 2nd period", approve, accept on the second account, see the log on the admin page.

## 16. Instructions to the coding agent

- Start by producing a short implementation plan for Phase 1, then build and test before moving on.
- Keep LLM usage minimal and isolated; never let the LLM write to the database or decide availability.
- Prefer simple, readable code over abstractions; this is a student prototype that will be explained in a viva.
- Write tests alongside each service.
- Ask before adding any dependency not listed in section 4.
- Keep a `docs/DECISIONS.md` noting any deviation from this PRD and why.

## 17. Risks

- Gemini free-tier rate limits or model-name changes: keep model in env, add retry, keep guided `/sub` fallback.
- LangGraph interrupt/resume subtleties: build the approval step first as a tiny standalone test before wiring Telegram.
- Telegram polling plus APScheduler in one process: use a single asyncio loop and test restart behavior early.
- Messy real timetables: out of scope for the prototype; the fixed template is the contract.
