# Renewal Decision Assistant

**A solo build for the WorkElate *"Are the 12 buses booked?"* challenge: an offline, rules-based assistant that turns a messy afternoon of emails, contracts and approvals into one answer it can defend.**

| Data set | Checker result | Full run | Answer after one new email |
| --- | --- | ---: | ---: |
| Pilot · 1,000 people · 605 answer groups | **20.00 / 20 · PASS** | 0.04 s | 0.14 ms |
| Rollout · 10,000 people · 6,005 answer groups | **20.00 / 20 · PASS** | 0.39 s | 0.17 ms |

Pure Python standard library · no packages · no network · about 3,700 lines · 27 tests

---

## The problem

It is **4:12 pm in Pune**. Leena, a procurement lead, has **48 minutes** to keep 12 night-shift buses before the supplier releases them at 5 pm. Her inbox appears to answer every question, and much of it is misleading:

- Someone wrote **"Done."** It was a cost spreadsheet, not a reservation.
- A **"HOLD" email** reached the right desk with the right code, but the sender wasn't allowed to place a hold.
- The supplier says the price is up **8%**. The real figure is **10%**, because the mandatory dispatch desk was left out.
- **Two people named Kavya** and **two suppliers with near-identical names** are writing about the same buses.
- **Finance approved** the price. The **VP** named in the current policy recorded a hold.

A search box or a chatbot will repeat the first plausible answer it finds. This assistant had to tell Leena what was actually true at that moment, prove it record by record, and prepare her next step without sending anything.

## What I found studying the case

I worked through the Pune case by hand, record by record, and listed every way the evidence could mislead. That hand check became both the design rules and a test the engine must match:

1. **The right person matters, not just the right words.** The contract allows only the assigned buyer or the procurement lead to place a hold. Most of the tempting evidence fails on *who* sent it, not *what* it says.
2. **Time is a filter, not a detail.** An answer at 4:12 pm must ignore everything after 4:12 pm, even when later records would make the story look simpler.
3. **Ownership changes hands.** A promise belongs to whoever owned the task when it was due. Only the latest accepted hand-off counts.
4. **Prices hide in contract text.** The "real increase" means comparing the original agreement, the current one with its riders, and the latest valid offer, and keeping recurring charges apart from one-off fees.
5. **Two approvals are not one.** The policy says whose approval counts, and it can change. A pause stops supplier contact until someone releases it.
6. **Saying nothing is sometimes the correct answer.** A viewer without current access gets empty fields, not a partial leak.

## The answer for Leena

Question `x29e267e6f08b`, 16:12 IST:

> **The buses are not reserved, with 48 minutes left.** The real increase is **+10%** (INR 52.8 lakh → 58.08 lakh a year), not the quoted 8%. The price is **not cleared**: Finance approved it but the VP's hold stands. **Arjun Mehta** still owns the follow-up, which was due at 15:30 and is overdue. **Next step:** request a capacity-only hold now, keep the single reminder and decide the price separately.

Every sentence links to a source record. **20 tempting records are rejected, each with a reason:** a bounced email, an unsent draft, the wrong desk, schedule `PN-N12-B` instead of `PN-N12`, and a cheaper quote from the look-alike domain `copperleaf-freight.example`. Moving the clock through 4:24, 4:36, 4:43, 4:48 and 5:01 pm shows exactly when responsibility, price or delivery changes.

## How it works

```
records ──► INGEST ──────► STORE ─────────► GATE ──────────────► RULES ──────► OUTPUT
            time zones     indexed by        may this person      agreement      answer + proof IDs
            duplicates     company + room    see it? was it       price          rejected records, with reasons
            dropped                          valid at that time?  approval       supplier draft, leak-checked
                                                                  follow-up
new event ──► back to INGEST ──► recompute only the affected room
```

| Principle | In practice |
| --- | --- |
| **Rules decide** | Deterministic: the same input always gives the same answer. The scored output uses no AI. |
| **No looking into the future** | Records after the question's time don't exist for that question. |
| **No grant, no details** | Access is checked as of the question's time, so revoked access counts as no access. |
| **Replays are safe** | Events are stored by company and ID. A byte-identical replay is counted and ignored, and there is still one reminder. |
| **Look up, don't scan** | Records are indexed once by company, room and task. |
| **Redo only what changed** | A new record joins the existing indexes, and only its room is recomputed. |
| **Private limits stay inside** | Supplier drafts are checked for internal figures, limits and approval words before they are shown. |
| **Fail safe, not confident** | If contract wording changes, the field is left empty with a warning rather than guessed. |

Full design, status table and demo script: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Measured, not assumed

I built a **baseline** that applies the same rules but scans whole tables for every lookup, so I could check whether the indexing actually helps. It's a measurement as well as a fallback. Each figure is the median of 3 separate processes on a Windows 11 laptop running Python 3.14.

| People | Approach | Total time | Peak memory | After one update | Score |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Baseline scan | 0.34 s | 24.7 MiB | 1.28 ms · 3,134 records read | 20/20 |
| 1,000 | **Indexed** | **0.04 s** | 25.0 MiB | **0.14 ms · 69 records read** | 20/20 |
| 10,000 | Baseline scan | 55.00 s | 60.3 MiB | 14.18 ms · 31,296 records read | 20/20 |
| 10,000 | **Indexed** | **0.39 s** | 63.0 MiB | **0.17 ms · 252 records read** | 20/20 |

At 10,000 people the indexed engine is **about 140× faster** and reads **238 thousand records instead of 68.9 million**. Both versions give identical answers, and a test checks that they do. Reproduce with `python3 -m renewal bench`.

## Tested against a changed case

The judges run a case I haven't seen, so the 27 tests change the data deliberately rather than only checking the pilot:

- **Same story, different surface:** shuffled rows, renamed IDs and people, the whole case moved to another date
- **Hostile evidence:** a look-alike supplier quote, a lead from another renewal, a lead whose access was revoked, a withdrawn quote
- **Time and state:** future-dated records, a VP pause and release, repeated hand-offs, a valid hold that closes the case and cancels its reminder
- **Broken input:** malformed lines skipped without crashing, reworded contracts failing safely
- **AI guard rails (9 tests):** invented figures are caught, nothing goes out without access, unsafe draft rewrites are rejected, and scoring never loads the AI

## Quick start

```sh
python3 solve.py data/1000/renewal > answers.jsonl
python3 check.py renewal 1000 answers.jsonl
```

> **Windows:** use `py` in place of `python3`. In PowerShell 5.1, `>` adds a byte-order mark that the checker rejects, so use
> `py solve.py data/1000/renewal --out answers.jsonl`

```sh
python3 -m renewal serve                                    # demo web app at http://127.0.0.1:8000
python3 -m renewal explain  data/1000/renewal x29e267e6f08b # one answer, with evidence and rejected records
python3 -m renewal timeline data/1000/renewal x79d7179279ab # the afternoon, stop by stop (4:12 → 5:01 pm)
python3 -m renewal replay   data/1000/renewal x29e267e6f08b # same event twice, still one reminder
python3 -m renewal bench                                    # baseline vs indexed, both sizes
python3 -m unittest -v                                      # all 27 tests
```

### Optional AI reviewer

The web demo can ask Gemini to explain a decision in plain language. **The AI explains; it never decides.** The engine checks every figure it writes and rejects any draft rewrite that leaks internal data. It is off unless `GEMINI_API_KEY` is set in a local `.env` file, which git ignores.

## Project layout

| Path | Contents |
| --- | --- |
| [solve.py](solve.py) | One command for any data folder |
| [renewal/](renewal/) | Loader, indexed store, rules engine, contract reader, explanations, CLI, web app, optional AI |
| [tests/](tests/) | 18 changed-case tests and 9 AI guard-rail tests |
| [outputs/](outputs/) | `pilot.jsonl` and `rollout.jsonl`, the submitted answers |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Design, build status, demo script |
| [SUBMISSION.md](SUBMISSION.md) | Submission note: reproduction, one decision explained, performance |
| [CHALLENGE.md](CHALLENGE.md), [STORY.md](STORY.md), [PUNE-CASE.md](PUNE-CASE.md), [GUIDE.md](GUIDE.md) | The original challenge brief and data guide |
| `check.py`, `starter.py`, `data/` | The original kit, unchanged |

All organisations, people and records in the data are fictional.
