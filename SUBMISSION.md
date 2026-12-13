# Team submission · Are the 12 buses booked?

**Team** __________   **Members** __________

## How to reproduce the result

- **Language:** Python 3.9 or later (measured on 3.14.3). Standard library only. No setup step and no packages.
- **One command for any data folder:**

  ```sh
  python3 solve.py <folder-with-questions.jsonl> > answers.jsonl
  ```

  On Windows, use `py` in place of `python3`. In Windows PowerShell 5.1, `>` adds a byte-order mark that the checker rejects, so use `--out answers.jsonl` instead.
- **External models or services:** none for the scored answer. `solve.py` makes no network calls and uses no AI model. The web demo has an optional Gemini reviewer that explains decisions, and the engine checks every figure it writes. It's off unless `GEMINI_API_KEY` is set in `.env`. The code is in [renewal/ai.py](renewal/ai.py) and its tests in [tests/test_ai.py](tests/test_ai.py).
- **Outputs and checker results:**

  | File | Command | Result |
  | --- | --- | --- |
  | `outputs/pilot.jsonl` | `python3 check.py renewal 1000 outputs/pilot.jsonl` | 605/605 groups, 20.00/20, PASS |
  | `outputs/rollout.jsonl` | `python3 check.py renewal 10000 outputs/rollout.jsonl` | 6005/6005 groups, 20.00/20, PASS |

- **Project layout:**

  | Path | Contents |
  | --- | --- |
  | `solve.py` | The one command for the judges |
  | `renewal/` | Our package: rules engine, explanations, command line, web app |
  | `tests/` | Change tests and AI guard-rail tests (27 in all) |
  | `outputs/` | Answer files for both sizes |
  | `docs/` | Architecture and demo script |
  | `check.py`, `starter.py`, `data/`, guides | The original kit, unchanged (its README is now `CHALLENGE.md`) |

- **Other commands:**

  | Command | What it shows |
  | --- | --- |
  | `python3 -m unittest -v` | 27 tests. 9 AI guard-rail tests: invented figures caught, nothing sent without access, unsafe draft rewrites rejected, scoring never loads the AI. 18 change tests: shuffled, replayed, renamed, re-dated, future-dated and broken data; another renewal's lead; revoked access; withdrawn quote; VP pause; repeated hand-offs |
  | `python3 -m renewal explain <folder> <question-id>` | Readable answer with evidence, rejected records and drafts |
  | `python3 -m renewal timeline <folder> <task-id>` | The afternoon, stop by stop |
  | `python3 -m renewal serve [folder]` | Demo web app at `http://127.0.0.1:8000` |
  | `python3 -m renewal bench` | The performance table below |

## One decision in plain English

**Question `x29e267e6f08b`, 16:12 IST, asked by Leena Das (procurement lead):** *"Has anyone secured the buses with Kavya? What changed, and what should we do now?"*

**Our answer:** the buses are **not reserved**, with 48 minutes left before the 17:00 cut-off. The real increase is **10%** (INR 52,80,000 to INR 58,08,000 a year), not the 8% in the supplier's email, because that figure leaves out the mandatory dispatch desk. The price is **not cleared**: Finance cleared it, but the VP named in the current policy recorded "hold". Arjun Mehta still owns the follow-up, which was due at 15:30 and is now overdue. **Next step:** request a capacity-only hold now, keep the one existing reminder and leave the price decision for later.

| Claim | Record |
| --- | --- |
| Booking desk, schedule code, cut-off | Signed contract `xe0bab9171b00` |
| Current standby charge | Signed rider `xf193cf1f065f` |
| Latest valid offer and the email carrying it | Quote `xd45d4a1e193d`, email `x644f190f879f` |
| Policy and votes | Policy `xd08f8b22adbc`, VP `x89062471f7b3`, Finance `x31a1fa36f089` |
| Live reminder kept | `x414554e45b39` |

**One record we rejected:** email `x4c1a9cfbfebc` at 15:48. It looks like a valid reservation: delivered, to the correct desk, starting `HOLD PN-N12 / `. But the sender is Kavya Rao the internal **analyst**, and the contract allows only the assigned buyer or the procurement lead to exercise the hold. We list 20 other rejected records with reasons, including a bounced email, a draft, a wrong desk, a quote for schedule `PN-N12-B`, and a quote sent from the look-alike domain `copperleaf-freight.example`.

**Replaying a duplicate:** every record is stored by company and ID. A byte-identical replay is counted and ignored, so the answer and the reminder board stay the same, with one live reminder. In the demo, replaying all 62 records in the Pune room leaves the answer unchanged.

**Receiving an update:** a correct HOLD request added at 16:12 changes the answer to `closed` (late, because the promise was 15:30) and cancels the reminder. Recomputing it reads about 100 records instead of all 2,131. A HOLD dated later than the question, or a cheaper offer from a look-alike sender, changes nothing.

**Privacy:** the supplier draft is automatically checked for internal figures, limits and approval words before it is shown. A viewer without a current grant gets five nulls and no details.

## Performance

**Machine:** Windows 11 laptop, Intel 64-bit processor with 12 logical CPUs, Python 3.14.3. Each figure is the median of 3 separate processes, measured with `python3 -m renewal bench`.

**Baseline:** the same rules, with every lookup scanning the whole table. **Entry:** records are indexed once by company, room and task, so each question reads only its own room.

**How we measured:**
- **Total seconds:** the full process, including reading the files, answering every question and writing the output.
- **Peak memory:** the process's peak working set, from the Windows `GetProcessMemoryInfo` call (max RSS on Linux or macOS).
- **Time after one update:** we add one new email to a task room, then answer that room's question again. The figure is the median over 5 such updates.

| People | Approach | Total seconds | Peak memory in MiB | Time after one update | Checker points |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Baseline | 0.34 | 24.7 | 1.28 ms, 3,134 records read | 20/20 |
| 1,000 | Entry | 0.04 | 25.0 | 0.14 ms, 69 records read | 20/20 |
| 10,000 | Baseline | 55.00 | 60.3 | 14.18 ms, 31,296 records read | 20/20 |
| 10,000 | Entry | 0.39 | 63.0 | 0.17 ms, 252 records read | 20/20 |

At 10,000 people the entry is about 140 times faster, and reads 238,051 records per run instead of 68,875,587. Exact seconds vary between runs on a laptop; the records-read counts do not. Memory is about the same, because both versions hold the data in memory.

**Records read again after a change:** only the changed room's records, plus staff lookups by ID. The new record is added to the existing indexes, so nothing is rebuilt.

**What still needs human judgement:**
- **Contract wording:** the booking desk, cut-off, schedule code and charge lines are read from contract text. If the wording changes, we leave the answer empty and warn that a person needs to check it, instead of guessing.
- **Unknown charges:** a charge name we don't recognise is left out of the figures and reported as a warning.
- **Price acceptance:** we never decide it. We only show whether both approvals exist.
- **Not measured:** behaviour on data much larger than 10,000 people, and the web app under concurrent users. The web app is single-user.
