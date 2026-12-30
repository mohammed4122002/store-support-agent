# Store support agent

An Arabic customer-support agent for an online shop, built with **LangGraph** and **FastAPI**. It tracks orders, answers policy questions with their source, and prepares refunds that only a person can approve.

## Run it

```bash
docker compose up --build
```

Open http://localhost:8000. The demo uses invented orders and needs no API key.

Without Docker: `pip install -r requirements-dev.txt`, then `DEMO=1 uvicorn app.main:create_app --factory`. Tests: `python -m pytest`.

## How it works

```mermaid
flowchart LR
  read --> question & greet & ask & verify & handoff
  verify --> ask & mismatch & status & refund & handoff
  refund --> approval{{"approval (waits for a person)"}}
```

- **The model reads, the code decides.** The model only extracts the intent, order number and phone digits. Identity checks and refund rules are plain Python.
- **Identity first.** No order detail is shown before the last four phone digits match. Failures are counted on the order, so a new chat gives no extra guesses.
- **A person approves refunds.** The graph pauses with `interrupt()` and its state is saved in SQLite, so an approval still works after a restart.
- **No double refunds.** The refund is a single conditional update, so only one call can succeed.

## Settings

| Variable | Use |
| --- | --- |
| `DEMO=1` | Opens the demo page and the staff endpoints without a key. Never use it on a public server. |
| `STAFF_KEY` | Required when `DEMO` is off. Sent as the `X-Staff-Key` header. |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | Both set: a model reads the messages. Otherwise a keyword reader is used. |

## Limits

- The keyword reader understands only the phrases it lists. Real dialects need the model.
- It runs as one process. Several workers would need Postgres and a shared lock.
- Orders are sample data, "refund" marks the order and moves no money, and there is no WhatsApp connection yet.
- A public server also needs rate limiting. Five wrong guesses lock an order until staff reset it, so add a reset or a time limit first.
