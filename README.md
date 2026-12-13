# Renewal Decision Assistant

**Our entry for the WorkElate "Are the 12 buses booked?" challenge.**

It is 4:12 pm in Pune. Leena has 48 minutes to keep 12 night-shift buses. Someone wrote "Done", the supplier quotes "+8%", and the VP hasn't cleared a higher price. This assistant reads every record she could see at that moment. It tells her what is actually true, cites the records that prove it, explains which evidence it rejected and prepares the next step for a person to review. It never sends anything.

| Data set | Questions | Checker result | Run time |
| --- | ---: | --- | ---: |
| Pilot (1,000 people) | 605 groups | **20.00 / 20, PASS** | 0.04 s |
| Rollout (10,000 people) | 6,005 groups | **20.00 / 20, PASS** | 0.39 s |

Python 3.9 or later, standard library only. Works offline. No packages, no setup.

---

## Quick start

```sh
git clone <this-repo-url>
cd <repo-folder>

# Answer every question in a data folder
python3 solve.py data/1000/renewal > answers.jsonl
python3 check.py renewal 1000 answers.jsonl
```

> **Windows:** use `py` in place of `python3`. In PowerShell 5.1, `>` adds a byte-order mark that the checker rejects, so write the file with `--out` instead:
> `py solve.py data/1000/renewal --out answers.jsonl`

### See it working

```sh
python3 -m renewal serve                                    # demo web app at http://127.0.0.1:8000
python3 -m renewal explain data/1000/renewal x29e267e6f08b  # one answer, with evidence and rejected records
python3 -m renewal timeline data/1000/renewal x79d7179279ab # the afternoon, stop by stop (4:12 → 5:01 pm)
python3 -m renewal replay   data/1000/renewal x29e267e6f08b # same event twice, still one reminder
python3 -m renewal bench                                    # baseline vs indexed, both sizes
python3 -m unittest -v                                      # 27 tests
```

---

## What it decides: the Pune case

For question `x29e267e6f08b` at 16:12 IST:

- **The buses are not reserved.** The 15:48 "HOLD" email looks valid, but it came from Kavya Rao the *analyst*. The contract allows only the assigned buyer or the procurement lead to place the hold.
- **The real increase is 10%, not 8%.** It goes from INR 52.8 lakh to INR 58.08 lakh a year. The supplier's 8% leaves out the mandatory dispatch desk.
- **The price is not cleared.** Finance approved it, but the VP named in the current policy recorded a hold.
- **Arjun Mehta still owns the follow-up.** It was due at 15:30 and is overdue.
- **Next step:** request a capacity-only hold now, keep the single live reminder and leave the price decision for later.

Every claim links to a record ID, and 20 rejected records are listed with reasons. They include a bounced email, a draft, the wrong desk, the wrong schedule code and a look-alike supplier domain. See [SUBMISSION.md](SUBMISSION.md) for the full write-up.

---

## How it works

```
records ──► INGEST ──► STORE ──► GATE ──────────────► RULES ──► OUTPUT
            time zones  indexed   may this person      agreement   answer + proof IDs
            dedupe      by company see it? was it      price       rejected records
                        + room    valid at that time?  approval    supplier draft (leak-checked)
                                                       follow-up
new event ──► back to INGEST ──► recompute only that room
```

| Principle | What it means here |
| --- | --- |
| **Rules decide, not guesses** | The same input always gives the same output. The scored answer uses no AI. |
| **No looking into the future** | At 4:12 pm, records from 4:13 pm do not exist. |
| **No grant, no details** | A viewer without current access gets empty fields. |
| **Replays are safe** | A duplicate event is counted and ignored, so there is still one reminder. |
| **Look up, don't scan** | 10,000 people: 0.39 s indexed vs 55 s scanning (about 140× faster). |
| **Redo only what changed** | One new email re-reads about 100 records, not all 2,000+. |
| **Private limits stay inside** | Supplier drafts are checked for internal figures and approval words before they are shown. |

Full design, the eight terms and the demo script: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### Optional AI reviewer

The web demo can call Gemini to explain a decision in plain language. It **never decides**: the engine checks every figure the AI writes and rejects unsafe draft rewrites. It is off unless `GEMINI_API_KEY` is set in a local `.env` file, which git ignores. Scoring never loads it.

---

## Project layout

| Path | Contents |
| --- | --- |
| [solve.py](solve.py) | The one command for the judges |
| [renewal/](renewal/) | The package: loader, indexed store, rules engine, explanations, CLI, web app, optional AI |
| [tests/](tests/) | 18 change tests (shuffled, replayed, re-dated and broken data, revoked access and more) and 9 AI guard-rail tests |
| [outputs/](outputs/) | `pilot.jsonl` and `rollout.jsonl`, the submitted answers |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Design, status table, demo script |
| [SUBMISSION.md](SUBMISSION.md) | Submission note: reproduction, one decision explained, performance |
| [CHALLENGE.md](CHALLENGE.md), [STORY.md](STORY.md), [PUNE-CASE.md](PUNE-CASE.md), [GUIDE.md](GUIDE.md) | The original challenge brief and data guide |
| `check.py`, `starter.py`, `data/` | The original kit, unchanged |

All organisations, people and records in the data are fictional.
