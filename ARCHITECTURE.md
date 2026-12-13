# Renewal decision assistant: architecture

This is the **planned** design. Check the status table at the end before presenting.

## The one-line story

> Records come in, we keep only what is valid and visible, rules decide, and every answer shows its proof.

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
| ② | Indexing | Prepare lookups, don't rescan every file | Find this room's emails directly | "We look up, we don't search everything." |
| ③ | Partitioning | Split the data into independent groups | Pune's records sit in their own room | "Rooms can be spread across servers." |
| ④ | Access control | Only allowed people get answers | Leena has a grant for this room | "No grant, no details." |
| ⑤ | Temporal validity | Use only what was true at that time | At 4:12 we ignore later emails | "We never look into the future." |
| ⑥ | Deterministic rules engine | Same input, same output | 10% is above the 6% limit | "Rules decide, not guesses." |
| ⑦ | Data minimisation | Share only what is needed | The supplier never sees our limit | "Private limits stay inside." |
| ⑧ | Incremental recomputation | Redo only what changed | A new Pune email updates only Pune | "One update doesn't mean a full rerun." |

## Demo script

| Step | Point at | Do | Say |
|---|---|---|---|
| 1 | Question | Open Pune at 4:12 pm | "Leena has 48 minutes." |
| 2 | C. Gate | Show access and time | "First, what may she see, as of now?" |
| 3 | D. Rules | Show the five results | "Not reserved. Price is up 10% and not approved." |
| 4 | E. Output | Open "Why not?" | "Here is what we rejected, and why." |
| 5 | ① | Send one event twice | "Still one reminder." |
| 6 | ⑧ | Add a valid HOLD email | "Pune changes to closed. Other rooms are untouched." |
| 7 | ③ | Show the diagram | "This is how it would scale." |

## Status (update before presenting)

| Part | Status |
|---|---|
| Rules engine (D), access and time checks (C) | Draft passes the local checker at both sizes |
| Duplicate removal ① | In the draft, not yet tested |
| Grouping by room ②③ | In the draft, on one machine only |
| Incremental recomputation ⑧ | Not built |
| Supplier draft ⑦, "Why not?", web screen | Not built |
| Multiple servers | Not planned: a scaling idea only |
