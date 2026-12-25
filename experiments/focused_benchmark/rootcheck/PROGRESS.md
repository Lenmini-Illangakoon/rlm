# RootCheck progress

Build log for the offline proof of concept. It holds no trace content and no reference answers.
"Phase 0" is the amended record (`amended2`). "v3.3" is the design baseline.

## Status

| Step | Scope | State |
|---|---|---|
| 0 | Preflight | Passed on 25 December 2026, no mismatches |
| 1 | Models, settings and trace reader | Built and tested, awaiting owner review |
| 2 | Evidence ledger | Not started |

## Interpretations

Owner rulings made after Step 0. They settle points the records leave open and change no frozen value.

| Topic | Ruling | Source |
|---|---|---|
| Iteration reserve | The current turn counts as used, so a turn must remain after it. | v3.3 §6.4 |
| Combined plan | Add the per-risk reserves for time, cost, tokens and requests. Keep the iteration reserve at 1, because one hold means one message and one further turn. | Phase 0 §6 |
| Closing sentence | Use the Phase 0 text exactly. | Phase 0 §7 |
| Sampling | Use zero-based positions. Feedback also shows each record's identifying details. | Phase 0 §8 |
| Later check in the same turn | D is `NO` with the reason logged. C keeps its state at capture. | v3.3 §6.4, §3.1 |
| Unrecognised helper calls | `llm_query_batched`, `rlm_query` and `rlm_query_batched` are not recognised. If their results affect a required assessment, the result is `INDETERMINATE`. Never treat an opaque or error result as verified or risk-free. | Phase 0 §8, §2.2 |
| Ledger (Step 2) | Store node, parent and depth for each event. Analyse only root blocks. Confirm a real child run by `node_start`, not by the route label. | Owner ruling |

## Step 1: models, settings and trace reader

- **Base revision:** `1bc931b`, tag `focused-benchmark-pilot-v1.8`. Nothing is committed.
- **Sources:** Phase 0 §1.1, §1.3, §3–§8. v3.3 §3.4–§3.6, §6.3, §6.6. Skill §3, §5, §6.

| File | Content |
|---|---|
| `models.py` | A–D states, reason codes, decision record and strict policy loading |
| `settings.json` | Phase 0 §8 values only, simulated resources included |
| `manifest.json` | Three recorded traces and the tokenizer file, each with its SHA-256 |
| `trace_reader.py` | Path, link and digest checks before any parsing |
| `tests/` | `conftest.py`, `test_models.py`, `test_trace_reader.py` |

**Behaviour to know**

- An `Assessment` cannot hold an answer to a question after an earlier question stopped the sequence.
- Settings with a missing, extra, repeated or invalid value are refused. Nothing is defaulted.
- Costs are exact decimals, so equality at a reserve passes as Phase 0 §6 requires.
- The policy revision is the settings file's SHA-256 with LF line endings, so a Git checkout cannot change it.
- The reader hashes the same bytes that it parses. A missing file is `BLOCKED`. Any other refusal is `FAIL`.
- Tests block network access for the whole process and remove their scratch folders in `.local/rootcheck`.

**Results**

| Check | Result |
|---|---|
| Tests | 153 passed, 0 failed, 0 skipped |
| Ruff check and format | Clean |
| External calls | 0 |

**Limitations**

- The recorded traces were verified and parsed as JSON lines. Event types, order and fields are Step 2 work.
- The manifest accepts recorded traces and the tokenizer only. Constructed cases need their own input kind in Step 9.
- The closing sentence belongs to Phase 0 §7, so it is not in `settings.json`. Step 8 must place it.

**Next gate:** owner review of Step 1, then Step 2.
