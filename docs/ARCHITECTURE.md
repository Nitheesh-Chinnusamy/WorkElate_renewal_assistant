# Renewal decision assistant: architecture

How the assistant is built. The status table at the end says what is built and measured, and what is only a design.

## The one-line story

> Records come in, I keep only what is valid and visible, rules decide, and every answer shows its proof.

## The picture

The numbers match the terms explained below.

```
   10 data files: tasks, documents, mail, chat, approvals, ...
                              │
                              ▼
        ┌───────────────────────────────────────────┐
        │ A. INGEST                                 │
        │    read, convert time zones               │
        │    drop duplicate events          ①       │
        └─────────────────────┬─────────────────────┘
                              ▼
        ┌───────────────────────────────────────────┐
        │ B. STORE                                  │
        │    lookup tables                  ②       │
        │    grouped by company + room      ③       │
        └─────────────────────┬─────────────────────┘
                              ▼
   Question ──► ┌───────────────────────────────────┐
   who, when    │ C. GATE                           │
                │    may this person see it?  ④     │──► no: empty answer
                │    was it valid at that time? ⑤   │
                └─────────────┬─────────────────────┘
                              ▼
        ┌───────────────────────────────────────────┐
        │ D. RULES ENGINE                   ⑥       │
        │                                           │
        │    Agreement ──► Price ──┬──► Approval ─┐ │
        │        │                 │              ├─┼──► Next action
        │        └────────► Follow-up ────────────┘ │
        └─────────────────────┬─────────────────────┘
                              ▼
        ┌───────────────────────────────────────────┐
        │ E. OUTPUT                                 │
        │    supplier draft, no private data  ⑦     │
        │    proof IDs and rejected records         │
        └──────┬────────────────────────────┬───────┘
               ▼                            ▼
        Command line (JSONL)          Web screen (demo)

   New event ──► back to A ──► recalculate only that room  ⑧
```

## The eight terms, with Pune examples

| No. | Term | Simple meaning | Pune example | Say this |
|---|---|---|---|---|
| ① | Idempotency | The same event twice changes nothing | A replayed request gives one reminder | "Replays are safe." |
| ② | Indexing | Prepare lookups, don't rescan every file | Find this room's emails directly | "I look up, I don't search everything." |
| ③ | Partitioning | Split the data into independent groups | Pune's records sit in their own room | "Rooms can be spread across servers." |
| ④ | Access control | Only allowed people get answers | Leena has a grant for this room | "No grant, no details." |
| ⑤ | Temporal validity | Use only what was true at that time | At 4:12 I ignore later emails | "It never looks into the future." |
| ⑥ | Deterministic rules engine | Same input, same output | 10% is above the 6% limit | "Rules decide, not guesses." |
| ⑦ | Data minimisation | Share only what is needed | The supplier never sees the internal limit | "Private limits stay inside." |
| ⑧ | Incremental recomputation | Redo only what changed | A new Pune email updates only Pune | "One update doesn't mean a full rerun." |

## Demo script

| Step | Point at | Do | Say |
|---|---|---|---|
| 1 | Question | Open Pune at 4:12 pm | "Leena has 48 minutes." |
| 2 | C. Gate | Show access and time | "First, what may she see, as of now?" |
| 3 | D. Rules | Show the five results | "Not reserved. Price is up 10% and not approved." |
| 4 | E. Output | Open "Why not?" | "Here is what I rejected, and why." |
| 5 | ① | Send one event twice | "Still one reminder." |
| 6 | ⑧ | Add a valid HOLD email | "Pune changes to closed. Other rooms are untouched." |
| 7 | ③ | Show the diagram | "This is how it would scale." |

## Where each part lives

| Part | File |
|---|---|
| A. Ingest | [loader.py](../renewal/loader.py), [timeutil.py](../renewal/timeutil.py) |
| B. Store: indexes, duplicates | [store.py](../renewal/store.py) |
| C. Gate, D. Rules | [engine.py](../renewal/engine.py), [documents.py](../renewal/documents.py) |
| Command line, scored output | [solve.py](../solve.py), [cli.py](../renewal/cli.py) |
| E. Output: brief, "Why not?", drafts, leak check, timeline | [explain.py](../renewal/explain.py), [ledger.py](../renewal/ledger.py), [money.py](../renewal/money.py) |
| Web screen and "Break it" | [server.py](../renewal/web/server.py), [index.html](../renewal/web/static/index.html) |
| F. Optional AI reviewer (Gemini), claim checker, draft checker | [ai.py](../renewal/ai.py) |
| Tests | [test_changes.py](../tests/test_changes.py), [test_ai.py](../tests/test_ai.py) |
| Measurements | [bench.py](../renewal/bench.py), [perf.py](../renewal/perf.py) |

## Status (checked 2026-12-13)

| Part | Status | Proof |
|---|---|---|
| Rules engine (D), access and time checks (C) | Built | Checker 20/20 at both sizes |
| Duplicate removal ① | Built and tested | `tests/`, "Replay every event twice" |
| Indexing ② | Built and measured | 10,000 people: 55 s baseline vs 0.39 s |
| Partitioning by room ③ | Built, on one machine | Each question reads only its room |
| Access control ④, temporal validity ⑤ | Built and tested | No-access and future-record tests |
| Data minimisation ⑦ | Built | Automatic leak check on supplier drafts |
| Incremental recomputation ⑧ | Built and measured | One update reads 93 of 2,132 records |
| "Why not?", web screen, "Break it" | Built | `py -m renewal serve` |
| AI reviewer (F): explains, never decides | Built; tested offline with a stand-in | 9 AI tests; run `py -m renewal ai` with the real key |
| Multiple servers | Not built: a scaling design only | Say "my design", not "I run" |
