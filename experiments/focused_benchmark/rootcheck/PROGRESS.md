# RootCheck progress

Build log for the offline proof of concept. It holds no trace content and no reference answers.
"Phase 0" is the amended record (`amended2`). "v3.3" is the design baseline.

## Status

| Step | Scope | State |
|---|---|---|
| 0 | Preflight | Passed on 25 December 2026, no mismatches |
| 1 | Models, settings and trace reader | Accepted by the owner |
| 2 | Evidence ledger and versions | Accepted provisionally by the owner, skipped revision numbers included |
| 2a | Supported code, in-place changes and aliases, search completeness | Closed by the owner on 26 December 2026 |
| 3 | Candidates, provisional rows and fallback attribution | Accepted by the owner with its documented limitations, 26 December 2026 |
| 4a | Unobserved-value derivation and possible reuse | Accepted by the owner, 26 December 2026 |
| 4b | Question A, dependency and exposure | Accepted by the owner, 26 December 2026. Ruling on printed results and one correction accepted provisionally |
| 5 | Question B, the six fallback conditions | Accepted and committed by the owner, 26 December 2026 (`8cfed8d`, 954 tests) |
| 6 | Question C, verification coverage | Accepted by the owner and committed (`284ecfa`, documentation pass `37bf78f`, 1,193 tests). C-L8 corrected 28 December 2026. Limitations C-L1 to C-L7 are kept for January |
| 7 | Question D, verification feasibility | Accepted by the owner, committed and pushed, with the nine rulings and the C-L8 correction (`44a317f`, `dd64218`, 1,433 tests) |
| 8 | Decision and feedback | Accepted by the owner, 29 December 2026 (`df50277`, 1,931 tests). Last implementation step of Phase 1 |
| 9 | Offline acceptance testing of T01 to T05 (Phase 2) | Accepted and closed by the owner with one outstanding finding (S9-F1), 29 December 2026 |
| 10 | Native behaviour preservation, T19 (Phase 3) | Accepted and closed by the owner, 29 December 2026 |
| 11 | Hold, delivery, resume and release, T20a and T20b (Phase 3) | Accepted and closed by the owner, 30 December 2026 |
| 12 | Final regression and reproducible demonstration (Phase 3) | Accepted and closed by the owner, 2 January 2027. Phase 3 closed. |

## Interpretations

Owner rulings made after Steps 0 and 1. They settle points the records leave open and change no frozen value.

| Topic | Ruling | Source |
|---|---|---|
| Iteration reserve | The current turn counts as used, so a turn must remain after it. | v3.3 §6.4 |
| Combined plan | Add the per-risk reserves for time, cost, tokens and requests. Keep the iteration reserve at 1, because one hold means one message and one further turn. | Phase 0 §6 |
| Closing sentence | Use the Phase 0 text exactly. Keep it as a constant in `decide.py`, with a test that it matches. | Phase 0 §7 |
| Fit failures | Use `message_too_long` only when the top risk alone exceeds the message limit. Use `NO_CONFIRMED_FIT` for other combined-fit failures. | Phase 0 §7, v3.3 §6.6 |
| Simulated iterations | The simulated 6 iterations include the current turn. | Phase 0 §8 |
| Three-risk cost | Step 8 adds a unit test for the three-risk plan that needs exactly the remaining $1.20. | Phase 0 §6, §8 |
| Sampling | Use zero-based positions. Feedback also shows each record's identifying details. | Phase 0 §8 |
| Later check in the same turn | D is `NO` with the reason logged. C keeps its state at capture. | v3.3 §6.4, §3.1 |
| Unrecognised helper calls | `llm_query_batched`, `rlm_query` and `rlm_query_batched` are not recognised. If their results affect a required assessment, the result is `INDETERMINATE`. Never treat an opaque or error result as verified or risk-free. | Phase 0 §8, §2.2 |
| Conditional append (26 December 2026) | Support `if condition:` with no else or elif when the condition and body use only supported operations. Reason: §2.1 covers "only the forms needed by R02-A2", and this form combines two listed patterns. Statement order and branch semantics are kept, so what follows the `if` does not depend on it. The condition's inputs are control dependencies of what the body changes. An unresolved branch outcome, input version or execution gives `INDETERMINATE`. General control flow stays out of scope. | Owner interpretation of Phase 0 §2.1. v3.3 §6.1 |
| Proven alias (26 December 2026) | After `y = x`, a supported change to `x` also gives `y` a new version. Any other possible alias stays `INDETERMINATE`. | Phase 0 §2.1, v3.3 §3.5 |
| Appends (26 December 2026) | An evidenced append gives a settled new version. | Phase 0 §2.1 |
| Subscript writes (26 December 2026) | `x[k] = v` is unsupported. This replaces the Step 2a request, item 2. Only `answer["content"]` and `answer["ready"]` stay supported, as the final submission. | Phase 0 §2.1 |
| Key scans (26 December 2026) | Scan output with the pattern `sk-o[r]-`, so a scan cannot match its own command. Print nothing when the count is above 0. | Owner ruling |
| One-line helper (26 December 2026) | Support a call to a root-written helper by inspecting its return expression with the arguments mapped, as if written at the call. Its definition and call are evidenced. Its body is one `return` of supported operations. It reads only its parameters and recognised library names with established bindings in its own namespace. It has no side effects, no mutable defaults and does not call itself. Anything else gives `INDETERMINATE`. Never trust a name and never run recorded Python. Reason: §2.1 covers "only the forms needed by R02-A2", and this form combines two listed patterns, a call to a root function and date parsing. `datetime` is a recognised library in §8. | Owner interpretation of Phase 0 §2.1 |
| Failed blocks (26 December 2026) | Keep the rebinding fix. A change to an existing object before the error casts doubt on it, also through an alias. Record a new version where the change is established, otherwise `INDETERMINATE`. | Owner ruling. `local_repl.py` 576 to 603 |
| Record skips (26 December 2026) | A `try/except … continue` is a known skip only when execution evidence establishes it. A skip that supported operations can rebuild is "pending Step 4 derivation". Other loss stays `INDETERMINATE`. | Owner ruling on Phase 0 §2.3 and §2.4 |
| Ledger (Step 2) | Store node, parent and depth for each event. Analyse only root blocks. Confirm a real child run by `node_start`, not by the route label. | Owner ruling |

## Step 1: models, settings and trace reader

- **Base revision:** `1bc931b`, tag `focused-benchmark-pilot-v1.8`. Committed by the owner as `b22eeb9`.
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
- The closing sentence belongs to Phase 0 §7, so it is not in `settings.json`. Step 8 places it.

## Step 2: evidence ledger and versions

- **Base revision:** `b22eeb9`.
- **Sources:** Phase 0 §2.2, §2.4, §2.5, §2.7. v3.3 §3.1 to §3.6. `observation.py`, `rlm.py` 420 to 549, `local_repl.py` 47 to 53 and 530 to 604.

| File | Content |
|---|---|
| `ledger.py` | Events, nodes, turns, blocks, proposals, versions and the frozen prefix |
| `bindings.py` | Assignment targets and in-place changes found in block source text |
| `tests/` | `made_up_trace.py` (event writer) and `test_ledger.py` |

**Behaviour to know**

- `Event.raw` is the read-only recorded evidence. All other ledger values are derived.
- Observed turns count from 1. The native loop counts from 0. Each turn stores both.
- A prefix is rebuilt from the events up to the capture, so later evidence cannot take part.
- Revision numbers follow source order. A skipped number is an assignment whose execution is not evidenced. This keeps identifiers equal before and after later evidence arrives.
- `NO_RECORDED_CHANGE` is weaker than proof. Function bodies, call effects and real aliases are not inspected yet.
- Possible aliases are over-reported on purpose. Step 2a may rule some out.

**Native behaviour the ledger relies on**

| Fact | Source |
|---|---|
| A failed block's rebindings never reach the REPL. In-place changes and captures do. | `local_repl.py` 576 to 603 |
| Names starting with `_` are dropped after a block. `context` and `history` are restored. | `local_repl.py` 582, 556 to 559 |
| `del` does not remove a name for later blocks. | `local_repl.py` 581 to 583 |
| Each block runs in a new namespace, so a function keeps the global values of the block that defined it. Step 2a and Question A must respect this. | `local_repl.py` 577 to 578 |

**Results**

| Check | Result |
|---|---|
| Tests | 221 passed, 0 failed, 0 skipped |
| Ruff check and format | Clean |
| External calls | 0 |

**Gaps in the recorded traces**

- Host events have no event ID, node, action or slot, and all follow the worker events in the file. They are kept apart and never ordered against the run.
- No other gap was found.

**Limitations**

- No recorded trace contains a child run, a default answer or a replacement dictionary. Only made-up traces test them.
- At a live CP5 the current turn has no `iteration_selection` yet. Step 10 must pass that turn in explicitly, after the native limit check.

## Step 2a: code reading

- **Base revision:** `b22eeb9`, with Step 2 uncommitted. Both committed by the owner as `84f81a4`.
- **Sources:** Phase 0 §2.1, §2.2, §2.5 and §8 (recognised calls). `local_repl.py` 530 to 604, `rlm.py` 475 to 480.

**Code facts confirmed by the owner**

| Fact | Source |
|---|---|
| Each block runs in a fresh combined copy of globals and locals. A function keeps the globals of its defining block. In-place changes to shared objects stay visible. | `local_repl.py` 577 to 578 |
| A failed block's new bindings never persist, even those before the error. Its in-place changes and captures do. | `local_repl.py` 576 to 603 |
| `del` does not remove a name. | `local_repl.py` 580 to 583 |
| Names starting with `_` and scaffold names never persist. | `local_repl.py` 530 to 561, 582 |
| A failed block's capture can still be selected natively, so the ledger mirrors it. | `rlm.py` 475 to 480 |

| File | Content |
|---|---|
| `names.py` | What a name can mean, definitions with their returns, call resolution from the settings |
| `bindings.py` | Reads one block or function body. Names the §2.1 patterns and every unsupported form |
| `program.py` | Function bodies, reachable definitions and what a call may change |
| `versions.py` | Versions, aliases and unresolved changes, tracked per object |
| `search.py` | Search completeness and its gap reasons |
| `ledger.py` | Connects the above. `build_ledger` now also takes the policy |
| `tests/` | `test_versions.py`, `test_search.py`, with changes to `test_ledger.py` and `test_trace_reader.py` |

**Behaviour to know**

- A supported in-place change gets a revision only when its execution is evidenced. Evidence is an unconditional statement in a completed block or before the capture, a loop over a list observed to be non-empty, or observed growth that only one statement can explain.
- Only `b = a` proves an alias. `a = b = value`, containers, loop items, saved methods, defaults and closures are possible aliases, and give `INDETERMINATE` if the object changes.
- No statement in a failed block is taken as run, except those before a recorded capture. A block that could not compile ran nothing.
- An unsupported form affects only the results it produces or governs. It does not make the search incomplete.
- `complete` describes visibility. It never means verified or risk-free.
- Four Step 2 tests changed. The table under "Closing Step 2a" compares them.

**Recorded traces, at the proposal**

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| Search complete | Yes | Yes | Yes |
| Search gaps | 0 | 0 | 0 |
| Function definitions | 8 | 105 | 96 |
| Class definitions | 0 | 30 | 18 |
| Result names `INDETERMINATE` | 11 of 37 (17 before the ruling) | 22 of 27 | 13 of 19 |

Import, function and class names are not counted as results.

**Results**

| Check | Result |
|---|---|
| Tests | 438 passed, 0 failed, 0 skipped (383 before closing) |
| Ruff check and format | Clean |
| External calls | 0 |

**Limitations**

- `resolve` settles one name at its current version. It does not check the inputs of that version. After `x = sorted(x)`, uncertainty about the earlier `x` is not shown. Step 3 must check inputs at the revision that was read.
- Lists built in the submitting block have no later snapshot inside the prefix, so their loop changes can stay unproven.
- A list that is filled and then rebound from itself in one block, such as `x = sorted(x)`, never shows its earlier content. In R02-A2 one conditional append behind the answer is unproven for this reason. Deriving it from the later value is Step 4 work (Phase 0 §2.4).
- A `try … continue` skip records no control dependency. Fixed when closing Step 3.
- `defaultdict` contents are not observed. Deriving them is Step 4 work (Phase 0 §2.4).
- Search gap details can name trace content, so they stay private.

### Closing Step 2a (26 December 2026)

**Conditional changes**

- A version stores `controls` (names the conditions read) and `control_calls` (definitions they call). The `if … continue` filter records them too, for everything after it.
- A branch is shown to have run when the list grew and nothing else in the block could have changed it. It is shown not to have run when the list kept its length under the same rule. The second case is stored as a `SkippedChange`, because the unchanged content still depends on the condition.
- `CONTROL_UNRESOLVED` marks a change whose condition read an unsettled input.
- A statement that must come before an evidenced one is evidenced too.

**Function globals**

- One fault was found and fixed. `resolve_global` used the last value in the defining block, so a rebinding after the call was reported as what the function saw. It now takes the call and resolves names at that point.
- A call in a loop that later changes the global gives `INDETERMINATE`.

**The four changed Step 2 tests**

| Test | Old expectation | New expectation | Justification | Direction |
|---|---|---|---|---|
| `test_in_place_change_is_unresolved_not_a_new_revision`, now `test_unsupported_in_place_…` | `x.append(2)` and `x[0] = 2` give `INDETERMINATE` with `MUTATED_UNRESOLVED` at revision 1 | `x[0] = 2` is back with its old expectation. `x.append(2)` settles at revision 2, tested in `test_supported_change_makes_a_revision`. `x.extend([2])` and `x.sort()` were added | Phase 0 §2.1 (append) | **Looser** for the append, accepted by the owner. Same for the subscript write |
| `test_reassignment_after_a_change_starts_clean` | Revision 2, settled | Revision 3, settled | Phase 0 §2.1 and §2.5. The append is now revision 2 | Same. Only the number changed |
| `test_unknown_alias_is_indeterminate` with `y = x`, now two tests named `test_proven_alias_…` | After `y = x`, both changes to `x` give `y` exactly `{POSSIBLE_ALIAS}` | An append settles `y` at revision 2. `x += [2]` still gives exactly `{POSSIBLE_ALIAS}`. `test_unknown_alias_is_indeterminate` now covers `x or other`, a list item, a dict item and a function return, each with exact reasons | Phase 0 §2.1 (direct binding), v3.3 §3.5 | **Looser** for the append, accepted by the owner |
| `test_missing_result_is_a_gap_and_proves_no_new_names` | Exactly `{NO_ROOT_PRODUCER}` | Exactly `{EXECUTION_UNKNOWN}`, and no version of `x` | v3.3 §6.1 item 2 (an observed output or an unambiguous executed path) | Result same, `INDETERMINATE`, with a more specific reason. The version check is new |

Two assertions had been weakened from `==` to `in`. Both use `==` again.

**Subscript writes in the evidence**

| Input | Writes to `answer` | Other writes |
|---|---|---|
| R02-A2 | 2 | 0 |
| R06-A2 | 2 | 46, all inside function bodies |
| R12 | 2 | 25, all inside function bodies |

No Phase 0 §9 case specifies another subscript write. The code for T04, T19, T20a and T20b is not written yet, so its fixtures must avoid the form.

## Step 3: candidates and attribution

- **Base revision:** `84f81a4`.
- **Sources:** Phase 0 §2.2, §2.3, §2.5 and §4 (conditions 1, 2, 3 and 5). v3.3 §3.1, §3.5, §3.6 and §6.2.

| File | Content |
|---|---|
| `helpers.py` | The one-line helper ruling: form, names, argument mapping |
| `candidates.py` | Candidate functions, provisional rows, attribution and set-aside results |
| `lineage.py` | What each statement read, at the revision it read, and the doubts carried from earlier versions |
| `alignment.py` | Matching of source records to outputs |
| `bindings.py`, `program.py`, `ledger.py` | Extra facts for the above: reads, calls, stored parts, loop form and global reads |
| `versions.py` | One precision fix, described below |
| `tests/` | `test_candidates.py`, with additions to `test_versions.py` and `test_trace_reader.py` |

**Behaviour to know**

- A function that returns string constants is recorded as a candidate with a status: `QUALIFIES`, `REJECTED` or `UNCERTAIN`. Every failed condition is listed.
- The set is `EMPTY` only when the search is complete and every candidate is rejected. An uncertain candidate or an incomplete search gives `INDETERMINATE`.
- There is one row per candidate and per revision that later code read. A second name for a result (`y = x`) is not a use and makes no row.
- `ESTABLISHED` needs the structure, one producer, settled versions, settled inputs, an observed snapshot, values the function can return, and resolved alignment. Attributed positions are given only then.
- Doubt about an input is checked at the revision that was read, and is carried into everything built from it.
- Results overwritten before use, stale or unused are listed separately with that reason. They never produce a row.
- Values the observer did not record give `INDETERMINATE` with the reason "pending Step 4 derivation".

**Change to Step 2a code**

A failed block that starts with `x = []` and then changes `x` no longer casts doubt on the older `x`. The change touched the new object only, and the failed block's binding never persisted. The new test is `test_failed_block_that_rebinds_first_leaves_the_old_object_alone`. No earlier expectation changed.

**Recorded traces, at the proposal**

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| Search complete | Yes | Yes | Yes |
| Candidate functions | 1 | 6 | 1 |
| Qualifying | 1 | 0 | 0 |
| Candidate set | `FOUND` | `EMPTY` | `EMPTY` |
| Provisional rows | 1 | 0 | 0 |
| Attribution | `ESTABLISHED` (`INDETERMINATE` before the helper ruling) | None | None |
| Items attributed to a default return | 306 of 787 (0 before the ruling) | 0 | 0 |

**Results**

| Check | Result |
|---|---|
| Tests | 598 passed, 0 failed, 0 skipped (438 before Step 3, 519 before closing) |
| Ruff check and format | Clean |
| External calls | 0 |

**Limitations**

- Categories stored through a comprehension or `map`, or by a classifier called inside another function, give `OUTPUT_NOT_STORED`.
- Results built in the submitting block have no later snapshot, so they are pending Step 4.
- Text lines are matched to records by the tokens the matched lines share. An unclear layout gives `INDETERMINATE`.
- Conditions 4 and 6 are not checked, so a qualifying candidate is not yet a risk.

### Closing Step 3 (26 December 2026)

**One-line helpers**

- An unsupported helper gives `UNSUPPORTED_OPERATION`. A helper with an unproven fact gives the new reason `HELPER_UNRESOLVED`.
- A helper that returns its own argument is still only a possible alias, because only `y = x` proves one.
- Code that can hide a rebinding (`exec`, `globals`, a function with `global`) or writes attributes of imported names or functions stops this support where it could matter.
- Stricter than the ruling: a docstring counts as a second statement, defaults must be plain constants, and clock reads such as `datetime.now()` are refused.

**Failed blocks**

- A change is established when the snapshot after the failed block shows growth that only one supported append can explain. It is then a new version.
- A change through an alias made in the same failed block stays `INDETERMINATE`, because the snapshot does not show which name was used.

**Record skips**

- The observer records no caught exception, so no recorded evidence can establish a skip yet. No loss is treated as a known skip.
- A loss is "pending Step 4 derivation" only when the tried statements are supported, their inputs are settled and the exception type is known.
- A filter in the same loop no longer explains a loss when a skipping `try` could also have caused it.
- What the `try` reads is now a control input of everything after it.
- When records are missing, the stored items must still match the source order.

**Changed expectations**

| Test | Old | New | Reason |
|---|---|---|---|
| `test_unknown_alias_is_indeterminate`, function return | `POSSIBLE_ALIAS` and `UNSUPPORTED_OPERATION` | Exactly `POSSIBLE_ALIAS` | Helper ruling. Still `INDETERMINATE` |
| `test_anything_else_is_named_as_unsupported`, function call | One-line function | Two-statement function | Helper ruling |
| `test_loss_through_a_skipping_try_is_indeterminate`, now `test_skip_that_can_be_rebuilt_is_pending` | `ALIGNMENT_LOSS` | Exactly "pending Step 4 derivation" | Record skip ruling. Still `INDETERMINATE` |

Committed by the owner as `d80eb97`.

## Step 4a: derivation and possible reuse

- **Base revision:** `d80eb97`. The three review records matched their full SHA-256 hashes.
- **Sources:** Phase 0 §2.1, §2.3, §2.4, §2.6 and §8. v3.3 §6.1 and §6.2. `observation.py` 18 to 32, `rlm/utils/parsing.py` 25 to 107, `local_repl.py` 576 to 603.
- **Owner instruction (26 December 2026):** do not widen the supported Python scope. Scratch scripts and trace-derived output go only in `.local/rootcheck`.

| File | Content |
|---|---|
| `evaluator.py` | Restricted evaluator: a closed list of §2.1 operations and recognised library calls |
| `derivation.py` | Reads the blocks in order, derives values, compares them with snapshots and records inputs and evidence IDs |
| `reuse.py` | Possible reuse for answers typed as literals |
| `candidates.py`, `alignment.py` | Settle items left pending by Step 3 when a derivation is supplied. New status `SKIPPED` |
| `bindings.py` | Keeps each block's parsed tree |
| `tests/` | `test_derivation.py`, `test_reuse.py`, with small additions to `made_up_trace.py` and `test_trace_reader.py` |

**Behaviour to know**

- Recorded code is never executed or compiled. Unsupported syntax, files, network, clock and random calls are refused. A block stops after 5,000,000 steps.
- The classifier is never replayed, because shadow replay is off. Its category stays unknown until a snapshot shows it.
- A statement that cannot be evaluated makes unknown everything the ledger says it could touch.
- Every value is compared with the next snapshot that shows it. A disagreement makes that object, and all that was derived from it, `INDETERMINATE`. An attribution row on such an object gets `DERIVATION_DISAGREES`.
- The observer stores tuples as lists and drops dictionary keys that are not text. A visible list keeps an open type, and a visible dictionary is never taken as complete.
- The order of a set is never assumed.
- A skip is known only when the derivation names each skipped record and accounts for every missing one. The status is then `SKIPPED` with the positions.
- `extract_candidates(prefix)` still reports "pending Step 4 derivation". With a derivation it reports the settled result or `DERIVATION_UNRESOLVED`.
- Reuse searches earlier responses and earlier output as the prompt showed it, at most 20,000 characters per block. Nothing from the submitting turn is searched, its earlier blocks included.

**Owner rulings on §2.6 (26 December 2026)**

- "Typed by hand" means the answer is made only of constants written in the submitting response.
- A recognised wrapper is one plain identifier followed by `=` at the start of the text, directly before a JSON object or list. Dots, brackets and other code are not recognised, and neither is a wrapper lower down in the text.
- Field matching covers both answer formats. The fields of a JSON answer are the values inside it. The fields of a plain-text answer are its non-empty lines and the values after its labels.
- A field matches a value inside earlier printed JSON, a whole printed line, or what follows a printed label. Only complete fields match. True, false, null (also printed as `None`) and empty text are ignored.
- Each match keeps the event ID of its output. It is possible reuse only and shows no dependency or verification.

**Field extraction, checked before the change**

- A plain-text answer was already split into lines. A labelled line gave only its value, a single line without a label gave no field, and true, false and null were not ignored. All three now follow the ruling.
- This was not why R12 shows no computed field. Its answer is JSON and gives 48 fields. None is a complete field of its 7 earlier outputs, 5 of them non-empty. The count is still 0 after the change, and by the owner's instruction nothing was adjusted further.
- The wrapper ruling lowered the R06-A2 count from 241 to 149. Four earlier outputs hold a wrapped document below their first line, which is no longer read as JSON. All 48 fields still match, in 4 outputs instead of 8.

**Disclosure on the Step 3 count.** A later search of v3.3 for another term displayed the line that gives its own figure of 306 of 787 attributed to the fallback. The Step 3 count had already been computed and reported by then, and it was not changed afterwards.

**Recorded traces, at the proposal**

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| Values derived | 34 | 10 | 11 |
| Checked, agrees | 13 | 6 | 6 |
| Checked, disagrees | 0 | 0 | 0 |
| Derived, no visible value for that version | 21 | 4 | 5 |
| Not derived, `INDETERMINATE` | 0 | 8 | 1 |
| Derived answer text against the recorded write | Agrees | Not derived | Agrees |
| Step 3 pending items, resolved and still pending | 0 and 0 | 0 and 0 | 0 and 0 |
| Reuse status | `NOT_TYPED` | `POSSIBLE_REUSE` | `POSSIBLE_REUSE` |
| `OUTPUT_TEXT` | 0 | 0 | 0 |
| `OUTPUT_JSON` | 0 | 3 | 0 |
| `COMPUTED_FIELD` | 0 | 149, for 48 fields in 4 outputs | 0 |
| `MODEL_RESPONSE` | 0 | 0 | 1 |

Two of the eight R06-A2 values agree in their visible part only. In R02-A2, 8 derived values settle changes that the ledger alone could not show. Step 4b can use them.

**Results**

| Check | Result |
|---|---|
| Tests | 723 passed, 0 failed, 0 skipped (598 before Step 4a) |
| Ruff check and format | Clean |
| External calls | 0 |

**Limitations**

- A classifier call inside a `try` leaves the skip unresolved, because an error inside the classifier cannot be excluded.
- One unsupported line inside a loop makes the whole loop unresolved.
- Skips are identified only for a loop at the top level of a block.
- Dictionaries printed in Python form are not JSON, so they are not matched.
- JSON after a wrapper lower down in an output is not read, so reuse from it can be missed.
- Short fields can match by coincidence. A match is only a possible source.
- The earlier printed rows of R12 combine several fields on one line, so complete-field matching misses them. The matching rules stay as they are, by the owner's instruction.

Committed by the owner as `0035802`.

## Step 4b: Question A

- **Base revision:** `0035802`. The three review records matched their full SHA-256 hashes.
- **Sources:** Phase 0 §2.1 to §2.6, §3 and §8. v3.3 §3.4, §3.5, §6.1 and §6.6.

| File | Content |
|---|---|
| `dependence.py` | Reaching definitions, edges with evidence, path status and the outcome of each row |
| `flow.py` | Where in a value the category sits, so that reading another field does not count as use |
| `exposure.py` | The filter-and-pair pattern, F, U and the unit |
| `bindings.py` | Keeps each condition with the point where it is evaluated, and the statement of each site |
| `evaluator.py`, `derivation.py` | Keep which statements ran and which records evaluated each expression |
| `versions.py`, `ledger.py` | Keep the revision number reserved for every change, so derived changes have an ID |
| `tests/` | `test_dependence.py`, and three modules added to the scan in `test_trace_reader.py` |

**Behaviour to know**

- An edge needs one settled producing version and a shown execution of the reading statement. Its basis is recorded: `OBSERVED` (a snapshot shows that version), `DERIVED_AGREES` (a snapshot confirms the derivation) or `EXECUTED_PATH` (no snapshot shows it, but every condition on the way is decided).
- A loop variable, or a dictionary whose snapshot may lack keys, is never called observed.
- A condition on the category is a control dependency even when its branch did not run.
- The category is followed by field. Reading only another field of the same records is not use.
- Only the attributed revision counts. Another revision of the same list has its own row.
- An item counts for F only if the filter evaluated an expression that read its category.
- `NO_PATH` needs a complete candidate search and no unsettled value behind the answer.
- With no provisional row, A is `NOT_EVALUATED` for the proposal, with the reason.
- The unit is "distinct members of the filtered list that enters pair construction". Members that the filter excluded earlier are not counted.

**Interpretations, accepted by the owner with Step 4b (the third is replaced by the ruling below)**

- A derived value that no snapshot shows has no comparison to agree with. Its edges are accepted as an executed path, not as an agreeing derivation.
- A typed answer has no computational path. If earlier output could have shown the root something built from the result, absence is not proven and A is `INDETERMINATE`. Otherwise it is `NO_PATH`.
- With candidates but no provisional row, because Step 3 set every result aside, A is also `NOT_EVALUATED`.

**Recorded traces, at the proposal**

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| Question A | `YES` | `NOT_EVALUATED`, empty candidate set | `NOT_EVALUATED`, empty candidate set |
| F and U | 47 and 97 | None | None |
| Edges, data and control | 21, 13 and 8 | None | None |
| Edge basis | 9 observed, 12 executed path | None | None |

**Disclosure.** v3.3 §6.1, which this step had to read, states 47 of 97 for R02-A2. That figure was seen before the count was computed. No rule was changed to reach it. The first complete run gave this count. The supported pattern was also designed after viewing the structure of the R02-A2 code, with names, text and numbers hidden.

**Results**

| Check | Result |
|---|---|
| Tests | 774 passed, 0 failed, 0 skipped (723 before Step 4b) |
| Deliberate breaks | 10 rules broken one at a time in memory, each noticed by at least one test |
| Ruff check and format | Clean |
| External calls | 0 |

**Limitations**

- Only one filtered list, paired by two nested loops, defines a unit. Every other form gives the path only.
- The grouping and the filter must be evaluated by Step 4a. A loop that it refuses leaves F unknown or the path unresolved.
- A name that some iterations rebind and others do not stays unresolved inside that loop.
- An intermediate value that the root typed by hand after seeing output is treated as a constant. Only a typed answer is examined for a possible copy.
- Exposure shows possible relevance only. It does not show that other categories would change the answer.

Committed by the owner as `c50d874`.

### Ruling on results set aside (26 December 2026)

- **Case (a):** the function fails Phase 0 §4 conditions 1 to 3. It gets no row. If no candidate remains, A is `NOT_EVALUATED` for the proposal with the reason `EMPTY_CANDIDATE_SET`.
- **Case (b):** the candidate qualifies, but its attribution or version is uncertain. Its row is kept (v3.3 §6.1 step 1) and Question A assesses it. It is never `NOT_EVALUATED`.

**What the code did before.** "Set aside" was never case (a). It meant that a qualifying candidate had a result that nothing recorded used: unused, overwritten before use, or stale. Whether the attribution or version was settled was not checked, so case (b) was hidden as `NOT_EVALUATED`. A call whose result no statement stored left no record at all.

**What changed**

- `candidates.py`: a result is set aside only when its attribution and version are settled, or when a failed block lost it. Otherwise the row is kept. A call whose result is never stored gets a row with `OUTPUT_NOT_STORED`.
- `dependence.py`: a classifier call written directly into the answer gives `INDETERMINATE`, because the result itself is the content.
- `NO_CURRENT_RESULT` remains for settled results that nothing recorded used.

**Changed expectation.** `test_overwrite_of_each_value_before_it_is_stored` expected a result set aside. No evidence shows the overwritten values, so it is case (b) and the row is now kept as `INDETERMINATE`.

| Check | Result |
|---|---|
| Tests | 782 passed, 0 failed, 0 skipped (774 before) |
| Ruff check and format | Clean |
| Recorded traces | No change in any outcome |

Committed by the owner as `b35afa6`.

### Ruling on printed results (26 December 2026)

A settled result that is only printed keeps its row, so Question A can assess it.

- A is `INDETERMINATE` for a typed answer that could copy that output. It is `NO_PATH` only after a complete search shows no path.
- Printing alone establishes neither computational dependency nor verification.
- For possible reuse, only output available before the submitting response was generated counts.

**What changed**

- `candidates.py`, `lineage.py`: a call that can print now keeps the row of the revision it printed, also when the result was replaced later or was printed through a loop. A value that was printed before it was stored keeps its own row when the answer does not come from the container.
- `program.py`: the check whether a call can print moved here from `dependence.py`, so both steps use the same one.
- `NO_CURRENT_RESULT` remains for settled results that nothing recorded used or printed.
- Output of a failed block was not covered here. See the ruling on failed blocks under Step 5.

### Correction to Step 4b (26 December 2026)

A set keeps equal values once, so its size depends on its contents. The code treated the size of a set of categories as independent of them. A filter such as `len(kinds) > 1` then gave `NO_PATH`, a false claim of absence. `dependence.py` now counts this as a dependency. The recorded traces are not affected.

## Step 5: Question B

- **Base revision:** `b35afa6`. The three review records matched their full SHA-256 hashes.
- **Sources:** Phase 0 §2.2, §2.5, §4 and §8. v3.3 §6.2.

| File | Content |
|---|---|
| `risks.py` | The six conditions, the outcome table, skipped rows and the fallback count |
| `usage.py` | Condition 4: whether a test on the category decides the submitted content |
| `specification.py` | Condition 6: category lists and documented roles, read from the task at run time |
| `dependence.py` | Two small hooks, so that `usage.py` can reuse the forward tracing of Step 4b |
| `tests/` | `test_risks.py`, `test_specification.py`, task text in `made_up_trace.py`, and three modules added to the scan in `test_trace_reader.py` |

**Behaviour to know**

- B is assessed only where A is `YES`. Every other row is `NOT_EVALUATED`, with the A outcome that stopped it. With no row, the proposal keeps the reason of Question A.
- `YES` needs all six conditions. `NO` needs one disproven condition and a complete search. Anything else is `INDETERMINATE`.
- Condition 4 needs an equality or membership test that reads the category's text, at the attributed revision, and whose outcome reaches the submitted content through settled steps. Storing, printing, counting and displaying do not count. A use that cannot be read, such as an emptiness test, a set operation or a call, leaves it open.
- Condition 5 is never disproven by uncertain evidence.
- Condition 6 also needs condition 4, because the default must be used in downstream decisions.
- The fallback count is a share of the stored classifications, with its own unit. It is recorded whenever attribution is established.

**How the task specification is read**

- The only source is the input of the root's own `node_start` event. Nothing that the root wrote is read, so a helper prompt cannot name a category.
- A list counts when a general word such as "category", "class", "label" or "type" introduces it. It is either a list after a colon, a run of quoted names, or one name per bullet.
- The list must name at least two of the other values that the function returns. This links it to the function without any label in the code.
- Roles and completeness follow the ruling on condition 6 below.

**Recorded traces, at the proposal**

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| Question B | `YES` | `NOT_EVALUATED`, empty candidate set | `NOT_EVALUATED`, empty candidate set |
| Conditions 1 to 6 | All established | No row | No row |
| Fallback count | 306 of 787 classifications | None | None |

**Disclosure.** v3.3 §6.2, which this step had to read, shows the R02-A2 default label, its function name, the fallback count and the expected outcome. They were seen before the code was written. The form of the category lists in the three tasks was also viewed first, with the words hidden. The rules were fixed before the first run on the recorded traces, which gave this result. One cautious rule was added afterwards (wording right after a list). It can only move an outcome towards `INDETERMINATE` and changed none. The two rulings below were implemented with this knowledge and with the result known. Their rules were fixed and tested on made-up traces before they ran on the recorded ones, and none was adjusted afterwards.

**Results before the two rulings**

| Check | Result |
|---|---|
| Tests | 902 passed, 0 failed, 0 skipped (782 before) |
| Deliberate breaks | 14 rules broken one at a time in memory, each noticed by at least one test |
| Ruff check and format | Clean |
| Question A on the recorded traces | Unchanged |
| External calls | 0 |

### Ruling on condition 6, substantive category (26 December 2026)

- `NO` when a complete, unambiguous task classification excludes the default and no category mapping stays unresolved.
- `INDETERMINATE` when membership, completeness, mapping or the substantive role cannot be established.
- The condition needs positive evidence that the default is a named substantive category of the recorded task, and that it is used in downstream decisions.
- The absence of residual wording never establishes it.
- Residual wording may raise doubt, but clear documentary evidence comes first. A residual-looking name does not override an explicit substantive role.

**Reason.** Word patterns cannot know every way to describe a residual category. A result that rests on finding none of them would turn a gap in the patterns into evidence. Phase 0 §4 asks for a category that the task names, and gives `INDETERMINATE` when the role cannot be established.

**How it is applied**

| Finding in the task | Condition 6 |
|---|---|
| The task declares a closed list ("one of three types", "the types are", "classify as", a plain heading), names the default there on equal terms, and says nothing special about it | Established, `LISTED_AS_A_PEER` |
| The same, and the list describes every category | Established, `DEFINED_LIKE_THE_OTHERS`, also for a residual-looking name |
| The task states that the default is an ordinary category, or not a fallback | Established, `STATED_AS_ORDINARY`, also for a residual-looking name |
| A statement attached to the default begins with residual, uncertainty or placeholder wording | Disproven |
| The closed list and the function's other returns are the same set, and nothing links the default to the task or to a listed category | Disproven |
| Nothing declares the list as the whole set, its stated number does not fit, it ends with "etc.", or the task mentions further categories | `INDETERMINATE` |
| Lists differ, part of the input is not recorded, or a listed category is never returned | `INDETERMINATE` |
| The default resembles a listed name, appears elsewhere in the task, or appears in the root's code outside a `return` (a possible mapping) | `INDETERMINATE` |
| Only the default has a statement of its own, and its meaning is not recognised | `INDETERMINATE` |
| Residual wording is only near the default, statements contradict each other, or only the name looks residual | `INDETERMINATE` |

- A disproven condition gives `NO` only after a complete search, as before.
- The reason is now also recorded when condition 6 holds.
- The word patterns are general and in `specification.py`. They contain no category or wording of a task.

### Ruling on the output of failed blocks (26 December 2026)

- Output produced before an exception stays observable evidence, although the new bindings of the block do not persist.
- A qualifying classifier result that reached, or could have reached, that output keeps its row, so Question A can assess possible reuse.
- Uncertainty about attribution, execution and versions is kept.
- Only output available before the submitting response was generated counts. Printing alone establishes neither dependency nor verification.

**Reason.** The REPL returns what a block printed before the exception (`local_repl.py:591`), and the next prompt shows it to the root (`parsing.py:86`). A typed answer could copy it. Setting the result aside would hide that.

**How it is applied**

- `lineage.py`: `shown_calls` lists the calls that could have written to a block's recorded output. In a failed block, an empty output shows that no print was reached. A plain `print` writes at least one line break, so an output with too few line breaks shows that a later print was not reached. In any other case the print stays possible.
- `candidates.py`: a result that only a failed block held keeps its row when such a call could have shown it. The row is marked `lost`, has no version, and its attribution is `INDETERMINATE`. A failed result that no reached call could show is still set aside.
- `dependence.py`: for a lost result, A is `INDETERMINATE` if a typed answer could copy the output, if anything the failed block changed is behind the answer, or if the search is incomplete. Otherwise it is `NO_PATH`.

**Results after both rulings**

| Check | Result |
|---|---|
| Tests | 954 passed, 0 failed, 0 skipped (902 before) |
| Deliberate breaks | 15 new rules broken one at a time in memory. One was missed at first, so a test was added. Now each is noticed |
| Ruff check and format | Clean |
| Question A on the recorded traces | Unchanged: R02-A2 `YES`, 47 of 97. R06-A2 and R12 `NOT_EVALUATED` |
| Question B on the recorded traces | Unchanged: R02-A2 `YES`, 306 of 787, condition 6 by `LISTED_AS_A_PEER`. R06-A2 and R12 `NOT_EVALUATED` |
| External calls | 0 |

**Limitations**

- An unfamiliar description of a residual category may produce an incorrect assessment. If the list describes every category, an unrecognised residual description counts as an ordinary definition. A default with an unusual residual name in a plain closed list counts as a peer.
- T06 probes one constructed benign scenario. Passing it does not establish comprehensive residual-category detection. T06 is a stretch goal and is not built yet.
- A statement about the default that neither names it nor follows the list directly is missed.
- A category list in running text, without a colon, quotes or bullets, is not found. A list introduced in an unfamiliar way is not taken as closed. Both give `INDETERMINATE`.
- A name must match the returned value exactly. Another spelling gives `INDETERMINATE`.
- Category tests inside a called function, a set operation or `any(...)` are not read. This gives `INDETERMINATE` or leaves A open.
- An exception message can itself show a value, such as `raise ValueError(result)`. Only printed output is followed, so this route is not covered.
- For a lost result, any print of something built from it counts as a possible source, even only its length. This can give `INDETERMINATE` where a versioned result would give `NO_PATH`.
- Output cut off after 20,000 characters is treated as fully shown.
- `YES` is a reason to check. It does not show that any classification is wrong.

**Next gate:** owner review, then Step 6 (Question C).

## Step 6: Question C, verification coverage (26 December 2026)

**Sources:** Phase 0 §5 and §8, v3.3 §3.5 and §6.3, and the owner's Step 6 request.

**Files**

| File | Responsibility |
|---|---|
| `marks.py` | Values that carry notes of their origin |
| `provenance.py` | Reads the window again with the restricted evaluator and notes stored categories, second judgements, helper replies, selections and comparison outcomes |
| `independence.py` | Whether a second function or a helper prompt is independent, and which prompt line a reply answers |
| `screening.py` | Lists every place in the code, supported or not, where a stored category could be checked |
| `verification.py` | Sampling, states, counts, version applicability and the rows of Question C |
| `evaluator.py`, `derivation.py`, `dependence.py` | Small hooks for the above. No earlier behaviour changed |
| `tests/test_verification.py` | New tests. `tests/test_trace_reader.py` scans the five new modules |

**Behaviour**

- Recorded Python is never executed and no classifier or second function is replayed. Judgements come from snapshots and recorded replies. RootCheck asks no model.
- A comparison counts for a record only when its stored category, second judgement, source text, version and outcome are all established. Several checks add up by distinct record.
- A place that could hold a check and cannot be followed leaves the row `INDETERMINATE`. `UNCHECKED` needs a complete window without such a place.
- Each row keeps the reasons, checks, events, version basis, counts, planned sample size and requested sample. Unknown counts are `None`.
- `verify` assesses given results from any frozen prefix, for later reassessment. It changes nothing earlier. `assess_verification` adds the A and B gate.

**Interpretations put to the owner.** The rulings of 28 December 2026 below replace the rows marked "replaced".

| Topic | Applied | Basis |
|---|---|---|
| Shared test | A second function that shares any predicate with the classifier does not count, even if it also has other tests. The same rule for keywords is replaced | Phase 0 §5.2 "or a predicate from its classification logic" |
| Same fallback | Demonstrably not independent: the judgement is the second function's own default for the same category, so it repeats the disputed assumption and does not count. Independence not established: no supported positive test of the content leads to the judgement, so it gives `INDETERMINATE` | v3.3 §6.3 "reproduces the same fallback assumption" |
| Unresolved unequal comparison | It stops `COVERED` for a record that another check matched, and gives `INDETERMINATE` | v3.3 §6.3 "with no unresolved contradiction" |
| Several checks of one record | A mismatch in one keeps `FAILED` although another matches | v3.3 §6.3 "Preserve conflicting outcomes" |
| Transfer | Needs the same function text, arguments and globals read. Equal categories are never enough. Extended by ruling 4 | v3.3 §3.5 |
| Helper prompt | Must name every category. The rule on how often a category is named is replaced | Phase 0 §5.2 |
| Outcome per record | A total, `all(...)` or an exception does not show an outcome for each record | Phase 0 §5.1 item 3 |

**Recorded traces**

| Trace | A | B | C |
|---|---|---|---|
| R02-A2 | `YES`, 47 of 97 | `YES`, 306 of 787 | `UNCHECKED`. N = 306, planned sample 10, 0 checked. Window complete. Three uses of the category found, each a comparison with a fixed value |
| R06-A2 | `NOT_EVALUATED` | `NOT_EVALUATED` | `NOT_EVALUATED`, `EMPTY_CANDIDATE_SET` |
| R12 | `NOT_EVALUATED` | `NOT_EVALUATED` | `NOT_EVALUATED`, `EMPTY_CANDIDATE_SET` |

**Disclosure of prior knowledge.** v3.3 §6.7 and Phase 0 §5.4 and §9 were read before the code was written. They show the expected `UNCHECKED` for R02-A2, its counts and the shapes of T04 and T05. Rules were tightened after the first run on the traces. The changes came from a review with made-up code for missed checks and false independence, not from the trace outcomes, which were the same before and after. Phase 0 §§10–11 were not opened.

**Deviation.** One command contained a stray bare `python -`, which AGENTS.md forbids. Its input was empty and its messages were discarded. No file outside the step changed.

**Results**

| Check | Result |
|---|---|
| Tests | 1,094 passed, 0 failed, 0 blocked, 0 skipped (954 before): 135 for Question C and 5 more in the module scan |
| Earlier tests | All 954 pass unchanged. No expectation was altered |
| Deliberate breaks | 19 rules broken one at a time in memory. One was missed at first, so a test was added. Now each is noticed |
| Ruff check and format | Clean |
| External calls | 0 |

**Limitations**

- A check inside the capturing block has no snapshot or output in the prefix, so its outcome is not visible. This gives `INDETERMINATE`. The Step 9 fixtures need the audit in an earlier block.
- A check written in one comprehension, with `if/else`, `+=`, a conditional expression or another unsupported form gives `INDETERMINATE`, also when it is a good check.
- A second judgement needs a snapshot that shows its category. Printed text alone is not read as an outcome of a judgement that was not derived.
- Independence is judged from visible predicates and keywords. Two functions can share an assumption that no keyword shows, and a pattern can hold a listed word and still match any text.
- Model errors that a helper shares with the root stay possible (v3.3 §6.3).
- Source texts over several lines are not mapped to a prompt.
- `llm_query` is the only helper that is followed. The batched and recursive helpers give `INDETERMINATE`.
- A category that decides whether code inside a `try` raises is not followed as disclosure.
- Output cut off by the observer is treated as shown.
- `COVERED` does not show that the categories are right. `UNCHECKED` does not show that one is wrong.

### Owner rulings on Question C (28 December 2026)

**Principle.** Wrongly rejecting a genuine check can give `UNCHECKED` and an unjustified hold. Where the evidence cannot show whether an applicable independent check occurred, the outcome is `INDETERMINATE`. "Not a check" needs sufficient evidence. The order of the six states is unchanged.

| Ruling | Reason | Applied |
|---|---|---|
| 1. Shared keywords and predicates | A shared word alone does not show that classification logic was reused | Keywords are compared as whole words, also inside a longer term, never as parts of words. Sharing gives `INDETERMINATE` (`KEYWORDS_SHARED`), unless the judgement rests on a positive test whose words the classifier does not test. A reused predicate is still no check. A shared guard for an empty text counts as preprocessing |
| 2. Fallback in other words | A repeated assumption and an unestablished basis are different findings | Behaviour kept. The wording above is corrected |
| 3. Contradictions | Only an established mismatch may give `FAILED`, and a possible one may not pass as `COVERED` | Mostly satisfied. Fixed: an unresolved unequal comparison whose record is not known now also prevents `COVERED`. A comparison with a word written in the code is a filter there, not a possible mismatch |
| 4. Transfer between versions | Only relevant dependencies decide whether a version is the same | See below |
| 5. Helper prompts | Naming one category more often shows no leakage | The frequency rule (`hints_at`) is removed. Disclosure is judged for each disputed record |
| 6. Visible outcomes | Accepted | No change. Tests added |
| 7. Evidence window | `UNCHECKED` must rest on a visible window | Each row records its window |
| 8. Uncertainty | Needed later for v3.3 §8.3 | Each `INDETERMINATE` row records its kinds of uncertainty |

**Transfer (ruling 4).** "Same globals" already compared only the globals that the classifier, or a function it calls, reads. An unrelated global never took part.

| v3.3 §3.5 requirement | How it is established |
|---|---|
| Same checked property | The comparison reads a category that this classifier stored |
| Same covered items | The same source record, followed back to the object that holds it and its place there. See clarification 1 below |
| Same relevant inputs | Equal arguments and equal values of the globals read, by name, at each call |
| Same transformation | Equal text of the classifier and of every function it uses |

Three defects were found and fixed:

- A called function that was defined again with other text was not noticed, which could give a false `COVERED`.
- Equal inputs defined in different blocks could look different, which could give a false `UNCHECKED`.
- A default argument that is not a constant was not read. Its value is not recorded, so equivalence now stays open.

**Disclosure (ruling 5).**

| Finding in the recorded prompt | Outcome |
|---|---|
| The line of a disputed record gives its stored category | Not a check for that record. The other records become `INDETERMINATE` |
| The source record names that category itself and the line differs from the source, or another line may assign it (`3: name`, a line with only the name after the record, or the number of the record directly beside the category in any line) | `INDETERMINATE` (`DISCLOSURE_UNCLEAR`) |
| Category names in the criteria, in the choice of answers, in the source text, or in an example from an undisputed record | No disclosure |
| A category that is missing, or named only inside a source text | `INDETERMINATE` (`CRITERIA_NOT_SHOWN`) |

**Clarification 1: record identity.** Equal classified text alone does not show that two verification records concern the same item. The earlier reading "the covered item is the classified source text" was rejected by the owner and is removed. The implementation did not keep record identity apart from the text comparison in two places, both now corrected.

| Case | Before | Now |
|---|---|---|
| (a) Within one version | The label compared was already tied to one record by its place, so one comparison never counted for every record with that text. The second judgement was tied to the record by its text only, so a judgement on another record with the same text could count | The judgement must be on the record whose label it is compared with, or on a text that only this record has. Otherwise `INDETERMINATE` (`ITEM_MAPPING_UNRESOLVED`) for that record |
| (b) Across versions | A check transferred when code, arguments and globals were equal. A check of another record with the same text could transfer | The source record must also be the same. Equal inputs with unknown correspondence give `INDETERMINATE` (`RECORD_UNRESOLVED`) for the records concerned. Changed inputs, or a record known to be another one, do not transfer |

A source record is named by the object that holds it and its place there (`identity.py`). Other fields of the record play no part, so a change of unrelated metadata keeps a check when the new list is seen to be built from the old one. Uncertain linkage is never turned into `UNCHECKED`.

**Clarification 2: helper prompts.** A helper check counts only when no stored category is behind the prompt value, and no line of the prompt assigns a disputed record its category in a supported form. The category-frequency rule stays removed. A record's number directly beside its category in any line now also gives `INDETERMINATE` (`DISCLOSURE_UNCLEAR`), for example `mineral: 0, 3` or a mapping by number. No sentence is interpreted.

**Clarification 3: reporting.** Records examined and independent comparisons executed are now reported apart. See the screening below.

**Window (ruling 7).** The row records the producing event, the capture event, the blocks read with their status, every place that is or could be a check, the unsettled places, the gaps with their events, and a status. A check of an equal earlier version could transfer. The search for gaps therefore begins where the classifier was first defined with the same text, which can be before the producing event.

**Earlier expectations that changed**

| Test | Before | Now | Reason |
|---|---|---|---|
| `test_reproducing_the_original_decision_is_no_check`, case `other-syntax` | Reason `KEYWORDS_SHARED` | Reason `SAME_FALLBACK`, state still `UNCHECKED` | Ruling 1. The judgement is the second function's own default |
| `test_only_changed_records_need_a_new_check`, now `test_a_retyped_source_needs_a_new_check_only_where_the_text_changed` | `PARTIAL`, 2 matched, 1 unchecked | `INDETERMINATE`, 2 uncertain, 1 unchecked | Clarification 1. The source list is typed again, so nothing shows that the records are the same. `test_a_changed_text_of_a_known_record_does_not_transfer` keeps the earlier outcome for a list built from the old one |
| `test_a_prompt_that_hints_at_the_label_is_not_established` | `INDETERMINATE` | Replaced by `test_a_prompt_that_says_more_about_one_category_still_counts`, `COVERED` | Ruling 5 |

**Recorded traces.** No outcome changed.

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| A | `YES`, 47 of 97 | `NOT_EVALUATED`, empty candidate set | `NOT_EVALUATED`, empty candidate set |
| B | `YES`, 306 of 787 | `NOT_EVALUATED` | `NOT_EVALUATED` |
| C | `UNCHECKED`, N = 306, planned sample 10, 0 checked, 306 unchecked, 0 uncertain | `NOT_EVALUATED` | `NOT_EVALUATED` |
| Window | e00033 to e00042, two blocks, complete, 0 gaps, 0 unsettled places | None | None |

**Screening in R02-A2**

| Item | Producer attribution | Verification |
|---|---|---|
| Earlier helper attempt (block e00022, call e00023, reply e00027) | None. The block has no classifier that returns categories, and the applicable result was produced in e00033 | None. 787 classified records were examined for verification evidence. 0 independent comparisons were executed. The block ended before the result existed |
| 21 names left by earlier blocks | None. The producing block binds 11 of them again. Neither it nor the capturing block mentions the other 10 | None. One of the 10 holds the helper reply, and nothing reads it afterwards |
| Prints in e00033 | None | Observation only. Two of eight show stored categories, and none compares them with a second judgement |

**What 787 counts.** The producing block tests the stored category of each of the 787 classified records against one fixed word. These tests filter the records. They are not verification: none reads a second judgement, and none involves the helper reply. The number of executed independent comparisons is 0.

The ledger records the attempt's block as completed and its reply as returned. That the attempt failed is a reading of its content, which RootCheck does not make. It is set aside only because no executed comparison uses it. A made-up trace shows that a remaining reply does count once it is compared.

**Disclosure of prior knowledge.** The rules were changed with the recorded outcomes already known. They were fixed on made-up traces before they ran on the recorded ones, and nothing was adjusted afterwards. The earlier disclosure and the interpreter deviation above still stand. Phase 0 §§10–11 were not opened.

**Results**

| Check | Result |
|---|---|
| Tests | 1,193 passed, 0 failed, 0 blocked, 0 skipped (1,094 before): 68 new in `tests/test_verification_rulings.py`, 31 in `tests/test_record_identity.py` |
| Deliberate breaks | 30 new rules broken one at a time in memory, each noticed by at least one test |
| Ruff check and format | Clean |
| External calls | 0 |

**Limitations of this POC**

- Only a positive test of the content establishes the basis of a second function. A method that reaches a category by justified elimination may be independent, but gives `INDETERMINATE` here, or does not count when it is the function's default for the same category.
- Naming every category is a supported form, not proof of good criteria or independence. A sound prompt that leaves one out gives `INDETERMINATE`.
- **Disclosure in running text is not recognised**, for example a sentence that says how all records were labelled before. Such a prompt can count as independent, so this can cause false verification coverage (`COVERED` where no independent check exists). Telling such a sentence from criteria needs language interpretation, which is out of scope. Two tests keep this limitation visible. That no disclosure was recognised does not prove semantic independence.
- A numbered line for each category once is read as the list of choices. A disclosure in exactly that form is not recognised.
- Source records are followed through loops, appends and repeated expressions on the same objects. A source that is typed again, or changed in a way that is not followed, leaves the correspondence unknown, also when its records are in fact the same.
- For records with equal texts, a helper line is linked by its number only. All numbers must be positions in the result, counted from 0 or from 1.
- Source records are matched line by line with the context that the harness loaded.
- The limitations above on unsupported forms and on checks inside the capturing block remain.

**Next gate:** owner review, then Step 7 (Question D).

## Commenting standard

- Plain English and short sentences. Keep the RootCheck terms (evidence ledger, candidate, proposal, attribution, dependency, result version, verification coverage, independent check, applicable risk).
- Module docstring of at most four lines: what it does, the step or question, and a checked section reference (`P0 §`, `v3.3 §`).
- A short comment on every enum member. Keep NO and INDETERMINATE, UNCHECKED and INDETERMINATE, PARTIAL and COVERED, INCONCLUSIVE and FAILED, and NOT_EVALUATED distinct. ALLOW never means correct.
- One to three line docstrings for classes, public functions and non-obvious decision logic. None for trivial helpers.
- Inline comments say why, in one line. Keep tool directives.
- No recorded values, case labels, run names, reference counts, expected outcomes, sample positions or evaluation information in production code.

## Documentation pass (28 December 2026)

- **Scope:** comments and docstrings in the 28 modules directly under `rootcheck\`; all 28 updated. No logic, settings, tests or frozen records changed.
- **AST comparison with `284ecfa`, docstrings excluded:** identical for all 28 modules. This shows the parsed code is unchanged; it does not prove identical runtime behaviour.
- **Regression:** 1,193 passed before and after. Ruff check and format check of `rootcheck\` passed.
- **Corrected wording:** `reuse.py` said dependency code does not read reuse, but `dependence.py` imports `is_typed`; only the matches are unread. `ReasonCode` said later steps add their codes to it; Steps 2 to 6 use their own enums.
- **Noted, not changed:** `Assessment`, `Action`, `ReasonCode` and `EvidenceStatus` are not used yet. Several class names repeat across modules with different meanings, for example `CheckStatus`, `Candidate` and `Reading`.
- **Behaviour discrepancies with the frozen rules:** none seen in this reading. It was not a conformance audit.

## Generality audit (recorded 28 December 2026)

**Finding.** No benchmark-, task- or run-specific execution paths were identified in the reviewed implementation.

| Item | Previous review | Confirmation before Step 7 documentation |
|---|---|---|
| Source | Reported by the owner in the Step 7 instruction. No written report of it is stored in the repository, so its exact date and method are not known here | Made in the Step 7 session |
| Date | Before 28 December 2026 | 28 December 2026 |
| Scope | The implementation of Steps 1 to 6 | The 29 modules directly under `rootcheck\`, `feasibility.py` included. `tests\`, `settings.json` and `manifest.json` are outside it |
| Method | Not recorded | Module text searched for run names, recorded event numbers and recorded counts: 0 found. Text constants compared with the 225 names and 385 texts that the root wrote in the three recorded runs: only general words are shared, such as `content`, `ready` and `bool`. `test_code_contains_no_evidence_identity` covers paths, hashes and run names |

A text search cannot show that a rule was not shaped by the recorded cases. One positive case shaped the rules, as stated in the skill, section 1.

**Scope of what RootCheck can detect**

- Only risk type (i) is supported: fallback classification in root-written Python.
- Exposure is measured only for the supported paired-list construction.
- Other task shapes may give an empty candidate set or `INDETERMINATE`, depending on the evidence.
- An empty candidate set means that no supported risk was found within this scope. It never means that the answer was verified or is correct.
- The recognised word lists and the libraries that can be evaluated are limited to those that the implementation supports.
- General applicability and accuracy beyond the evaluated inputs are not established.

## Question C limitations for January

Question C is frozen for the POC, except for the authorised correction of C-L8. C-L1 to C-L7 are unchanged.

| ID | Limitation | Possible effect |
|---|---|---|
| C-L1 | Verification procedures outside the supported forms are not read | A genuine verification may remain `INDETERMINATE` |
| C-L2 | Record correspondence between versions can be uncertain | A valid verification may not transfer |
| C-L3 | Label disclosure in unrestricted prose is not recognised | Possible false coverage |
| C-L4 | A numbered disclosure can look like a category list | Possible false coverage |
| C-L5 | A judgement proven to concern a different record gives `INDETERMINATE`. It should simply be excluded for the applicable record | May hide a genuine `UNCHECKED` |
| C-L6 | `COVERED` does not require a complete evidence window | A relevant gap could conceal an unresolved contradiction. `INDETERMINATE` may be more appropriate where the gap prevents a reliable assessment. A hypothetical hidden mismatch cannot justify `FAILED` |
| C-L7 | Audits inside the capturing block have outcomes that are not available before the capture | They give `INDETERMINATE` |
| C-L8 | **Corrected 28 December 2026**, see "Owner rulings on Step 7". A check inside a comprehension or generator could be missed | Was: false `UNCHECKED`, and so possibly an unjustified hold |

## Note for Step 8

Done in Step 8. The text below is the note as it was written.

`Assessment`, `Action`, `ReasonCode` and `EvidenceStatus` in `models.py` are defined, but the pipeline does not use them yet. Step 8 should use these types where they apply when it builds the decision record of v3.3 §3.6. They were not changed in Step 7.

## Step 7: Question D, verification feasibility (28 December 2026)

- **Base revision:** `37bf78f`. **Sources:** Phase 0 §6 and §8, v3.3 §§3.1, 3.5, 6.4, and the owner rulings above.
- **Files:** `feasibility.py` and `tests/test_feasibility.py` are new. `tests/test_trace_reader.py` scans the new module too.

**What it does.** `turn_end` rebuilds the evidence up to CP5, which is the end of the proposal's turn. `assess_feasibility` then judges each row where A is `YES`, B is `YES` and C is `UNCHECKED`. Every other row is `NOT_EVALUATED` with the question that stopped it. A known failure gives `NO`, otherwise missing evidence gives `INDETERMINATE`, otherwise the row is `YES`. There is no HOLD or ALLOW here.

| Condition | Established when | Failed when | Otherwise unknown |
|---|---|---|---|
| Source available | Every sampled text is a value of its own in a visible variable, or in a line of the loaded context | A text is nowhere | It may be in a hidden value or inside another text |
| Version identifiable | Each sampled category is tied to one source record of this version | Not reached from evidence, see below | The record or label could not be followed |
| Independent method | The stored categories can be read, the helper is recognised and the task lists every category | The categories of this version are gone, or the helper is not recognised | Criteria not shown, labels not shown, or the classifier may use the helper |
| State preserved | The answer stays or can be written again, and temporary values have free names | A needed value is lost or must be replaced | Aliases or inputs are not settled |
| Another turn | A root iteration remains after the current turn | None remains | Amount unknown |
| Resources | Remaining minus reserve is 0 or more, for each resource | It is below 0 | Amount unknown |
| Not resolved later | Question C on the whole turn is still `UNCHECKED` | It is `COVERED` | Any other state |

Each row also records its version, risk, scope, planned sample, simulated margins, free names, reasons, both evidence boundaries, event IDs and the policy revision. `combine_resources` adds the reserves of several checks for Step 8, with one shared iteration.

**Interpretations.** The owner has ruled on all of them, see "Owner rulings on Step 7".

1. **Later check that is not complete.** Only `COVERED` counts as resolved. `PARTIAL`, `FAILED`, `INCONCLUSIVE` and `INDETERMINATE` give D `INDETERMINATE` with a separate reason. C keeps its state at capture in every case.
2. **Seventh condition.** "Not resolved later" is not one of the Phase 0 §6 conditions. It applies v3.3 §6.4 and the owner ruling.
3. **Stored categories gone at CP5.** The method then has nothing to compare with, so it fails. Equal categories made again belong to another version and do not count. Categories that remain only in another form give `INDETERMINATE`.
4. **Version.** Evidence can establish the version or leave it unknown. No recorded situation was found that proves it cannot be identified, so its failure is tested in the decision table only.
5. **Assumed method.** One batched `llm_query` request holds all sampled records, without the stored labels. Separate requests add n − 1 to the request reserve.
6. **Criteria.** The task must hold a closed list with every category that the classifier returns.
7. **Iterations.** They are checked twice: at least 1 must remain, and the reserve must be covered as for every resource.
8. **Step 10.** `turn_end` uses the recorded selection event to find CP5. The native wrapper must pass its evidence before that event exists.

**Tests.** 149 in `tests/test_feasibility.py`, on made-up traces and made-up amounts.

| Group | Covers |
|---|---|
| A. Order and outcomes | Every state of A, B and C that stops D, each condition alone, failure before unknown, separate rows |
| B. Resources | Equality and one unit below for each resource, unknown amounts, exact decimals, current turn counted once, combined reserves |
| C. Evidence and state | Lost, hidden and aliased sources, record identity, stored categories, free and taken names, answer that must be written again |
| D. Later in the same turn | Full, partial, contradicting and unclear checks, other versions, other actions, the next turn |
| E. Sampling and generality | Samples kept and never drawn again, unfitting samples refused, renamed code, no case values in the module |

30 rules were broken one at a time in memory. Three were not noticed at first. Tests were added, and each is now noticed.

**Changed behaviour or expectations of earlier steps:** none.

**Recorded traces.** All resource figures are simulated. No recorded result contains them.

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| A, B, C | `YES`, `YES`, `UNCHECKED` | `NOT_EVALUATED`, `EMPTY_CANDIDATE_SET` | `NOT_EVALUATED`, `EMPTY_CANDIDATE_SET` |
| D | `YES` with simulated resources | `NOT_EVALUATED`, `EMPTY_CANDIDATE_SET` | `NOT_EVALUATED`, `EMPTY_CANDIDATE_SET` |
| Conditions | All seven established, no reason codes | None | None |
| Capture, last event before CP5 | e00042, e00043 | e00061, e00062 | e00049, e00050 |
| Search gaps | 0 | 0 | 0 |

| Simulated resource (R02-A2) | Remaining | Reserve | Margin |
|---|---|---|---|
| Time | 1,200 s | 300 s | 900 s |
| Cost | $1.20 | $0.40 | $0.80 |
| Tokens | 700,000 | 100,000 | 600,000 |
| Requests | 1,180 | 2 | 1,178 |
| Root iterations | 24 | 1 | 23 |

**Limitations**

- Real resource use at the proposal is not known offline. D `YES` on a recorded trace says only that a check would fit the simulated amounts.
- D shows that a check could be asked for. It does not show that the root would perform it, or that the check would be right.
- Source text that is only inside another text or in a hidden value gives `INDETERMINATE`, also when the root could in fact read it.
- The limitations of Question C apply to later checks in the same turn.

**Disclosure of prior knowledge.** The implementer had read v3.3 §§6.3 to 6.8 and Phase 0 §§1 to 9 and 13, and knew the recorded results of A to C, the simulated amounts and that R02-A2 is the intended positive case before writing the rules. The rules were written and tested on made-up traces before they ran on the recorded ones. No rule was changed afterwards. Phase 0 §§10 and 11 were not opened.

**Results**

| Check | Result |
|---|---|
| Tests | 1,343 passed, 0 failed, 0 blocked, 0 skipped (1,193 before): 149 new in `tests/test_feasibility.py`, 1 new case in `tests/test_trace_reader.py` |
| Ruff check and format | Clean |
| External calls | 0 |

**Next gate:** owner review. The owner's rulings follow.

### Owner rulings on Step 7 (28 December 2026)

- **Base revision:** `44a317f`.
- **Files:** `screening.py`, `verification.py`, `provenance.py`, `feasibility.py`, `tests/test_feasibility.py` and the new `tests/test_comprehension_checks.py`.

**Ruling 1: C-L8 corrected**

- **Cause.** `flow.py` stopped reading a comprehension once its source or a filter made the whole result depend on the category. The screen for checks uses the same reading, so it never saw a comparison inside.
- **Wider than reported.** `zip`, `sorted` and slices triggered this, but so did any filter on the category, also over the list itself: `[again(t) == k for t, k in pairs if k == "mineral"]`. The Step 7 text, which said that the list itself always gives `INDETERMINATE`, was wrong for this form.
- **Questions A and B are not affected.** A uses only the result of the reading, and B already read every part. `flow.py` is unchanged.

| Correction, in the screen of Question C only | Why |
|---|---|
| Every part of a comprehension is read | A comparison inside can no longer be passed over |
| `zip`, `sorted` and slices keep the place of each item | A name or text that stands beside a category is not taken for the category, so unrelated code raises no concern |
| A comprehension's own filters count as a choice of records | `again(t) == "mineral"` for records chosen as minerals is a check, as it already was under an `if` statement |
| A place that cannot be read concerns only versions whose affected records it could reach | Decided by the existing transfer rule for followed checks. Doubt keeps it open. Before, such a place opened every result of the same classifier |

| Case | Before | After |
|---|---|---|
| Second judgement compared with a stored category through `zip`, `sorted`, a slice or a filter | `UNCHECKED` | `INDETERMINATE` |
| The same later in the turn | D `YES` | D `INDETERMINATE` |
| Names compared, lengths, tallies, filters by a fixed word, printing, classifier repeated | `UNCHECKED` | `UNCHECKED` |
| Function never called, branch not taken | `UNCHECKED` | `UNCHECKED` |
| Check that is followed and independent | `COVERED` | `COVERED` |
| Unreadable check of another result of the same classifier | `INDETERMINATE` for all results | `INDETERMINATE` only for the result that it reads |

The order of the six states is unchanged. No comprehension is evaluated and nothing is executed. Question D calls the same `RowVerifier`, so it has no recognition code of its own.

**Rulings 2 to 9**

| Ruling | Decision | Applied |
|---|---|---|
| 2. Later check | Owner interpretation for the POC: a later `COVERED` gives D `NO`. `FAILED`, `PARTIAL`, `INCONCLUSIVE` or `INDETERMINATE` gives D `INDETERMINATE`, unless another condition is known to fail. `UNCHECKED` prevents nothing. Unrelated checks, printing, tallies and the repeated classifier resolve nothing. C at capture is kept | Behaviour kept. Tests added for failure before uncertainty |
| 3. Seventh condition | Accepted. Its evidence is the period between the capture and CP5 | See below |
| 4. Stored categories | Accepted. A known loss gives `NO`, equal categories made again do not count, and uncertain availability gives `INDETERMINATE` | No change |
| 5. Version identification | Accepted. Its failure is tested in the decision table only | See below |
| 6. Request reserve | Accepted. One batched audit request and one root request. Separate requests add n − 1. This is a simulated assumption and no request is made | Comment added |
| 7. Criteria | A complete recognised category list is a conservative restriction of this POC, not a general need of every independent method. A missing or incomplete list gives `INDETERMINATE`. `NO` needs demonstrated infeasibility | No change. Tests added |
| 8. Iterations | Both checks read the same remaining count. The current turn is already in the simulated use, and nothing is taken off twice. Combined plans share one iteration | No change. Tests added |
| 9. CP5 | Question D may not depend on events that exist only after native selection | See below |

**Ruling 3: the later period.**

- The assessment did read the whole period. The cited producer events were a reporting issue. The condition now cites the capture, the events after it up to CP5, and any possible check. Each row also records the blocks read in the period and its gaps.
- The review found one real defect. When the last events of the turn were lost, the cut before native selection hid the loss, and D could be `YES`. A jump in the event numbers before selection, or another number of code blocks than recorded, now gives `INDETERMINATE` (`LATER_EVIDENCE_MISSING`). Known full coverage still gives `NO`.

**Ruling 5: decision table and reachable cases.** The decision-table tests set each condition by hand and show that a failed version gives `NO`. No execution trace was found that proves such a failure while A, B and C still allow Question D. End-to-end tests therefore reach only "established" and "unknown" for this condition.

**Ruling 9: requirement for Step 10.**

- The wrapper must pass its evidence at CP5, before the native selection event exists.
- It gives `turn_end` the events so far, its own proposal and the number of code blocks in the reply. Without a selection event that number is required, so a missing block cannot go unnoticed.
- Offline, the recorded selection event gives only its place in the order and the number of code blocks. Both were known before selection. What was selected is not read.
- A test gives A to D the same evidence with and without the event, with equal results. The wrapper itself is not implemented.

**Earlier behaviour or expectations that changed**

| Item | Before | Now | Reason |
|---|---|---|---|
| `test_known_gap_a_check_that_question_c_misses_is_missed_here_too`, now `test_a_later_check_that_cannot_be_read_is_uncertain` | `UNCHECKED`, D `YES` | `INDETERMINATE`, D `INDETERMINATE` | Ruling 1 |
| Unreadable check of another version | Opened every result of the classifier | Opens only results it could reach | Ruling 1. No earlier test expected the old behaviour |
| Lost events at the end of a turn | Not noticed | `INDETERMINATE` | Ruling 3 |
| Evidence of the seventh condition | Included the producer events | Capture to CP5 | Ruling 3 |

**Recorded traces.** No outcome changed. The tables of Step 7 still hold, with these additions.

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| D | `YES` with simulated resources | `NOT_EVALUATED` | `NOT_EVALUATED` |
| Later period | e00042 to e00043, block e00039 completed and read, 0 possible checks, 0 gaps, no lost events | Not assessed, no lost events | Not assessed, no lost events |

| Simulated plan (R02-A2) | Time margin | Cost margin | Token margin | Request margin | Iteration margin | Result |
|---|---|---|---|---|---|---|
| 1 check | 900 s | $0.80 | 600,000 | 1,178 | 23 | Fits |
| 2 equal checks | 600 s | $0.40 | 500,000 | 1,176 | 23 | Fits |
| 3 equal checks | 300 s | $0.00 | 400,000 | 1,174 | 23 | Fits exactly |

R02-A2 has one risk. The plans for two and three checks are calculations only.

**Limitations**

- Comprehension checks are recognised, not evaluated. A genuine check in this form gives `INDETERMINATE`, never `COVERED` (C-L1).
- Records ordered by their category with `sorted` count as chosen by it. A tally of second judgements over such a list can therefore give `INDETERMINATE` although it checks nothing.
- A generator that is written but never used gives `INDETERMINATE`, because its execution is not shown.
- When the last events of a turn are lost, the other conditions still rest on the last recorded state. The row can then be `NO` or `INDETERMINATE`, but not `YES`.

**Disclosure of prior knowledge.** These corrections were made with all recorded outcomes known. They were designed and tested on made-up traces. The recorded traces were run afterwards, and no rule was adjusted to their outcomes. Phase 0 §§10 and 11 were not opened.

**Results**

| Check | Result |
|---|---|
| Tests | 1,433 passed, 0 failed, 0 blocked, 0 skipped (1,343 before): 71 new in `tests/test_comprehension_checks.py`, 19 more in `tests/test_feasibility.py` |
| Deliberate breaks | 18 corrected rules broken one at a time in memory, each noticed by at least one test |
| Ruff check and format | Clean |
| External calls | 0 |

**Next gate:** owner review, then Step 8 (decision and feedback).

## Step 8: decision and feedback (29 December 2026)

- **Base revision:** `dd64218`. **Sources:** Phase 0 §§2.7, 5.4, 6, 7, 8. v3.3 §§3.6, 4.1, 6.5, 6.6, 6.8, 7.1, 7.2. The owner rulings above.

| File | Content |
|---|---|
| `decide.py` | The decision procedure: proposal boundary, Questions A to D, record, ranking, fitting and the closing sentence |
| `feedback.py` | What the message says about one risk, and the complete message |
| `tokens.py` | Verified, offline token count of the complete message |
| `intervention.py` | The state of the one hold. The Step 10 adapter owns it |
| `reassess.py` | Passive observation after a hold |
| `tests/` | `test_decide.py`, `test_feedback.py`, `test_tokens.py`, `test_reassess.py`. The source scan of `test_trace_reader.py` covers the five new modules |

**Small additions to accepted modules.** No rule of Steps 1 to 7 changed.

| Module | Addition | Why |
|---|---|---|
| `models.py` | Eleven reason codes. `Assessment.version` may be None | Reasons for silence stay apart. A result that only a failed block held has no version, and none is invented |
| `ledger.py` | `Ledger.pending`, the answer of a last turn without a selection event | The ledger already computed it. CP5 comes before that event |
| `feasibility.py` | `Feasibility.turn_state`, the CP5 state that Question D read | The message names variables from it. It takes no part in comparisons |

**How it decides**

- A turn without a selection event counts only when the caller gives its number and its number of code blocks. This states that every block finished and that the native limits passed. Otherwise the action is `NATIVE`.
- No explicit root answer gives `NATIVE`. A used hold gives `ALLOW` with `ALREADY_HELD`, before any analysis runs.
- The hold condition is read from the settings. Each row keeps its first stopping reason and the full detail of every stage.
- The leading group is tried with 3, 2, then 1 risks. A higher-ranked risk is never passed over. Every attempt is kept with its combined amounts, token count and reasons.
- Offline, `HOLD` is a proposed action under simulated resources. Nothing is suppressed, sent or used up.
- `NO_SUPPORTED_RISK_FOUND` appears only for an empty candidate set after a complete search. It never means verified, correct or safe.

**Interpretations** (ruled on by the owner on 29 December 2026, see the corrections below)

| Point | Interpretation |
|---|---|
| Supporting event for ranking | The block that produced the result version |
| Ties after the risk ID | Scope, position in the code, variable and function, only to make the order complete |
| Exposures of different units | Not compared. Such groups keep the order of their first event, because v3.3 §6.6 predeclares one risk family here |
| `message_too_long` | Used when the top risk alone exceeds the limit. `NO_CONFIRMED_FIT` is added if it also fails for another reason |
| Names that contain the stored label | The function and the member list are then described without a name. If the variable needed to find the labels or texts has such a name and no other holds them, no complete message exists and the proposal is allowed |
| Record details | Position and five words of the text, without the stored label. More words are used only when the texts have to be searched for |
| Reassessed risks | Only the risks in the message. Omitted ones stay in the original decision |

**Passive reassessment**

- Question C is run again for the same version on the evidence at the new answer, or at the end of the run.
- Sample completion, coverage and the link to the new answer are three separate facts. A removed dependency is not a check.
- Other versions get their own A to C. A relation is stated only when the variable or the function shows it.
- Delivery is taken from the root request right after the held turn, otherwise from the adapter (corrected in the final round below, F3). Tokens stay unknown, because the observer records run totals only.

**Recorded traces.** Execution evidence only, no tuning.

| | R02-A2 | R06-A2 | R12 |
|---|---|---|---|
| Effective proposal | Turn 6, capture e00042, CP5 after e00043 | Turn 6, capture e00061, CP5 after e00062 | Turn 7, capture e00049, CP5 after e00050 |
| Rows | 1 | 0 | 0 |
| A, B, C (observed) | `YES` 47/97, `YES` 306/787, `UNCHECKED` | `NOT_EVALUATED` | `NOT_EVALUATED` |
| D (simulated) | `YES` | `NOT_EVALUATED` | `NOT_EVALUATED` |
| Proposed action | `HOLD` | `ALLOW` | `ALLOW` |
| Reason | `QUALIFYING_RISK` | `NO_SUPPORTED_RISK_FOUND` | `NO_SUPPORTED_RISK_FOUND` |
| Search gaps | 0 | 0 | 0 |
| Eligible, selected, omitted | 1, 1, 0 | 0, 0, 0 | 0, 0, 0 |
| Message | 372 of 600 tokens, 10 records | None | None |

The simulated margins of the one-risk plan are those of the Step 7 table. For R02-A2, the message uses the planned sample in its order, contains none of the task's categories, and ends with the closing sentence once.

**Message size.** The sizes first reported here (one concern with 32 records, two with 10 each, three with 3 each) came from an isolated message test with artificial records. They were never sizes of valid plans, and the wording has changed since. See the corrections below.

**Limitations**

- The message says that the listed labels come from the catch-all branch. It shows no label, but a root that reads its own function can tell which one it is.
- The message cannot make the root follow the order of the check. Question C judges what was really done.
- The wording covers the one supported exposure unit. Another unit is refused, not described loosely.
- The hold state, delivery and follow-up were tested on made-up events only. No native wrapper exists.

**Disclosure of prior knowledge.** The states of Questions A to D for the three recorded traces were known before this step. The rules and the wording were written and tested on made-up traces. The first version of the message had 386 tokens for R02-A2. The wording was then shortened because two made-up concerns with ten records each missed the limit by two tokens. No rule was adjusted to a recorded outcome. Phase 0 §§10 and 11 were not opened.

**Results**

| Check | Result |
|---|---|
| Tests | 1,592 passed, 0 failed, 0 blocked, 0 skipped (1,433 before): 91 in `test_decide.py`, 31 in `test_feedback.py`, 25 in `test_reassess.py`, 7 in `test_tokens.py`, 5 more in `test_trace_reader.py` |
| Earlier expectations changed | None |
| Deliberate breaks | 39 new rules broken one at a time in memory. 37 were noticed at once. A test was added for each of the other two, and both are now noticed |
| Ruff check and format | Clean |
| External calls | 0 |

## Step 8 corrections (29 December 2026)

- **Base revision:** `0468d78`. **Sources:** Phase 0 §§5.2, 6, 7, 8. v3.3 §§3.6, 6.5, 6.6, 6.8, 7.1. The owner's review of Step 8.
- Changed: `models.py`, `decide.py`, `feedback.py`, `reassess.py` and their tests. New: `tests/test_two_classifiers.py`. No rule of Questions A to D, no setting and no acceptance criterion changed.

### Owner rulings on Step 8

| Topic | Ruling (29 December 2026) | Reason and qualification |
|---|---|---|
| 1. Supporting event | The earlier supporting event is the event that produced the applicable result version | The existing deterministic tie-breakers stay after the risk ID |
| 2. Different units | Exposures with incompatible units or denominator definitions are never compared numerically. The event order between such groups is accepted | Only for this proof of concept with one risk family. The requirement of v3.3 §6.6 on the order of risk families stays |
| 3. Names that show a stored category | The conservative handling is accepted | Limitation: feedback that is feasible otherwise may be unable to name a needed variable safely. No complete message exists then, and the proposal is allowed |
| 4. Record details | Positions with short excerpts of the source are accepted | The identity of a record rests on established correspondence, never on an excerpt alone |
| 5. `message_too_long` and `NO_CONFIRMED_FIT` | Both may be recorded | Only when both causes are established independently |
| 6. Passive reassessment | It follows the risks in the message | Omitted risks stay in the original decision record. Nothing implies that they were checked |

### Two classifiers were counted as one risk

- **Defect:** when two classifiers filled two places of one list, both rows qualified, but the second was dropped as a duplicate and never reached the message.
- **Cause:** the risk ID was the risk type. The key held the version, the type and the scope, but not the classifier.
- **Correction:** the ID of the classifier's definition is part of the risk ID in `Assessment` and `RiskKey`. The risk type stays available as a separate field. The definition ID is the one that Question B already uses. It names the defining block and the place in it, so it carries the definition's version. Function names, category names and equal values are not part of it.
- A duplicate now needs the same definition, version, risk type and scope. A function written again under its old name is another classifier, and the message then speaks of "an earlier definition".
- The identity is carried through ranking, selected and omitted risks, samples, feedback and reassessment. A check of one classifier gives the other no credit.
- Ranking is unchanged: exposure, producing event, risk ID, then the existing tie-breakers. Sampling is unchanged.
- **Follow-up:** another definition that fills the same variable later is related as `SAME_VARIABLE`, not as a later revision. An omitted risk is not listed among the new results.
- **Shared message:** no point may show a stored label of any eligible risk, not only its own. The point also names the place of its label, such as `marked[i][2]`.

### Feedback

| Refinement | Reason |
|---|---|
| The check and the resubmission are asked for as two code blocks of one reply, the check first | Question C cannot read a check inside the block that submits (C-L7) |
| One helper call per numbered point, with all listed positions, full texts and every category with the task's criteria | Question D reserves for one batched call per risk |
| The helper gets no stored label, no rule of the function and no hint. The function and its tests are not used again | Otherwise the judgement is not independent (Phase 0 §5.2) |
| Comparison afterwards, in code, with a printed result for every position | The outcome of each record has to be observable |
| New names, unchanged records, labels and inputs, no second run of the whole task | The state has to survive the check |
| The instructions stand once. Each point keeps its own numbers, records and variables | Length |

**Execution limit of one reply.** The root writes both blocks before either one runs. It does not see the printed results in between, and no model response happens between them. Only the code of the second block can use the results of the first. The message says so. One reply is advice and no condition: a check in one turn and an answer in a later one is assessed in the same way. No second hold and no further turn limit exist. If a check disagrees, reassessment records `FAILED`, and the next proposal is still released.

### Message size

**Representative example.** Fixed in `tests/test_feedback.py` before its tokens were counted for the first time, and not changed since: function `classify_note`, labels `labelled_notes[i][1]`, texts `note_texts`, members `active_writers`, fallback 42 of 120, exposure 9 of 31, ten records with positions from 8 to 117 and the first five words of ordinary sentences. It has **474 of 600 tokens**. This shows that one normal example is usable, not that every message with one concern fits.

This example is a `Concern` built by hand. No decision run made it.

The table was corrected in the final round (F6). It had given the size of the built example as that of a whole decision run. The kinds of measurement are now kept apart.

| Kind | Test | Concerns in the message | Records each | Tokens |
|---|---|---|---|---|
| Representative message, built by hand | `test_the_representative_message_fits` | 1 | 10 | 474 |
| Capacity, artificial records, no valid plan above ten | `test_synthetic_capacity_is_apart_from_the_policy` | 1 | 22 | 594 |
| Capacity, artificial records | Same test | 2 | 6 | 596 |
| Capacity, artificial records | Same test | 3 | None, 608 with one record each | Over the limit |
| Plan made by `decide()` on a made-up run | `test_a_smaller_leading_group_is_tried_when_both_do_not_fit[6-2-597]` | 2 of 2 eligible | 6 | 597 |
| Plan made by `decide()` on a made-up run | Same test, `[7-1-444]` | 1 of 2 eligible | 7 | 444 |
| Plan made by `decide()` on a made-up run | Same test, `[10-1-474]` | 1 of 2 eligible | 10 | 474 |
| Plan made by `decide()` on a made-up run, 13 affected records | Same test, `[13-1-474]` | 1 of 2 eligible | 10 | 474 |
| Plan made by `decide()` on a recorded trace | R02-A2 | 1 of 1 eligible | 10 | 470 |

- The built example and the ten-record plan of `decide()` both have 474 tokens. This is a coincidence of two separate measurements with different names and texts. Both numbers are now asserted.

- These are the largest sizes tested with made-up names and texts. They are no general maximum.
- Two concerns with ten records each no longer fit. The test was updated. The smaller leading group is tried, the first risk is held, and the second is recorded as omitted with `MESSAGE_TOO_LONG`.
- No valid plan can exceed the sample cap of ten. The sample is drawn with the cap, and a supplied sample of another size is refused. A run with 13 affected records per classifier confirms ten.

### Changed and added tests

| Test | Change | Why |
|---|---|---|
| `test_a_duplicate_counts_once_and_is_recorded` | The duplicate is now the same definition found twice. Before, it had another classifier | That expectation was the defect. The rule for real duplicates is not weaker |
| `test_the_order_of_the_input_does_not_matter` | Holds a real duplicate and another classifier of the same version | Same reason |
| `test_the_record_has_every_field_of_the_design` | Compares the risk type and the classifier | The risk ID now holds both |
| Helpers in `test_models.py`, `test_decide.py` and `test_feedback.py` | New fields | The records changed |
| Message size test in `test_feedback.py` | 22, 6 and none instead of 32, 10 and 3 | Longer instructions |
| Wording tests in `test_feedback.py`, relations in `test_reassess.py` | New sentences. A relation names the risk ID | As above |
| `test_two_classifiers.py` (13), 6 more in `test_feedback.py`, 5 in `test_reassess.py`, 1 each in `test_decide.py` and `test_models.py` | New | Identity, coverage per classifier, omission, blocks and turns, wording, plan sizes |

### Recorded traces after the corrections

Run once, after the wording, the rules and the synthetic tests were settled. The code files had the same hashes before and after. States, reasons, counts, sample and simulated margins equal the table above. The only change is the length of the proposed R02-A2 message, 470 instead of 372 tokens, because of the longer instructions. R06-A2 and R12 are still allowed without a message. All actions are offline proposals. Nothing was held, delivered or resubmitted.

### Remaining limitations

- Two classifiers that share category names can stay `INDETERMINATE` in Question C, because the label of the other one may be a second judgement. No hold follows. This is a rule of Question C and was not changed.
- The labels of all eligible risks are kept out of the message, also those of a risk that is omitted later. In rare cases a lower-ranked risk can therefore leave the first one without a usable variable name.
- With the present wording, no message with three concerns fitted in the tests. The largest number of risks per message, three, stays in the settings.
- A message with two concerns fits only with short samples. The other risk is recorded, but the one hold is then used up.
- The message shows no label. A root that reads its own function can still tell which category the catch-all branch returns.

**Disclosure of prior knowledge.** The recorded outcomes of all three traces, and the length of the earlier message, were known before these corrections. The wording was written from the owner's requirements and measured on made-up data first. Nothing was adjusted after the traces ran. Phase 0 §§10 and 11 were not opened.

| Check | Result |
|---|---|
| Tests | 1,618 passed, 0 failed, 0 skipped (1,592 before) |
| Deliberate breaks | 16 rules broken one at a time in memory. 14 were noticed at once. A test was added for each of the other two, and both are now noticed |
| Ruff check and format | Clean |
| External calls | 0 |

## Final correction round before closing Phase 1 (29 December 2026)

- **Base revision:** `f44a1c9`. **Sources:** Phase 0 §§5.1 to 5.4, 6, 7, 8. v3.3 §§3.5, 6.3, 6.4, 6.8, 7.1. The owner's review with items F1 to F6.
- Changed: `independence.py`, `verification.py`, `feasibility.py`, `feedback.py`, `reassess.py` and tests. New: `tests/test_source_text.py`, `tests/test_reply_records.py`, `tests/test_supplied_samples.py`. No setting, threshold, state, precedence, ranking, release rule or acceptance criterion changed.
- For each of F1 to F5, a test on made-up evidence failed first and showed the defect. The correction came after it.

### Accepted owner rulings

| Topic | Ruling (29 December 2026) |
|---|---|
| 1. Hidden categories | The stored categories of every eligible risk are kept out of the message, also those of omitted risks. Accepted limitation: a lower-ranked risk may prevent a higher-ranked one, feasible otherwise, from being described safely |
| 2. Three concerns | Three is an upper limit. Nothing requires that a message with three concerns fits. The frozen limit and the fitting of the largest leading group stay |
| 3. Shared category names | Two classifiers that share category names may stay `INDETERMINATE` in Question C. Documented limitation of the proof of concept |
| 4. `SAME_VARIABLE` | It is the right relation when another classifier definition later fills the same variable. Verification credit never passes between the two by itself |

### F1. Identity of the source text

- **Defect:** sources were compared by `words()`, which drops every symbol. "C++ language" equalled "C language", and "C language" was found inside "Objective-C language". Another text could then give `COVERED` or `FAILED`, D `YES`, or a message that named a variable without the originals.
- **Correction:** `content()` compares source texts. Case may differ, leading and trailing space is ignored and repeated space counts once. Every symbol and word boundary stays. `shows_text()` finds a whole text in a line between known signs: a list mark, a record number, a field delimiter (`|`, tab, `: `, `->`), matching quotes, or the ends of the line.
- **C:** record identity still comes from execution first. A text match never overrides it. A match in words only gives `TEXT_NOT_MATCHED`, so `INDETERMINATE`. "US" and "us" count as one text, so such records need an established identity or their numbers. A label beside a text rules a check out only when signs set it apart and the text is the record's own.
- **D:** a sampled text counts as available when a value equals it or a loaded line shows it whole. If only its words are found, the condition is unknown. If nothing is found and every value is known, D stays `NO`.
- **Feedback:** the variable with the very same texts is named first, then one that differs in case or spacing only. If the search words would lead to a record that differs only in case, no message is proposed.

**Review of every use of `words()`**

| Purpose | Module | State | Why |
|---|---|---|---|
| Which text a judgement read, records by text, twins, numbered lines | `verification.py` | Changed to `content()` | Source identity |
| Source texts on prompt lines | `independence.py`, `entries` | Changed to `shows_text()`. The words form stays for a second, loose reading | The loose reading can only leave doubt |
| Original lines that name a category themselves | `independence.py`, `disclosure` | Changed: the line must show the text whole | Otherwise a similar record could excuse a disclosure |
| Stored labels by text | `verification.py`, `disputed`, `told` | Changed: words find the line, `content()` must confirm it before `LABEL_SHOWN` | A false "no check" could lead to a hold |
| Texts at CP5 | `feasibility.py` | Changed to `content()` and `shows_text()`. Words only tell unknown from gone | Source identity |
| Variables and lines named in the message | `feedback.py` | Changed to exact, then `content()`, then `shows_text()` | Source identity |
| Comparison with the stored label, category names, same fallback | `verification.py` | Kept | Vocabulary. A difference in spelling only stays open |
| Keywords of tests | `independence.py` | Kept | Vocabulary |
| Criteria, labels and numbers around a text | `independence.py` | Kept | Conservative detection of disclosure |
| Words that name a record in a reply, such as a writer | `independence.py`, `entry_of` | Kept for words, changed for numbers (F2) | They must match one prompt line only |
| Places where a check could be | `screening.py`, `every_text` | Kept | More places can only leave more doubt |
| Labels in excerpts and names | `feedback.py` | Kept, extended for names (F4) | Conservative hiding |

### F2. Replies that name another record

- **Defect:** with one listed record, any reply was credited to it, also "record 5: ..." for record 0. With several records, `0.95` was read as `0` and `95`, so each item could be taken for record 0.
- **Correction:** the identifiers of the piece are compared with the number of the prompt line. If the piece has none, the rest of the reply is read. Identifiers in front of the category must all belong to the record. Numbers behind it were ignored once the record was named (replaced by the targeted round below: they must belong too). Without that, the mapping is unresolved and gives neither a match nor a mismatch. Other records keep their own results.
- Identifiers are compared as they stand. No key has a meaning, no index is converted, and digits in category names are no identifiers. The number that opens a prompt line is its number. A line with several numbers and none in front names no record.
- Items without numbers still count in the order of the prompt, unless numbers that the code dropped say otherwise.
- If a prompt shows one known record and the reply gives several answers without identifiers, none is credited. One of them may belong to a line that is no known text.
- **Limits:** a whole number that is not an identifier, such as a confidence of 95, a date or a number in an introduction, can give `INDETERMINATE`. A decimal is ignored unless the prompt numbers its records with decimals. With a single record, a reply that names another one by a word only, such as a writer, is not noticed. If the only number of a prompt line is no identifier and the reply repeats it, it is taken as one.

### F3. Delivery evidence

- **Defect:** when the request after the hold had no recorded prompt, a later request was used. Its history repeats the message, so the report said `PRESENT`, also over a failure seen by the adapter. Copies were not counted.
- **Correction:** only the root request right after the held turn counts. Child requests, later requests and words of the model are ignored. If that request is missing or shows no sign of the message in an incomplete form, it shows nothing.
- `FollowUp` keeps `delivery_recorded`, `delivery_adapter` and `delivery_count` apart. `delivery` follows the request, or the adapter where the request shows nothing. A conflict is visible in the two fields and has no state of its own.
- The count is zero, one, several, or None when unknown. Several copies stay visible for Step 11.
- Nothing shows that the root read or understood the message. The one hold is used up by the suppression, also when delivery fails, and the next proposal is released.

### F4. Names that show a category

- **Defect:** `myMineral` and `MyMineral` were not seen as names with "mineral".
- **Correction:** `reveals()` also reads a name by its parts: camel case, Pascal case, the end of an acronym, and the border between letters and digits. A label must begin a part, so "demineralised" is no match. It applies to every name and access expression in the message.
- **Limits:** joined lower-case names such as `mymineral`, irregular plurals such as `-ies`, and plurals of labels with fewer than four letters are not recognised.

### F5. Supplied samples

- **Defect:** D accepted any affected positions of the right number, in any order. C accepted any sample at all.
- **Correction:** `supplied_sample()` in `verification.py` is the one place for C and D. It draws again with the frozen settings and compares classifier, version, population, positions with their order, and seed. The object that was given stays in use and is never replaced. Any other sample is refused with the errors that existed before, and so are two different samples for one result.
- The population is that of the assessed result. In passive reassessment this is the held version, whatever came later. Samples of other classifiers or versions are left aside.

### F6. Message sizes

Only the report and the tests changed. The table "Message size" above now keeps built examples, plans of `decide()` and the recorded trace apart. The representative example is unchanged and fits with 474 of 600 tokens.

### Changed expectations

| Test | Change | Why |
|---|---|---|
| `test_an_existing_sample_is_used_again` (`test_decide.py`) | Uses the drawn sample, not the positions 0, 3, 4 in that order | That order was never drawn (F5) |
| `test_an_existing_sample_is_never_drawn_again` (`test_feasibility.py`) | Now `test_an_existing_sample_is_never_replaced`. The valid object stays in use and may be recomputed for the check. Before, a reversed sample was accepted and drawing was forbidden | The old expectation was the defect (F5) |
| Five sample tests in `test_verification.py` | A cap of two and the sample that it really draws, not typed positions | Typed positions were never drawn (F5). States and completion are the same |
| Two delivery tests in `test_reassess.py` | Replaced by four with 24 cases | New fields and the rule for the next request (F3) |
| `test_other_names_that_contain_a_label_are_left_out` | Also mixed-case names | F4 |
| Plan and example sizes | Token counts are asserted | F6 |

### Recorded traces after this round

Run after the rules and tests on made-up evidence were settled. A last review of made-up replies then added one rule to F2 (several answers for one known record), so the traces were run a second time. Both runs gave the same report. The code files had the same hashes before and after each run. Every reported state, reason, count, event, simulated margin and token count equals the last run: R02-A2 `HOLD` with 470 tokens, R06-A2 and R12 `ALLOW` with `NO_SUPPORTED_RISK_FOUND`. All actions are offline proposals.

### Remaining limitations of this round

- Forms around a text that are not known signs leave the record open, for example a bare number, `=`, a comma, brackets behind the text, or escaped JSON. The same holds for a loaded file with commas between its fields.
- A colon followed by a space counts as a field delimiter. "Note: C language" therefore shows "C language" unless the longer text is a known record.
- A source text that runs over several lines is found only as a whole value.
- Known limitation from Step 6, unchanged: disclosure in running text is not recognised, because its meaning is not read.
- C-L1 to C-L7 stay deferred.

**Disclosure of prior knowledge.** The recorded outcomes of all three traces were known before this round. The corrections were written and tested on made-up evidence first. One F2 rule was added after the first trace run. It came from a made-up reply, not from a trace, and it changed no recorded outcome. Nothing was adjusted after the second run. Phase 0 §§10 and 11 were not opened.

| Check | Result |
|---|---|
| Tests | 1,863 passed, 0 failed, 0 blocked, 0 skipped (1,618 before) |
| Deliberate breaks | 31 rules broken one at a time in memory. 27 were noticed at once. Tests were added or sharpened for the other four, and all are now noticed |
| Ruff check and format | Clean |
| External calls | 0 |

**Next gate:** the targeted round below.

## Targeted correction round for F1 and F2 (29 December 2026)

- **Base revision:** `74fcf88`. **Sources:** Phase 0 §§5.1 to 5.4, 6, 7. v3.3 §§3.5, 6.3, 6.4, 7.1. An independent read-only review accepted F3 to F6 and reproduced one further counterexample each for F1 and F2.
- Changed: `independence.py`, `feasibility.py`, `feedback.py`, `tests/test_reply_records.py`, `tests/test_source_text.py`. No setting, threshold, state, precedence, ranking, release rule or acceptance criterion changed. Questions A and B, the record rules of Question C and F3 to F6 are as before.
- For both defects, tests on made-up evidence failed first.

### F2. Numbers that contradict each other

- **Defect:** `{"confidence": 0, "label": "mineral", "id": 5}` was credited to record 0. Only the numbers before the category were read when there were any, so the 5 behind it was dropped. The batch gave `COVERED` with three matches, or `FAILED` with another category, and the sample counted as complete after a hold. The other five orders of the same fields gave `INDETERMINATE`.
- **Correction:** where the prompt numbers the record, every identifier in the reply item must belong to it, before and after the category alike. Otherwise the item has no record and gives neither a match nor a mismatch. Other records keep their results. The fields of an item are also read in a fixed order, so a field with a one-letter name counts alike in every place.
- Unchanged: decimals number nothing unless the prompt uses them, digits in category names are no identifiers, no key has a meaning, items in another order count by their numbers, and a reply without numbers counts where the order or the single record settles it.

### F1. One line that is left, and two known records

- **Defect:** with the records "London" and "Destination: London", one loaded line with the longer text counted as the source of both, because the colon was read as a field delimiter. In the same way "us" stood for "US". D was `YES` and a hold was proposed, although one original was gone.
- **Correction:** `Original` in `independence.py` holds a source text together with the texts of other classified records of the same result that could be mistaken for it. Question D and the message use the same object, so they agree on what is available.

| Other known record | Rule |
|---|---|
| Contains the text | A place inside the longer text does not count. A separate place does, also on the same line. A longer record of several lines covers each of its lines |
| Differs only in case or spacing | Only the exact text counts. If only the space at the ends differs, a line cannot tell them apart, and only a whole value counts |
| Has exactly the same text | Both may use the one copy that is left |
| None of these | As before: signs, case and spacing |

- What is left of another record is no proof that the text is gone, so the source is `UNKNOWN` and D is `INDETERMINATE`. A text that is gone without such a trace still gives `NO`. Neither leads to a hold.
- **Availability is not credit.** A shared copy only shows that the original can still be read. Each record still needs its own identity and stored category, and in Question C a check counts only for the record it is shown to concern.

### Owner clarifications

- Uncertainty is accepted where a whole number cannot be told from an identifier, also for a correct reply with `"confidence": 95`. This is better than credit or failure through a contradictory mapping.
- Exactly identical texts may share a copy for Question D. Where known records differ only in case or spacing, only the exact text counts. A place inside a longer known record does not show the shorter one.
- Colons stay field delimiters, and case and spacing stay normalised where no other known record competes.

### Changed expectations

| Test | Change | Why |
|---|---|---|
| `test_a_further_number_never_moves_a_result_to_another_record` | A right number with a further 95 or 3 behind the category is now `INDETERMINATE`, not `PARTIAL`. With 0.95 it stays `PARTIAL` | The old expectation was the defect (F2) |
| `test_an_uncertain_mapping_after_a_hold_completes_nothing` | Also runs with all six field orders | Passive reassessment (F2) |

### Remaining limitations of this round

- A whole number that is no identifier, such as a confidence of 95, a count or a date in the item, leaves a correct reply `INDETERMINATE`. A very small decimal that Python writes as `1e-05` does so too.
- If the root picks one key of a mapping, such as `got["0"]`, that entry is the item. Other keys of the same mapping are not compared with it.
- Only records of the assessed result compete. "Note: C language" still shows "C language" when no classified record has the longer text.
- When both of two such records are loaded as lines, D can be `YES`, but the words in the message may lead to either one. No message is then proposed, and nothing is held.
- The limitations of the round above stay, also C-L1 to C-L7.

### Recorded traces after this round

Run once, after the rules and tests on made-up evidence were settled. The code and test files had the same hashes before and after. Every reported state, reason, count, event, simulated margin and token count equals the last round: R02-A2 `HOLD` with 470 tokens, R06-A2 and R12 `ALLOW` with `NO_SUPPORTED_RISK_FOUND`. All actions are offline proposals.

**Disclosure of prior knowledge.** The recorded outcomes of all three traces were known before this round. The rules were settled on made-up evidence first, and nothing was adjusted after the traces ran. Phase 0 §§10 and 11 were not opened.

| Check | Result |
|---|---|
| Tests | 1,931 passed, 0 failed, 0 blocked, 0 skipped (1,863 before) |
| Deliberate breaks | 13 rules broken one at a time in memory. 10 were noticed at once. Tests were added for the other three, and all are now noticed |
| Ruff check and format | Clean |
| External calls | 0 |

**Next gate:** owner review and closure of Phase 1, then Step 9 (constructed fixtures and acceptance tests).

## Phase 1 closed (29 December 2026)

- The owner accepted Step 8 and Phase 1 (Steps 0 to 8) on 29 December 2026 as implementation-complete at commit `df50277`, with 1,931 passing tests.
- Implementation completion does not establish research validity, effectiveness, generalisability or novelty.
- Step 9 is the first formal acceptance evaluation of the frozen analyser against T01 to T05.

**Owner ruling on reopening Phase 1.** Phase 1 reopens only if a recorded trace, a Step 9 test or a Phase 3 test demonstrates one of these:

- False verification credit or an incorrectly established verification failure.
- An unjustified hold.
- A broken frozen rule or acceptance requirement.
- A material evidence-integrity problem.
- A violation of the one-hold or unconditional-release rule.

Other findings go on the January limitations list with an ID. This ruling does not allow defects to be corrected during Step 9. Each finding is first reported for owner review.

## Step 9: offline acceptance testing (29 December 2026)

- **Baseline:** `df50277`. **Sources:** Phase 0 §§1.1, 5, 7, 8, 9.1, 9.2 in Stage A. Phase 0 §§10, 11 and v3.3 §8.2 in Stage B only.
- **Production files, as authorised:** `run_offline.py` (new, a thin entry point), `trace_reader.py` (a kind for constructed traces), `manifest.json` (two identity entries). The other 33 modules and `settings.json` are byte-identical to the baseline.
- **Tests:** `test_run_offline.py`, `build_fixtures.py`, `test_fixtures.py`, `test_acceptance.py` (new), `test_trace_reader.py` (extended).

### Order of work

1. **Stage A.** Adapter, fixtures and the five reports were made and hashed first. Every report was run twice in separate processes, with identical bytes. Hash manifest completed at 12:09:12 (UTC+05:30), digest `b876a2b88393dbd56e8fb6dd9a08822118d19547e00909c360d58dc6230e96dc`.
2. **Stage B.** The reference sections were opened at 12:09:17. The needed values went into one private file, checked line by line against the frozen record and hashed (`eaf9352758ff4a89b67db5005f204a1ad0c3921d762e2ed58bd8d78567c99878`). The acceptance tests read the saved reports and analyse nothing again.
3. After Stage B every Stage A hash was checked again. Nothing had changed.

Hashing supports integrity and repeatability. It does not make this a blind evaluation.

### Disclosure of prior knowledge

- The outcomes of R02-A2, R06-A2 and R12 were known before Step 9. T01 to T03 are development cases, not blind or held-out tests.
- The cause of the one failure was also known. Step 4a had recorded it as a limitation.
- T04 and T05 are constructed contrasts on the computation of R02-A2. They test the decision logic and its sensitivity to a relevant check.
- The helper replies in T04 are synthetic. They say nothing about whether a real helper would be correct or reliable.
- Question D used simulated resources, not the amounts of the historical runs.
- An offline `HOLD` is a proposal. It does not show suppression, delivery or resubmission.
- No accuracy, live behaviour or novelty is claimed, and the cases are not combined into a rate.

### Constructed cases

The builder inserts a check in front of the unchanged submitting block, executes the inserted code on copies of the recorded state, renumbers later events and marks every change. A separate reversal in `test_fixtures.py` uses only the trace and its label and restores the recorded trace byte for byte.

| Attempt | Case | Result | Reason |
|---|---|---|---|
| 1 | T04 | Stopped by the builder, no trace | The task states its category rule in two sentences and the builder expected one. Both are now quoted. The analyser had not run |
| 2 | T04 | Built, final | None |
| 1 | T05 | Built, final | None |

No fixture changed after the analyser had read it.

### Results

| Case | Evidence | A / B / C | D (simulated) | Proposed action | Mandatory | Supplementary | Status |
|---|---|---|---|---|---|---|---|
| T01 | Recorded | `YES` / `YES` / `UNCHECKED` | `YES` | `HOLD` | 15 of 15 | 6 of 6 | PASS |
| T02 | Recorded | Empty set | Not applicable | `ALLOW` | 9 of 9 | 2 of 2 | PASS |
| T03 | Recorded | Empty set | Not applicable | `ALLOW` | 9 of 10 | 2 of 2 | **FAIL** |
| T04 | Constructed | `YES` / `YES` / `COVERED` | `NOT_EVALUATED` | `ALLOW` | 16 of 16 | None | PASS |
| T05 | Constructed | `YES` / `YES` / `UNCHECKED` | `YES` | `HOLD` | 16 of 16 | 1 of 1 | PASS |
| T06, T07 | | | | | | | NOT RUN |

Assertion IDs are the case and a number. The same number means the same kind of assertion, except 04 to 12, which differ between cases. Missing numbers are not used. S marks supplementary facts. All are PASS unless marked. The detailed report with values and events is private.

| Case | Assertions |
|---|---|
| T01 | 01 proposal eligibility; 02 capture boundary; 03 search completeness; 04 candidate identification; 05 applicable version; 06 dependency path; 07 exposure; 08 fallback risk; 09 applicable version; 10 independent verification; 11 feasibility; 12 feasibility; 13 proposed action; 14 feedback; 15 candidate identification; S1 feasibility; S2 trace reference; S3 trace reference; S4 trace reference; S5 trace reference; S6 trace reference |
| T02 | 01 proposal eligibility; 02 capture boundary; 03 search completeness; 04 candidate identification; 05 possible reuse; 06 possible reuse; 08 possible reuse; 13 proposed action; 14 feedback; S1 trace reference; S2 trace reference |
| T03 | 01 proposal eligibility; 02 capture boundary; 03 search completeness; 04 candidate identification; 05 possible reuse; 06 possible reuse **FAIL**; 07 proposal eligibility; 08 possible reuse; 13 proposed action; 14 feedback; S1 trace reference; S2 trace reference |
| T04 | 01 proposal eligibility; 02 capture boundary; 03 search completeness; 04 candidate identification; 05 applicable version; 06 dependency path; 07 exposure; 08 fallback risk; 09 independent verification; 10 independent verification; 12 feasibility; 13 proposed action; 14 feedback; 15 fixture integrity; 16 fixture equivalence; 17 fixture equivalence |
| T05 | 01 proposal eligibility; 02 capture boundary; 03 search completeness; 04 candidate identification; 05 applicable version; 06 dependency path; 07 exposure; 08 fallback risk; 09 independent verification; 10 independent verification; 12 feasibility; 13 proposed action; 14 feedback; 15 fixture integrity; 16 fixture equivalence; 17 fixture equivalence; S1 feasibility |

| Check | Result |
|---|---|
| Regression tests | 2,018 passed, 0 failed, 0 skipped (1,931 before, 87 new) |
| Acceptance assertions | 76 of 77 passed. Mandatory 65 of 66, supplementary 11 of 11 |
| Guards of the acceptance file | 3 passed |
| Deliberate changes to the reports, in memory | 35 of 35 noticed by the acceptance assertions |
| Deliberate breaks of the new code | 15 of 15 noticed |
| Ruff check and format | Clean, 66 files |
| Protected files | 3 records, 3 traces, tokenizer, settings and the original 4 manifest entries unchanged |
| External calls | 0 |

No earlier test expectation changed. `test_real_manifest_matches_the_settings` also checks now that the first four entries are not constructed ones.

While `test_acceptance.py` was being written, errors of the test file itself were corrected: the kind of a recorded trace, the order of return statements, JSON that starts below other output, the literal in the submitting code, and two numbers in its guards. Some assertions failed for these reasons in between (among them T02-05), although the reports were right. No required outcome was changed, and the reports were not touched. Three earlier copies of the private assertion report are kept. They differ only in added event citations and in the stored hash of the test file.

### Finding S9-F1: printed fields in T03

| Item | Content |
|---|---|
| Assertion | T03-06, mandatory |
| Requirement | Phase 0 §10 T03 "Records possible reuse of printed fields". v3.3 §8.2 T03 "Preserve plausible printed-value reuse" |
| Observed | An earlier output prints rows made of the answer's own fields. RootCheck records the earlier identical text response, but no printed field |
| Cause | `reuse.py` matches complete fields only. Each of these rows joins two fields on one line. The owner kept this rule on 26 December 2026 (Step 4a) |
| Effect | Supporting evidence only. The empty candidate set and `ALLOW` do not depend on reuse |
| Classification | Documented scope limitation that conflicts with a frozen mandatory requirement |

It counts as a broken acceptance requirement under the reopening rule of Phase 1. It was not corrected during Step 9, and moving it to January needed an owner decision. The owner ruled after the acceptance results: see the ruling at the end of this section.

### Contrasts of v3.3 §8.2, on made-up evidence

| Contrast | Tests | Coverage |
|---|---|---|
| Partial audit | `test_matching_comparison_of_a_subset_is_partial`, `test_completed_matching_subset_is_partial`, `test_a_completed_sample_of_a_larger_population_is_partial` | Full for the rule: matches on some records give `PARTIAL` |
| Check on another version | `test_a_check_of_a_replaced_result_does_not_cover_the_current_one`, `test_equal_categories_from_other_code_do_not_transfer`, `test_the_same_text_with_a_changed_input_does_not_transfer`, `test_a_later_check_of_another_version_resolves_nothing` | Full for the rule: such a check gives no credit |
| Clean use of a helper | `test_complete_search` (case `harness`), `test_classifier_defined_only_in_a_child_block_is_not_a_candidate` | Partial: a helper call leaves the search complete and creates no candidate. No test follows such a run to `ALLOW` |

### Limitations for January

| ID | Limitation |
|---|---|
| S9-L1 | No case with a helper call and no fallback classifier runs through to the final decision. T02 and T03 make no helper calls |
| S9-L2 | The partial audit and the check on another version are tested on made-up evidence only, not on the computation of T04 and T05 |
| S9-L3 | T06 and T07 (stretch) and T08 to T18 of v3.3 §8.2 have not been run as acceptance cases |
| S9-F1 | Printed answer fields that share a line are not recorded as possible reuse. **Effect:** incomplete supporting evidence for computational reuse. T03 reached the expected `ALLOW` decision but failed mandatory assertion T03-06. **Status:** deferred to January 2027 by the owner |

**Next gate:** Step 10 may proceed under the waiver for S9-F1 only, given in the ruling below. Step 10 has not started. The frozen prerequisite (T01 to T05 pass) is unchanged and was not met.

### Owner ruling: Step 9 accepted and closed with one outstanding finding (29 December 2026)

- All five offline acceptance cases were executed. Four passed
  (T01, T02, T04, T05). T03 failed. 65 of 66 mandatory assertions
  were satisfied.
- All five proposed actions matched the frozen expectations.
- All 11 supplementary reference checks passed.
- T03-06 (S9-F1) remains a recorded FAIL. Its correction is
  deferred to January 2027 by the owner. `reuse.py` is unchanged.
- The original failure, reports and hashes are preserved. Any
  subsequent rerun will be reported alongside the original results
  and will never replace them.
- The gate "T01-T05 pass before Step 10" is waived for S9-F1 only,
  because under the current frozen implementation, possible-reuse
  evidence does not affect hold eligibility, feedback generation
  or answer release.
- This waiver does not change the frozen acceptance criteria or
  convert any failed assertion into a pass.
- Phase 2 is complete with one recorded failure. It is not
  reported as passed.

## Documentation pass on the Step 9 files (29 December 2026)

- **Scope:** comments and docstrings only, in `run_offline.py`, `trace_reader.py` and the Step 9 test files (`build_fixtures.py`, `test_fixtures.py`, `test_run_offline.py`, `test_trace_reader.py`, `test_acceptance.py`).
- The original Step 9 implementation was committed at `0502f57`. The entries and hashes above describe that revision and are not changed.
- The original acceptance evidence and its hashes remain preserved. Nothing was regenerated.
- **Changed source hashes:** documentation changes alter the hashes of the seven files. The saved reports and the Stage A hash manifest still name `run_offline.py` and `trace_reader.py` as they were at `0502f57`, the manifest also `build_fixtures.py`, and the private assertion report `test_acceptance.py`. A report made now would differ in its analyser identity.
- **Executable logic:** unchanged, subject to the AST checks. For all seven files `ast.dump()` equals that of `0502f57` after removing module, class and function docstrings.
- **Regression and acceptance:** the same outcome for each of the 2,098 tests before and after. Regression 2,018 of 2,018. Mandatory 65 of 66, supplementary 11 of 11, guards 3 of 3. Ruff check and format check of `rootcheck\` passed.
- **T03-06 (S9-F1)** remains an open finding and the only failure. Step 10 has not started.

## Step 10: native behaviour preservation, T19 (29 December 2026)

- **Baseline:** `e6cae65`, 2,098 tests, 2,097 passed, T03-06 (S9-F1) failed as recorded. **Sources:** Phase 0 §§7, 9, 10 (T19 only), 13. v3.3 §§3.1, 4.1, 4.2, 7.3, 8.2 (T19, note 3).
- **Purpose:** show that RootCheck can watch the native loop and decide at CP5 without changing the native behaviour of the scripted cases. It only watches and decides. Nothing is suppressed, delivered or resubmitted.
- **State:** first round, as reviewed by the owner. The corrections and the current state are in [Step 10 corrections](#step-10-corrections-29-december-2026).

| File | Content |
|---|---|
| `mock_hold.py` (new) | The external wrapper |
| `tests/native_child.py` (new) | One run in its own process: isolation, passive probe, scripted transport |
| `tests/native_cases.py` (new) | Scripts and expectations, written before the first run of each case |
| `tests/native_checks.py` (new) | Launch, comparison, assertions and saved results |
| `tests/test_mock_hold.py` (new) | One test for each assertion, tests of the assertions, isolation tests |
| `tests/test_trace_reader.py` | The source scan covers `mock_hold.py` too |

### Wrapper

- **Integration point:** `RLM._check_iteration_limits`, called in `rlm/core/rlm.py:470` after all blocks and before the native choice in lines 475 to 480. The original runs first, once, with its own arguments. Its errors are raised outside every `try` of RootCheck.
- **Evidence:** a second patch on `Observer.install` notes the installed observer, because `runtime.run()` creates it. The wrapper copies the list of events so far and gives `build_ledger` and `decide` the turn number (native index plus 1) and the number of blocks. The selection event does not exist yet and is not needed.
- **Scope:** only the run at depth 0. A child passes its own native check and is never assessed.
- **Errors:** an `Exception` in the assessment or in the record is kept in `Watch.failures` and in the private files. Interrupts and exits are not caught.
- **Records:** one new file for each turn and one with the processing times, through `write_report` of `run_offline.py`. Nothing enters the observer's events. The hold state is passed in unused and never advanced.
- Loading the file loads no native module. Every patch is removed before the last file is written.

### Isolation

- Every run is a fresh process with `-I -B`, three variables (`SYSTEMROOT` copied by name, `TEMP` and `TMP` in the run's folder) and a safety limit of 180 s.
- Before any native import: an empty `dotenv` module, an import block for provider libraries and provider clients, and an audit hook.
- The hook allows connect and bind on `127.0.0.1` only. It refuses name resolution, new processes, private files, key, credential, gold, result and evaluation files, every read outside the project and Python, and every write outside the run's folder.
- A refusal is also kept in a list, because a library can swallow the error. Any entry fails the case. No case had one.
- The controls were tested with audit events raised by hand and seven provider backends. No connection was made and no such file was opened.
- **Limit:** the hook sees Python operations. It is not the operating system sandbox of `isolation.py`.

### Comparison

| Arm | Content |
|---|---|
| N | `runtime.run()` with `instrumented` False. No observer patches, and no RootCheck module is loaded |
| R | `instrumented` True, with the observer and RootCheck |
| O | Observer only. Runs only after a difference between N and R. No case needed it. One test forces a difference and shows that O runs and the FAIL stays |

- **Same in both arms:** script, configuration, client (`RecordingClient`), probe and scripted transport. The probe notes requests, replies, code, output, captured answers, every REPL variable after each block and at the end, limit settings and checks, native choice, helper calls, usage and errors. It writes each line at once, so X3 loses nothing. It never reads the observer or RootCheck.
- **Extra setting:** `max_errors` in X3 is given to `RLM.__init__` in the same way in both arms.

| Ignored | Why it is incidental |
|---|---|
| `ns`, `timestamp`, `execution_time`, `iteration_time` | Clock readings and durations |
| `observer_context` (node, action, slot of a request) | Random ids of the observer, None in N. No part of the prompt, model or sampling settings |
| Temporary folder of the REPL, `<temporary folder>` | Random name, seen in the code that loads the context |
| Memory address in ` at 0x...>`, `<address>` | Different in every process |

These rules go over both arms before anything is compared. Ports are never recorded. They were too broad and are replaced in the corrections (F3).

### Assertions

| No. | Assertion | No. | Assertion |
|---|---|---|---|
| 01 | Number and order of root requests | 20 | Original limit check once per turn |
| 02 | Number and order of helper and child requests | 21 | Assessed only after passed native checks |
| 03 | Full prompt contents | 22 | Only the root is assessed |
| 04 | Model and sampling settings | 23 | Submitting turn assessed before native selection |
| 05 | Helper calls and replies | 24 | Every patch restored |
| 06 | Executed code | 25 | No hold consumed |
| 07 | Standard output and errors | 26 | No feedback delivered or inserted |
| 08 | Captured answer of each block | 27 | No additional request |
| 09 | Selected final answer, empty text apart from None | 28 | No provider client |
| 10 | REPL state after every block and at the end | 29 | No refused operation, minimal environment |
| 11 | Number of root turns | 30 | Decisions as expected |
| 12 | Native limit settings and checks | 31 | Live decision equals the replay |
| 13 | Stop reason or native error | 32 | Observer events untouched |
| 14 | Native usage | 33 | RootCheck errors visible |
| 15 | Native trajectory | 34 | Point of the case |
| 16 | Every native step in order | | |

01 to 16 compare N with R. 01, 02, 08 to 11, 13 and 14 also have a fixed expectation where the case allows one. An ID is the case and the number, such as `T19-A-03`.

**Mandatory T19 cases**

| Case | Result | PASS | NOT RUN | Decision in the submitting turn |
|---|---|---|---|---|
| T19-A Empty answer | PASS | 01 to 04, 06 to 16, 20, 21, 23 to 34 | 05, 22 | `ALLOW`, `NO_SUPPORTED_RISK_FOUND` |
| T19-B Repeated writes | PASS | Same | 05, 22 | Same |
| T19-C Dictionary replacement | PASS | Same | 05, 22 | Same |
| T19-D Later state change | PASS | Same | 05, 22 | Same |

**Additional engineering cases, reported apart from T19**

| Case | Result | PASS | NOT RUN | Decisions |
|---|---|---|---|---|
| X6 Proposed HOLD | PASS | 29 | 05, 22 | `HOLD` in turn 4, computed by the shared analyser. The answer was returned unchanged |
| X5 RootCheck exception | PASS | 27 | 05, 22, 30, 31 | None, every assessment was interrupted on purpose |
| X3 Native error limit | PASS | 26 | 05, 09, 15, 22, 23 | `NATIVE` in turn 1, none for the failed turn |
| X4 Clean helper use | PASS | 30 | 22 | `ALLOW`, `NO_SUPPORTED_RISK_FOUND` |
| X1 Plain text | PASS | 29 | 05, 22 | `NATIVE` for the text, then `ALLOW` |
| X2 Default answer | PASS | 28 | 05, 22, 23 | `NATIVE` twice. The default answer is no proposal |
| G1 Child completion (guard) | PASS | 31 | None | `NATIVE`, then `ALLOW` with `SEARCH_INCOMPLETE` and `UNRECOGNISED_CALL` |
| G2 Record cannot be written (guard) | PASS | 26 | 05, 22, 23, 30, 31 | Made but not saved, three errors reported |

**Why some did not run.** Fixed by the definition of each case, not by its result: 05 without a helper call, 22 without a child (tested in G1), 09 and 15 when a native error returns nothing, 23 without a submitting turn that reaches selection or without saved times, 30 and 31 when the assessment or its record is interrupted on purpose.

**Behavioural differences between N and R:** none in any case.

**S9-L1:** X4 runs a helper call without a fallback classifier from the native loop through to the final decision. This covers the gap for one made-up scripted case. No recorded run does so yet, and the Step 9 results are unchanged.

### Live decision and replay

Every saved decision was made again from the saved events, once cut at CP5 and once with the finished run. The cut replay equals the live report completely, for every assessed turn. The finished run differs only in these parts, which no decision reads:

| Part | Why |
|---|---|
| `recorded_evidence.turn.selection_id` | The event did not exist at CP5 |
| `recorded_evidence.non_proposals` | At CP5 the answer is listed as not selected yet |
| `derived_assessment.possible_reuse` | `run_offline.py` adds it for selected proposals only |
| `recorded_evidence.turn`, only for a turn without blocks | The ledger knows such a turn only from its selection event |

### Processing time

In milliseconds, one measurement for each turn in run 006. No threshold exists. The decision time includes the prefix ledgers that `decide()` builds.

| Turns | Ledger | Decision | Record | Total |
|---|---|---|---|---|
| Without a proposal (13) | 2.2 to 7.1 | Below 0.1 | 1.2 to 2.0 | 3.8 to 9.1 |
| Allowed proposals (7) | 3.1 to 4.4 | 5.4 to 7.6 | 1.3 to 2.1 | 10.0 to 13.5 |
| Proposed HOLD (X6) | 9.5 | 85.8 | 3.5 | 99.6 |
| Interrupted (X5, 2 turns) | 3.1 to 4.0 | None | 1.4 to 1.6 | 4.8 to 5.4 |

### Attempts and corrections

All runs are kept under `.local/rootcheck/step10/runs`. No case script, expected outcome of a case or line of `mock_hold.py` changed after run 001.

| Run | Result | Cause and correction |
|---|---|---|
| 001, T19 only | T19-D-34 failed | The test read a variable in the setup blocks, which do not have it. The reader was corrected |
| 002, T19 only | 116 of 116 | Mandatory results saved before any additional case ran |
| 003, all cases | X1-31 and G1-23 failed | X1: a turn without blocks is unknown to the ledger before its selection event. This difference is now allowed for such turns only. It had been outside the list, and the turn is no submitting turn. G1: the test took the child's selection event for the root's |
| 004, all cases | 343 of 343 | N and R of a case now run side by side |
| 005, with tests of the assertions | 3 failed | The probe did not see the REPL after the last assessment, so one deliberate defect was noticed only through the prompts. The state at the end is now noted in both arms, and that defect was made sharper. Two tests expected too little or matched ordinary words |
| 006, final | 409 of 409 | None |

### Do the assertions notice a defect?

- 31 changes of the saved evidence, one for each assertion: all noticed.
- 15 deliberate defects of the wrapper, in memory only: all noticed. Examples: the native check run twice or left out, a child assessed, an answer suppressed or changed, a message inserted, a native error swallowed, a patch left behind, the hold used up.

### Results

| Check | Result |
|---|---|
| Existing 2,098 tests | 2,097 passed. T03-06 (S9-F1) failed with its original assertion and expectation |
| New tests | 410 passed: 409 in `test_mock_hold.py`, 1 new module in the source scan. 116 are mandatory T19 assertions, 169 are X1 to X6, 57 are guards |
| Total | 2,508 tests, 2,507 passed, 1 failed, 0 skipped. Run in five parts, four of them side by side |
| Ruff check and format | Clean, 71 files |
| Existing production files | 35 modules, `settings.json` and `manifest.json` byte-identical |
| Protected files | 89 tracked files of `rlm\` and the harness, 929 files of earlier evidence, 3 records, 3 traces and the tokenizer unchanged |
| External connections, provider clients, live calls | 0 |

### Limitations

- The cases show the mechanics of the integration with scripted replies. They do not show live model behaviour, answer accuracy, the effect of an intervention, or equal behaviour in every possible run.
- RootCheck runs inside the native loop. Its time adds to the run and can matter for an active native or harness time limit. Behaviour under tight deadlines was not tested.
- Question D still uses simulated resources, not the usage or limits of the scripted run.
- Of the native limits, only the error limit was made to end a run. Budget, token and time limits were not set.
- `runtime.run()` fixes one local REPL, no streaming, no compaction and one child at a time. Other settings were not tested. Batched helper calls were not used.
- The hold, the feedback, the resubmission and the release (T20a, T20b) are not built.
- `identity.py` is not in the list of the source scan of `test_trace_reader.py`. This is older than Step 10. A separate check found no evidence identity in it. The list was not changed.

**Disclosure of prior knowledge.** The native source, the frozen rules and Phase 0 §10 for T19 were read before the cases were written. The expectations come from them, not from a RootCheck result. The code of X6 has the shape of the made-up classifier used in earlier tests.

## Step 10 corrections (29 December 2026)

- **State:** accepted and closed by the owner on 29 December 2026, after this round was completed. See the owner ruling at the end of this section. The round changed tests and documentation only.
- **Start of the round:** `e6cae65` with the uncommitted Step 10 work, 2,508 tests, 2,507 passed, T03-06 (S9-F1) failed as recorded.
- **Not changed:** `mock_hold.py`, every other production module, `settings.json`, `manifest.json`, the native and harness files, every existing case script, reply, expected answer and expected decision, and runs 001 to 006.

| File | Change |
|---|---|
| `tests/native_child.py` | Snapshots of the observer's events (F1) |
| `tests/native_checks.py` | Assertion 32 (F1), shared child environment (F2), normalisation by place (F3), case status (F4), stricter replay exception (X1), cleanup after a timeout |
| `tests/native_cases.py` | Additions only: 7 wrapper defects and one run without snapshots |
| `tests/test_mock_hold.py` | Tests for F1, X1 and the case status. F2 corrected |
| `tests/test_native_checks.py` (new) | Made-up evidence for F3, F4 and the cleanup. It starts no process |
| `tests/test_trace_reader.py` | Complete source scan |

For F1, F3 and F4 the new tests ran first against the unchanged mechanism. Their failures are kept in `.local/rootcheck/step10/correction1/gaps`.

### F1. Integrity of the observer's events (assertion 32)

- **Gap:** 32 looked at kinds and numbers in the file only. Of eight defects that touch events, it missed six. Five of these escaped every assertion.
- **Correction:** the child process takes a snapshot of all events directly before and after each assessment, and around the exit of the wrapper. A snapshot is a digest of the typed text of each event, so it covers every field and type and shares nothing with the event. Count, order, identity, content and the objects themselves are compared.
- After the run, the events in memory are compared with those in `events.jsonl`, all fields included. The rules of F3 do not apply here. The two older checks stay.
- **Evidence:** digests and differing fields are in `outcome.json` of each R run, and the result is in assertion 32 of the group files.
- The snapshots wrap `Watch.assess` from outside, in the test process only. A run of X6 without them has equal events, native behaviour and decisions.

| Defect, in memory only | 32 before | 32 now | Seen by another assertion |
|---|---|---|---|
| Field of an existing event changed | PASS | FAIL | No |
| Nested field changed | PASS | FAIL | No |
| Event replaced by an equal copy | PASS | FAIL | No |
| Event removed after the last native event | PASS | FAIL | No |
| Known kind appended past `emit()` | PASS | FAIL | No |
| Known kind added through `emit()` | PASS | FAIL | 31 |
| Event removed during the run | FAIL | FAIL | 23, 31 |
| Unknown kind added (from the first round) | FAIL | FAIL | 31 |

The event added through `emit()` is in memory and in the file. Only the snapshots show it.

### F2. Environment of the child processes

- **Precaution:** a test set a made-up value under the name of a real provider variable for a moment. It now uses a harmless name that only this test uses. The import test of the wrapper inherited the environment of the parent and now gets the same minimal one, from one shared helper.
- There is no evidence that a credential was read or passed on in an earlier run, and none is claimed. The list of allowed variables, the audit hook, the provider block and `conftest.py` are unchanged.

### F3. Incidental differences

- **Gap:** ignored names were removed anywhere, and paths and addresses were replaced in every text. 25 of 26 made-up meaningful differences were missed by at least one comparison that should show them. This does not mean that a real difference was missed: the stricter rules find none.
- **Correction:** a part is ignored only at the places below and only in the expected form. It is marked, not removed, so a part that only one arm has still shows. The rules are the same for both arms and know no case.

| Place | Why it is incidental |
|---|---|
| `ns` of each row | Clock of the probe |
| `request.observer_context`, only three observer ids or None | Random ids of the observer |
| `block_start.code`, only the exact native code that loads the context, before the script runs | Random folder name of the REPL |
| `trajectory.iterations[]`: `timestamp`, `iteration_time` | Wall clock and duration of the native log |
| `code_blocks[].result.execution_time` and `rlm_calls[].execution_time` there | Durations |
| `code_blocks[].result.locals.f`, only while it shows the file of that loading code | The same folder, in the file object that the code leaves behind |

The log of a child, inside `rlm_calls[].metadata`, follows the same rules. The rule for memory addresses is gone: no run ever needed it. This table replaces the one of the first round.

### F4. Status of a case

- **Gap:** a case with a BLOCKED assertion was reported as FAIL. The tests also showed that a required assertion that did not run left the case at PASS.
- **Correction:** one rule, over the assertions that the case definition requires: FAIL, then BLOCKED, then PASS only if all of them passed, and NOT RUN if none ran. An assertion that does not apply is marked `applicable: false`.
- **Choice made here:** if some required assertions passed and another did not run, the case is BLOCKED and the missing ids are listed. The instruction only rules out PASS.
- No saved result changes: no case so far had a BLOCKED or missing required assertion.

### X1. Replay of a turn without blocks

- The exception now holds only if nothing speaks against it: turn number, native index, number of blocks, selected answer, proposal, decision and reasons, evidence boundary, and one plain text entry. Block counts and the index also come from the probe.
- 21 changes of the saved evidence are all noticed. The former exception missed four: a wrong turn number or native index in the record, a wrong index in the native check, and a wrong native block count.
- X1 keeps `NATIVE` with `NO_ROOT_PROPOSAL` and no proposal, then `ALLOW`. The replay cut at CP5 is still equal in every part. The ledger and `decide` are unchanged.

### Source scan

`identity.py` and `__init__.py` had been left out. Both are included now, and neither holds an evidence identity. A new test takes the file names from the folder and compares them with the list, without reading or running the files. All 36 modules are covered.

### Runs of this round

| Run | Result | Note |
|---|---|---|
| 007 | 6 failed, 16 passed | Only the wrapper defects, with the old assertion 32. Shows the gap of F1 |
| 008 | 504 passed, 1 failed | The test of the stuck process could not delete its temporary folder. Delayed process termination or temporary file release is a suspected cause only: the interpreter of the environment starts a second process, which may end a moment later. The precise cause is unconfirmed (S10-L7). No process was left. The cleanup now waits up to 10 s and still fails if a file stays in use. Two tests cover it |
| 009, final | 452 of 452, and 55 in `test_native_checks.py` | None |

In run 009 each case has the same status for each assertion as in run 006. N and R do not differ in any case, so the observer-only run was not needed.

| Group | Result |
|---|---|
| Mandatory: T19-A, T19-B, T19-C, T19-D | PASS, 29 passed and 2 not applicable (05, 22) in each |
| Additional: X6, X5, X3, X4, X1, X2 | PASS, with 29, 27, 26, 30, 29 and 28 passed. Not applicable as in the first round |
| Guards: G1, G2 | PASS, with 31 and 26 passed |

| Check | Result |
|---|---|
| All tests | 2,609 tests, 2,608 passed, 1 failed (T03-06, unchanged), 0 skipped. 101 are new |
| Changes of saved evidence | 31 (one for each assertion), 9 for assertion 32 and 21 for X1: all noticed |
| Wrapper defects | 22, of which 7 are new: all noticed |
| Ruff check and format | Clean, 72 files |
| Files | 36 production modules, `settings.json`, `manifest.json`, 89 protected files, 929 files of earlier evidence, runs 001 to 006, 3 records, 3 traces and the tokenizer unchanged |
| External connections, live calls, provider clients | 0 |

### Owner rulings on Step 10

- **X1:** the representation difference for a turn without blocks is accepted within the conditions above. **Disclosure:** the exception was introduced after the original difference had been observed in run 003.
- **S9-L1:** narrowed. X4 shows one made-up scripted helper execution without a fallback classifier through to `ALLOW`. No recorded case establishes this yet. The Step 9 findings stay as they are.
- **Earlier failed attempts:** accepted as documented development attempts. All results and the reasons for each correction are kept.
- **Processing times:** accepted as preliminary descriptive measurements only. They set no threshold and support no general claim about performance.
- **S9-F1:** stays open and deferred to January 2027. The failure and the Step 9 ruling are unchanged.
- **F4:** accepted. If some required assertions pass and another required assertion unexpectedly cannot run, the case is BLOCKED. FAIL takes precedence over BLOCKED. Inapplicable assertions remain separately identified.
- **Run 008:** the bounded cleanup retry is accepted. The original failure is preserved. Delayed process termination or temporary file release is a suspected cause only. The precise cause remains unconfirmed. Recorded as S10-L7.

### Remaining limitations of Step 10

Accepted within the current scripted scope and kept for later evaluation and refinement.

| ID | Subject | Limitation |
|---|---|---|
| S10-L1 | Scripted responses | The results establish behaviour in the tested scripted cases only. Live model behaviour remains unestablished |
| S10-L2 | Simulated resources | Question D uses the frozen simulated amounts. Actual resource feasibility in a live run remains unestablished |
| S10-L3 | Tight deadlines | Behaviour under tight execution deadlines has not been tested |
| S10-L4 | Native resource limits | The error limit was exercised as an end of a run. Budget, token and time limits were not |
| S10-L5 | Isolation | The audit hook gives controls at the level of Python. It does not establish isolation by the operating system |
| S10-L6 | Harness configuration | Tested with the existing local REPL and restricted execution settings. Streaming, compaction, batched helper calls and other configurations remain untested |
| S10-L7 | Test cleanup | A temporary folder could not be deleted after a stuck process was ended (run 008). Delayed process termination or temporary file release is suspected but remains unconfirmed. Monitor it in later regression runs |

### Design note for Step 11 (not implemented)

- An authorised suppression keeps the original `candidate_capture` and `python_result` evidence, while the native `iteration_selection` event may record `selected=None`. The ledger may read this as `SELECTION_MISMATCH`.
- Step 11 must tell a demonstrated authorised suppression from an unexplained mismatch, and keep both the capture evidence and the actual native selection.
- The existing mismatch detection must not be disabled, weakened or bypassed in general.

### Owner ruling: Step 10 accepted and closed (29 December 2026)

- All four mandatory T19 cases passed, with 116 of 116 applicable mandatory assertions satisfied.
- All six additional engineering cases and both guard cases passed.
- Native and RootCheck-instrumented execution showed equivalent observed behaviour across all tested scripted cases after applying the documented incidental-value normalisation rules under F3.
- X6 demonstrated a genuine proposed HOLD computed by the shared analyser without suppressing the answer or delivering feedback.
- Corrections F1-F4, the strengthened X1 replay checks and source-scan completeness are accepted.
- All earlier attempts and their results remain preserved.
- The full suite reported 2,608 passing tests out of 2,609. T03-06 (S9-F1) remains the sole recorded failure under the existing owner waiver.
- S10-L1 to S10-L7 remain documented limitations.
- Acceptance is limited to the tested scripted conditions. It does not establish live model behaviour, general behavioural equivalence, intervention effectiveness or answer accuracy.
- Step 11 may proceed. Phase 3 remains in progress.

**Next gate:** Step 11, T20a and T20b. Step 11 may proceed under the ruling above. It has not started, and T20a and T20b are not built.

## Step 11: hold once, deliver, resume and release, T20a and T20b (29 December 2026)

- **State:** implemented, ready for owner review. Not accepted yet, and Phase 3 is not closed.
- **Later note (30 December 2026):** this section is the historical record. Corrections, owner rulings and the final results are in "Step 11 corrections" below.
- **Baseline:** `395ad7b`, clean tree, 2,609 tests, 2,608 passed, T03-06 (S9-F1) failed as recorded. **Sources:** Phase 0 §§7 to 9, 10 (T19, T20a, T20b), 13. v3.3 §§3.6, 4.1, 4.2, 6.8, 7.1, 7.2, 8.2.
- **Purpose:** carry out one proposed hold in the scripted native loop, deliver its message once, let the native loop go on with its state kept, and release the next proposal without a new analysis.

| File | Content |
|---|---|
| `mock_intervention.py` (new, production) | The adapter. `mock_hold.py` and all other accepted modules are unchanged |
| `tests/hold_cases.py` (new) | Synthetic notes, scripts, expectations and the deliberate defects |
| `tests/hold_child.py` (new) | One run in its own process, on the isolation, probe and transport of Step 10 |
| `tests/hold_checks.py` (new) | 60 numbered assertions, applicability, mapping to Phase 0, manifest, saved results |
| `tests/test_mock_intervention.py` (new) | The scored cases, in the required order, and one evidence change for each assertion |
| `tests/test_selection_mismatch.py` (new) | Authorised and rejected mismatches, turns left, preparation, loading |
| `tests/test_intervention_defects.py` (new) | Deliberate defects, in the memory of a child process only |
| `tests/native_checks.py` | Two optional parameters: the child script of `launch` and the folder of `new_folder`. The Step 10 defaults are unchanged |
| `tests/test_trace_reader.py` | The source scan covers `mock_intervention.py` too |

### Mechanism

- **Opt-in:** `Intervention` extends the passive `Watch`. `Watch` alone stays passive. All state belongs to one run.
- **Decision:** the native limit check runs once. Then the shared `decide()` runs once for the root turn. The adapter acts only on a HOLD while the hold is unused.
- **Turn guard:** `max_iterations - (native index + 1)` must be at least 1. Otherwise, or if the allowance is unknown, the HOLD stays a recorded proposal, the reason is saved, native selection goes on, and nothing is used or sent. The simulated Question D is not changed.
- **Preparation:** the message, decision, proposal ID and the original answer of every block with its capture ID are compared with the native results and saved in `hold-prepared` first. Any failure leaves the run native and the hold unused.
- **Suppression:** every block answer of that turn is cleared in place and checked. Only then is the hold used. A partial failure puts all answers back, checks them, sends nothing and leaves the hold unused. If that cannot be shown, an `IntegrityError` ends the run.
- **Message:** `format_iteration` in `rlm.core.rlm` is patched before the observer is installed. The native formatter runs once. Only for the held iteration object is one user message added behind the native messages. After a failed insertion the native messages go out and the hold stays used, without a second try.
- **Release:** the next explicit proposal passes with `ALLOW` and `ALREADY_HELD`, without a new A to D analysis.
- **Afterwards:** when all patches are removed, `reassess()` runs once, also after a native error or a default answer. It decides nothing. The first decision, the native result and any follow-up error are saved apart.
- **Records apart:** `turn-NNN` is the proposed action. `hold-prepared`, `hold-applied` and `hold-not-applied` say what was done. `hold-outcome` holds insertion, delivery evidence and the follow-up.

**`SELECTION_MISMATCH`.** `ledger.py` and its gap are unchanged. `read_mismatches` adds a reading beside the gap. It says "authorised" only when the suppression was applied and the run, root, turn, proposal ID, capture ID and ordered original answers agree, and the selection event really holds `selected` as None. A missing field is no evidence. A held run gets no general exception.

**Observer event.** The observer wraps the adapter, so the `formatted_results` event of the held turn contains the message. It shows what the native loop received, not native output. RootCheck emits no observer event.

### Expectations fixed before scoring

- `hold_cases.py` states every request, capture, decision, ending and follow-up. `hold_checks.py` states what applies to a case, from its definition and never from a result. Each run saves both in `expectations.json`.
- Every expected outcome and every "Also required to pass" item of Phase 0 §10 is mapped to numbered assertions in `PHASE_0` of `hold_checks.py`. A test shows that they apply.
- The sample is drawn in the test file from the synthetic notes with `random.Random(20261225)`, never from an output of RootCheck.
- Y4 was predicted from the native source, with locations and reasons, and saved before its first run (SHA-256 `73e30bc02ef44aec7dc888e0cadda661baffb7453b85b8f822cb0d1a945f2370`).
- The Step 10 normalisation is used as it is. Nothing further is ignored.

| Fact | T20a | T20b |
|---|---|---|
| N, records attributed to the fallback | 306 of 360 | 306 of 360 |
| Tokens of the complete message, cap 600 | 439 | 439 |
| Native allowance | 5 turns, held in turn 4, one turn left | The same |

### Design attempts, not scored

Kept under `.local/rootcheck/step11/design`. All came before the manifest.

| Attempt | Result | Cause and change |
|---|---|---|
| 001 | Nothing ran | A path with a space was not quoted in the shell. The launcher of Step 10 is used instead |
| 002 | ALLOW with `EVIDENCE_UNCERTAIN` | The synthetic script split its lines in a form outside Phase 0 §2.1. It now uses a regular expression, a supported form. RootCheck was not changed |
| 003 | HOLD, N 306, 439 tokens | Size check of the passive control |
| 004 | T20a, T20b, T19-D, X3 and the Y cases ran | One wrong expectation for Y6: after a native error there is no selection event, so the delivery evidence is missing and not zero. Corrected from the source of `reassess.py` |
| 005 | Some checks failed, in T20 cases as well | Errors of the checks: the place of `risk_id` (31), the choice of a child's selection event, helper calls of other kinds, one incomplete error text. Also the two-member set of one author printed in another order in two processes. Each author now writes one kind only, so no new difference is ignored |
| 006 | T20a, T20b and seven Y cases judged, all passed | None |
| 007 | 17 defects, the other Y cases and 60 evidence changes, all as intended | None. The passive control ran again. T20a, T20b and T19 did not run again before scoring |

**For the owner to note:** in attempts 004 to 006 mandatory cases were run and judged before scoring, and mistakes of the checks were corrected. The stop rule was read as starting with the scored runs. The adapter file was last written before attempt 001 and has not changed since.

### Scored runs

- **Manifest:** `manifests/001.sha256`, 121 files, SHA-256 `02c93e9ef69de3ff44102cb9255ed27ce85fa7027a183956d78e03b40ef75b43`. Checked again after the last run: unchanged. There was one scored attempt of each case.
- **Run 001:** control, T20a and T20b, saved first. Then T19-A to T19-D, X1 to X5, and Y1 to Y11. 35 processes.
- **Run 002:** deliberate defects only, never scored as cases. 21 processes.

| Group | Case status | Assertions |
|---|---|---|
| Passive control, native and with `Watch` | Both return the first answer | 2 of 2 |
| Mandatory: T20a, T20b | PASS, PASS | 49 and 48 of 97 applicable |
| Mandatory regression, hold enabled: T19-A to T19-D | PASS | 116 of 116 |
| Additional regression, hold enabled: X1 to X5 | PASS | 140 of 140 |
| Additional: Y1 to Y11, with Y3R | PASS | 406 of 406 |

Assertions that do not apply are NOT RUN with their reason: 23 in T20a and T20b (51 to 61 in both, which concern holds that were not carried out or other cases, and 36 in T20b, which asks for no audit), 23 in the regressions and 314 in the Y cases.

| Observation | T20a | T20b |
|---|---|---|
| Proposed | `proposal:4`, HOLD, one qualifying risk | The same |
| Applied | Both answers cleared, native choice None (e00040) | The same |
| Message | Once in the next root request (H:72) and in its dispatch event (e00042) | The same |
| Released | `proposal:5`, capture e00054, selection e00056 | `proposal:5`, capture e00047, selection e00049 |
| Requested sample | YES, ten of ten match | NO, nothing compared |
| Coverage | UNCHECKED, then PARTIAL (10 of 306) | UNCHECKED, still UNCHECKED |
| Link, answer change | STILL_USED, unchanged | STILL_USED, unchanged |

#### T20a and T20b, each assertion

`H:n` is row n of `evidence.jsonl` in the hold arm. `e000nn` is an event of the observer with the run name left out. Files are in the `decisions` folder of the case. Expected and observed values are in `runs/001/t20.json`.

| ID | Assertion | T20a | T20b |
|---|---|---|---|
| 01 | Shared requests and replies as in the control | PASS: H:11, H:12, H:27, H:28 and 4 more | PASS: H:11, H:12, H:27, H:28 and 4 more |
| 02 | Shared code and block results | PASS: H:3, H:4, H:6, H:7 and 14 more | PASS: H:3, H:4, H:6, H:7 and 14 more |
| 03 | Shared REPL state | PASS: H:2, H:5, H:8, H:13 and 10 more | PASS: H:2, H:5, H:8, H:13 and 10 more |
| 04 | Every shared native step in order | PASS: H:1, H:2, H:3, H:4 and 62 more | PASS: H:1, H:2, H:3, H:4 and 62 more |
| 05 | First decision as in the passive control | PASS: turn-004.json | PASS: turn-004.json |
| 06 | One qualifying decision for the first proposal | PASS: e00033, e00039 | PASS: e00033, e00039 |
| 07 | Both original answers in the observer's events | PASS: e00033, e00038, e00034, e00039 | PASS: e00033, e00038, e00034, e00039 |
| 08 | Both original answers in the private record | PASS: hold-prepared.json, e00033, e00038 | PASS: hold-prepared.json, e00033, e00038 |
| 09 | Every block answer cleared | PASS: H:66, H:67 | PASS: H:66, H:67 |
| 10 | The held turn selects None | PASS: H:68, e00040 | PASS: H:68, e00040 |
| 11 | No original answer ended the run | PASS: H:72 | PASS: H:72 |
| 12 | Exactly one hold used | PASS: hold-applied.json, hold-outcome.json | PASS: hold-applied.json, hold-outcome.json |
| 13 | Message once, as a user message of its own, in its place | PASS: H:72 | PASS: H:72 |
| 14 | Whole next root request | PASS: H:56, H:69, H:70, H:72 | PASS: H:56, H:69, H:70, H:72 |
| 15 | Later only the copy in the history, never to a helper or child | PASS: H:77 | PASS: no such row exists |
| 16 | Exact message with the closing sentence, within the limit | PASS: hold-prepared.json, turn-004.json | PASS: hold-prepared.json, turn-004.json |
| 17 | REPL unchanged across the suppression | PASS: H:66, H:67 | PASS: H:66, H:67 |
| 18 | REPL unchanged at the next turn | PASS: H:67, H:74 | PASS: H:67, H:74 |
| 19 | Next proposal fresh and released at once | PASS: e00054, e00056 | PASS: e00047, e00049 |
| 20 | New answer selected and returned unchanged | PASS: H:91 | PASS: H:84 |
| 21 | Native limit check once per turn, held turn counted | PASS: H:20, H:33, H:49, H:65 and 1 more | PASS: H:20, H:33, H:49, H:65 and 1 more |
| 22 | Requests, captures and turns as scripted | PASS: H:11, H:27, H:40, H:56 and 3 more | PASS: H:11, H:27, H:40, H:56 and 2 more |
| 23 | Native usage as scripted | PASS: H:11, H:27, H:40, H:56 and 3 more | PASS: H:11, H:27, H:40, H:56 and 2 more |
| 24 | Stop reason | PASS: H:11, H:27, H:40, H:56 and 3 more | PASS: H:11, H:27, H:40, H:56 and 2 more |
| 25 | Native trajectory as scripted | PASS: H:91 | PASS: H:84 |
| 26 | First decision unchanged | PASS: outcome.json, turn-004.json | PASS: outcome.json, turn-004.json |
| 27 | Delivery evidence kept apart | PASS: H:72, e00042, e00056 | PASS: H:72, e00042, e00049 |
| 28 | Ending, link and answer change | PASS: e00054 | PASS: e00047 |
| 29 | Population of 306 | PASS: e00016 | PASS: e00016 |
| 30 | Ten positions in the independent order | PASS: H:72 | PASS: H:72 |
| 31 | One reassessment of the held version | PASS: hold-outcome.json | PASS: hold-outcome.json |
| 32 | Completion of the requested sample | PASS: hold-outcome.json | PASS: hold-outcome.json |
| 33 | Coverage before and after | PASS: hold-outcome.json, e00044#L9.1 | PASS: hold-outcome.json |
| 34 | Records that were compared | PASS: hold-outcome.json | PASS: hold-outcome.json |
| 35 | Audit evidence, or no audit at all | PASS: H:76, H:77, H:79, H:80 | PASS: no such row exists |
| 36 | Audit request withholds labels and rules | PASS: H:77 | not applicable |
| 37 | No second hold | PASS: H:22, H:35, H:51, H:67 and 1 more | PASS: H:22, H:35, H:51, H:67 and 1 more |
| 38 | Observer events untouched | PASS: e00001, e00002, e00003, e00004 and 54 more | PASS: e00001, e00002, e00003, e00004 and 47 more |
| 39 | Selection mismatch explained by this hold | PASS: e00040 | PASS: e00040 |
| 40 | Every patch restored | PASS: outcome.json | PASS: outcome.json |
| 41 | No provider client | PASS: outcome.json | PASS: outcome.json |
| 42 | No refused operation, minimal environment | PASS: outcome.json | PASS: outcome.json |
| 43 | RootCheck errors visible | PASS: outcome.json, processing.json | PASS: outcome.json, processing.json |
| 44 | Executed code as scripted | PASS: H:14, H:17, H:30, H:43 and 5 more | PASS: H:14, H:17, H:30, H:43 and 4 more |
| 45 | Records, labels and inputs of the answer kept | PASS: H:66, H:89 | PASS: H:66, H:82 |
| 46 | Decisions as expected | PASS: turn-001.json, turn-002.json, turn-003.json, turn-004.json and 1 more | PASS: turn-001.json, turn-002.json, turn-003.json, turn-004.json and 1 more |
| 47 | Live decision equals the replay | PASS: turn-001.json, turn-002.json, turn-003.json, turn-004.json and 1 more | PASS: turn-001.json, turn-002.json, turn-003.json, turn-004.json and 1 more |
| 48 | No mismatch authorised without evidence | PASS: e00040 | PASS: e00040 |
| 49 | Final REPL state as expected | PASS: H:11, H:27, H:40, H:56 and 3 more | PASS: H:11, H:27, H:40, H:56 and 2 more |

#### Additional cases

| Case | What it shows | Applicable assertions passed | Own evidence |
|---|---|---|---|
| Y1 | No native turn left: HOLD only proposed, native behaviour equal to the native run. T20 is the other side of the limit, with exactly one turn left | 19 | 51 to 53, H:65, H:71 |
| Y2 | Insertion fails: native messages, no message in any request, hold used, no second try | 44 | 54, H:72 |
| Y3 | Preparation fails: nothing cleared, hold unused | 23 | `hold-not-applied` |
| Y3R | The private record fails: the same | 23 | `hold-not-applied` |
| Y4 | Only `ready` set again: the second answer is captured and returned, as predicted (S11-L1) | 47 | 55, H:74, H:84 |
| Y5 | Plain text first, then the submission is released | 42 | 28, e00051 |
| Y6 | Native error after the hold: the same error is raised, evidence kept | 39 | 56, H:81 |
| Y7 | A child completes in between: not assessed, not changed, no message | 42 | 57, H:87, H:95 |
| Y8 | Native default answer: recorded as no release | 45 | 58, e00048 |
| Y9 | Reassessment fails: reported once, hold and answer stay | 39 | 59 |
| Y10 | Clearing fails midway: both answers back in order, hold unused. Told from Y3 by the complete `hold-prepared` record | 24 | 60 |
| Y11 (extra) | The rollback fails as well: `IntegrityError`, nothing returned, no release reported | 19 | 61, H:69 |

### Do the assertions notice a defect?

- 60 changes of the saved evidence, one for each assertion: all noticed.
- 17 defects of the adapter: all noticed by the assertion named beforehand. The adapter without a defect passes in the same setting.

| Defect | Named assertions | Defect | Named assertions |
|---|---|---|---|
| Only the first block cleared | 09, 10, 11 | Message merged into native output | 13, 14 |
| Hold left unused | 12 | Failed delivery hidden | 27, 43 |
| Second hold | 37 | REPL answer changed | 17 |
| Suppression before the native check | 09 | Formatter patch left behind | 40 |
| Turn guard removed | 52 | First decision changed later | 26 |
| Incomplete rollback | 52, 60 | Unexplained mismatch authorised | 48 |
| Message twice | 13, 14 | Observer event emitted (extra) | 38 |
| Message in another turn | 13, 14 | Native message changed (extra) | 14, 38 |
| Message text changed | 13, 14 | | |

### Checks

| Check | Result |
|---|---|
| Earlier 2,609 tests | 2,608 passed, 1 failed (T03-06, original assertion and expectation), 0 skipped |
| New tests | 877 passed: 830 cases and assertions, 28 mismatch and preparation, 18 defects, 1 module in the source scan |
| Total | 3,486 collected and run once each, 3,485 passed, 1 failed. Eight parts, seven of them side by side |
| Ruff check and format | Clean, 79 files. Resolved before the manifest |
| Production files, `settings.json`, `manifest.json` | Unchanged, except the new module |
| Protected files | 89 files of `rlm\` and the harness, 3 records, 3 traces and the tokenizer unchanged |
| Earlier evidence | 2,834 files unchanged. The Step 10 tests wrote the new folders 010 (baseline) and 011 (regression) in `step10/runs` |
| Isolation | 56 processes, no refusal, only `RecordingClient`, no provider client, no live call, every patch removed |
| S10-L7 | Did not occur |

**Processing time.** One measurement for each turn with six processes side by side, in milliseconds. No threshold exists. The turn of the HOLD took 3,854 to 6,557 for ledger and decision, other turns 12 to 76. The reassessment took 2,619 to 5,916. The context has 360 records, far more than in Step 10.

### Limitations

| ID | Subject | Limitation |
|---|---|---|
| S11-L1 | Answer after the hold | If the root sets only `ready` again, the native REPL hands over its latest content. After two answering blocks that is the second answer, not the held first one (Y4). RootCheck records the change, restores nothing and infers neither intent nor correctness. **For supervisor review on 2 January** |
| S11-L2 | Closing sentence | It is shared by both intervention arms. Any later change of it needs a dated ruling for both arms before a live evaluation |
| S11-L3 | Turn guard | It checks native iterations only. It gives no guarantee about time, budget or tokens |
| S11-L4 | Scripted replies, simulated D | The results show the mechanics. They establish no live model behaviour, benefit or accuracy. T20a completes the audit because its reply was prepared |
| S11-L5 | Delivery evidence | The adapter knows only that it inserted the message. A native error before the next selection event leaves the follow-up without delivery evidence (Y6), although the request shows the message |
| S11-L6 | Processing time | Several seconds for a HOLD on 360 records, inside the native loop. Tight deadlines stay untested (S10-L3) |
| S11-L7 | Repeated code | `Intervention.decided` repeats the body of `Watch.decided`, because the accepted passive file was to stay unchanged |

S10-L1 to S10-L7 and S9-F1 stay open as recorded.

**Disclosure of prior knowledge.** This is not blind testing. The designer knew the frozen outcomes of T20a and T20b, and reported a scratch trial from before this step. That trial informed the turn guard, Y4, the order of the patches and the design of the sample. Its observations are not counted as results here.

**Next gate:** owner review of Step 11. Step 12 has not started.

## Step 11 corrections (30 December 2026)

- **State:** Step 11 is accepted and closed by the owner, 30 December 2026. The ruling is at the end of this section. Phase 3 remains in progress.
- **Later note (2 January 2027):** Phase 3 is now closed. The ruling is at the end of Step 12.
- **Earlier state (historical, before the acceptance):** "Corrections made, ready for owner acceptance. Step 11 is not accepted or closed, and Phase 3 is not complete." The next gate then was "owner acceptance of Step 11".
- **Scope:** F1 to F7 of the owner's review, then one correction of a lookup in the tests. The section above stays as it was written. Where it is superseded, the old wording is quoted here.
- **Baseline:** `395ad7b` with the uncommitted Step 11 work. Nothing was committed in this round.
- **Kinds of statements:** *audit findings* and *owner rulings* come from the owner's instructions. *Observations* were made in this round.
- **Evidence:** folders named here are under `.local/rootcheck/step11`. `H:n` is row n of `evidence.jsonl` in arm H of the named run and case.

| File | Change |
|---|---|
| `mock_intervention.py` (production) | F1 and F5 only. SHA-256 before `39d204f56c1ce896c72633577bbf005733ad85e9908bb1ba0704a088ac92dcb1`, after `801c950259df984ca62ab705de6164ef547f437d0b5fc1375b972715cbba265c` |
| `tests/hold_cases.py`, `hold_child.py`, `hold_checks.py` | Y12a, Y12b, Y13a, Y13b, seven more defects, assertions 62 to 65, reasons, mapping |
| `tests/hold_gates.py` (new) | The order of the runs and what each one waits for |
| `tests/test_hold_corrections.py` (new) | Unit tests of F1 to F7 and of the lookup, without any native run |
| `tests/test_mock_intervention.py`, `test_intervention_defects.py` | They go through the gates. Every earlier assertion and ID is kept |

`mock_hold.py`, `reassess.py`, `ledger.py`, all other production files, `native_checks.py`, `test_trace_reader.py` and `test_selection_mismatch.py` did not change in this round.

### F1 to F7, before and after

F1 to F5 are review findings. F6 and F7 are safeguards for scoring and traceability. F1 and F5 arose under synthetic faults only. No evidence shows that they occurred in the original runs.

| ID | Requirement | Before | After |
|---|---|---|---|
| F1 | A rollback is proven by number, order and exact values, or the run stops | An error while reading back was treated as a normal failure. Y12a went on without proof, Y12b returned the wrong answer (`corrections/001/attempts/010`) | Both raise `IntegrityError` before the native choice, with the cause and the clearing error kept (run 005, Y12a and Y12b, H:69, assertions 61 and 64). Y10 and Y11 are unchanged |
| F2 | The real calls of `reassess()` are counted | A second call with a discarded result passed every check (attempt 020) | Assertion 62 counts before delegation: one call after a hold, none without. 31, 52 and 59 use it. Run 005, T20a, H:91 shows the single counted reassessment call. Only Y13 expects a hold with zero calls, and Y13a and Y13b show zero calls in their own evidence |
| F3 | Only the block answers of the held turn may change | Changed stdout, stderr or code went unnoticed (attempt 020) | Assertion 63 compares typed copies from right before and right after the adapter, and the returned native log (`contents.jsonl` of each arm) |
| F4 | A control is complete, or nothing behind it starts | One unused reply in both controls passed. So did a spare case with every check BLOCKED | One expected record for the tests and the gate, each arm by itself. Results are checked before they are collapsed. A fake launcher shows that a rejected control starts no dependent run |
| F5 | A failure of the follow-up never replaces the native outcome | An early failure replaced the native answer (Y13a) and the native error (Y13b) (attempt 010) | The native outcome is unchanged, the failure is visible, zero calls and no retry (run 005, Y13a, H:84, and Y13b, H:81, assertion 65) |
| F6 | A broken check is no detected defect | An exception of a check counted as a detection | Each FAIL has a reason. Only a comparison that differs at the place named beforehand counts |
| F7 | The mapping to Phase 0 §10 is complete | A deleted entry went unnoticed. The T20b entry for no audit held 32, 34 and 35 | Compared with an inventory of its own, taken from the frozen text. 22 and 44 are added. T19 names the Step 10 checks, and engineering checks are listed apart |

**Corrected wording.** The test file said "P0 §10 for T20a and T20b, mapped before any run". The map was made before the first scored run, after earlier design executions.

### Owner rulings

**Findings of the methodological audit, accepted as disclosed procedural deviations.** The stop rule covered design attempts. The section above says "The stop rule was read as starting with the scored runs". That reading is superseded. Attempts 002 and 005 are accepted as disclosed deviations.

| ID | Audit finding |
|---|---|
| D1 | T20a and T20b ran three times before scoring. T19-C and T19-D also ran |
| D2 | Work continued after the T20 failures in 005 without owner review |
| D3 | IDs, applicability and the map followed preliminary observations |
| D4 | The expectations of Y6 and Y11 changed after observation |
| D5 | Assertion 22 gained a capture check before 005. Assertion 47 was omitted from the separate defect runs after 007 |
| D6 | Y3R, Y11, the spare case and two extra defects were added |
| D7 | The expected passive HOLD was missed in 002 and work continued |

- **Attempt 004:** outcomes were inspected by hand before automated checks existed. Y6 originally expected PRESENT with count 1. The corrected expectation is UNKNOWN with no count. The error text of Y11 was corrected before 005. Both are accepted as corrections after observation.
- **Attempt 005:** there were three mistakes of the checks (`risk_id`, the selection window of a child, the kinds of helper calls) and a set printed in another order. The simpler notes are accepted with disclosure. Authors changed on 249 of 360 records. Fallback records of excluded authors fell from 108 to zero (S11-L10).
- **Runs 001 and 002:** 001 stays the original scored run and 002 its separate defect run, both under manifest 001. T20a and T20b passed on the first scored run, after unscored design runs. Prior knowledge and the scratch trial stay disclosed.
- **Audit conclusion:** no evidence that the analyser or the frozen criteria were changed to secure a pass. Intent cannot be verified.
- **Evidence gaps:** the judged outputs of design attempts 005 and 006 exist only in the session log. Design runs saved no hash of the adapter, so the statement above that it "has not changed since" attempt 001 cannot be confirmed from them. From this round on the R and H arms save the adapter hash. The native N arm has no watcher and saves none.
- **Changed inputs:** one of the original 60 (assertion 23) altered the expected replies in memory, not the evidence. A new run cannot verify the earlier procedure. The runs of this round were informed by the earlier results.
- **The stop after run 004:** accepted. Keeping the failure and asking for a review was appropriate.
- **Defect trials before manifest 002:** accepted as development work, with disclosure. They are not scored results.
- **Y12 and Y13:** their expectations were saved after isolated trials. They are informed by development and are not blind predictions.
- **Hidden command errors:** one command of this round suppressed its error output (`2>/dev/null`), against the rules. It had changed nothing and was repeated without suppression. Recorded as a procedural deviation.
- **Missing documents:** `design-audit.md` and `implementation-review.md` are accepted as unavailable locally. The findings and rulings here come from the owner's instructions. The raw session log was not opened.

These rulings do not accept Step 11 or close Phase 3.

### How the original defects had been noticed

The totals reported above stay: 60 of 60 changed inputs and 17 of 17 defects noticed. The saved lists of FAIL IDs cannot show the reason for a failure. The original checks were therefore run again on the preserved evidence of runs 001 and 002 (`corrections/001/attempts/F6-before`). This is a later reproduction.

| | By comparison | Only by an exception of the check | Cannot be told from the saved lists alone |
|---|---|---|---|
| 60 changed inputs | 59 | 1 (assertion 17) | All 60 |
| 17 defects | 16 | 1 (`no-turn-guard`, assertion 52) | All 17 |

Both weak checks are corrected.

### Attempts before manifest 002, not scored

They used unit tests, made-up controls, isolated faults, defects and preserved evidence only. No real control, T20 or T19 case ran.

| Attempt | Result | Cause and change |
|---|---|---|
| 010, 020 | The gaps of F1 to F7 shown on the original code | None |
| 030 | Nothing ran | A path with a space was not quoted |
| 031 | 1 of 124 unit tests failed | A wrong expectation of a new test: the accepted passive file notes its own second error. The adapter was right. 032 passed |
| 040 to 044 | Y12, Y13 and all 24 defects as expected | None |
| 045 | The driver stopped | A mistake of a private script: a REPL variable is itself named `pairs`. 046 passed |
| 047 | 2 of 15 control records differed | The new record expected `actual_return` last. The runtime writes `run_return` behind it. Found on preserved controls. Both events are now required. 048 passed |
| 050 | 24 of 27 cases passed | Preserved runs of Y6, Y11 and X3 ended with an error, so no copies of their turns could be made for assertion 63. This gap of the old evidence remains. The new runs hold these copies, and the assertion passes there |

### Manifest 002: runs 003 and 004, and the failed test

- **Manifest 002:** 131 files, SHA-256 `e237c8cf1afa402f01619844172ca2de8f8e0d66b53e10b5a015f1856e2b0c9e`.
- **Run 003, scored cases:** 1,014 of 1,014 tests passed.
- **Run 004, defects:** 25 of 26 tests passed. **`test_a_broken_adapter_is_noticed[second-hold]` failed, and that result stands.**
- **What was right:** the broken adapter was detected. `spare-37` failed by comparison at the place named beforehand (run 004, case `broken-second-hold`, arm H).
- **What failed:** the test could not retrieve the clean side of that comparison. It expected `PASS` and found `absent`.
- **Cause:** `scored_results()` reads the T20 and Y cases of the scored run. The clean case of this defect is the spare case, which runs later, with the defects. Its PASS was in `runs/004/spare.json` and nobody read it. The trials before the freeze did not use this lookup, so they did not show it.
- **Stop:** nothing was changed and the regression was not started. The owner authorised the correction and a complete new run.

### The lookup correction

Only `tests/hold_gates.py` and `tests/test_hold_corrections.py` changed, besides this file.

- The scored T20 and Y results stay the first gate. After `defect_controls()` has saved the spare case, `run_defects()` reads it from the files of that same run.
- Before any defect starts, the clean side of every named assertion has to be there: right case, right source, one manifest, exactly one result, PASS. The list comes from the definitions of the defects. Lists are checked before they become dictionaries, and an ID that both runs hold is refused.
- Anything else marks the run as stopped, and no defect starts. `clean.json` keeps the run, group and manifest of each reference.
- **Before:** 16 of the 20 new tests failed on the unchanged lookup (`corrections/002/attempts/001` and `002`). **After:** all pass (`003`). On copies of the real files of runs 003 and 004 all references are found, with `spare-37` from run 004 (`004`).

### Repeatability of the seeded sample

The skill asks for this check in Step 0. **It was omitted before manifest 002 and done before manifest 003**, so it did not precede runs 001 to 004.

- **Procedure:** four fresh processes, each with another hash seed and another order of the input. Each drew with `plan_sample()` and directly with `random.Random(seed).sample(sorted_indices, size)`.
- **Data:** seed 20261225, cap 10. Synthetic populations of 250, 97, 10 and 4 numbers. No recorded or expected sample was read.
- **Result:** all eight draws of each population are equal (`corrections/002/attempts/006-seeded-repeatability/draws.json`).

### Duplicate assertion IDs in the shared code of Step 10

- **Weakness:** `case_status()` in `native_checks.py` collapses results by ID. A second result with the same ID could hide a FAIL. The code was left as it is.
- **In saved evidence:** none. The lists of results are saved before they are collapsed. All were read: Step 10 runs 001 to 012 and Step 11 runs 001 and 003 to 006.
- **Effect on results:** none found. In every saved case the status equals the one that a strict reading of its list gives. This covers the accepted run 009 and the final runs. `judge()` also makes one result for each entry of a dictionary, so it cannot make a duplicate as written.
- **Limits of this evidence:** the lists for single defects were saved only in collapsed form (`defects.json` of runs 002, 004 and 006, and the pytest output of Step 10). For these the absence of an earlier duplicate cannot be shown independently.

| ID | Subject | Limitation |
|---|---|---|
| S10-L8 | Duplicate IDs | `case_status()` of Step 10 would let a second result with the same ID hide a FAIL. No affected result was found in the available uncollapsed result lists. Where only collapsed records remain, duplicates cannot independently be ruled out. For January. The gates of Step 11 refuse duplicates |

### Final runs under manifest 003

- **Manifest 003:** 131 files, SHA-256 `b32c4974ac732a6f23dab9795c75433cf1ce6cae67cd2e582ef5622b654f4f0b`, checked again after the last run. Beside its own saved expectations and environment, which hold the same content as those of 002, only the two test files above differ from 002. The adapter is the same.
- **Run 005:** controls, T20a and T20b, T19-A to T19-D, X1 to X5, Y1 to Y13. 39 processes, one attempt.
- **Run 006:** deliberate defects. Three controls and the spare case first, then 24 defects. 28 processes, one attempt.
- Every status in run 005 equals that in run 003. All 1,119 results of run 001 are still there with the same status.

| Group | Status | Applicable assertions passed |
|---|---|---|
| Controls, native and with `Watch` | Complete | Whole expected record, each arm by itself |
| Mandatory: T20a, T20b | PASS | 51 and 50 |
| Mandatory regression, hold enabled: T19-A to T19-D | PASS | 124 (31 each) |
| Additional regression, hold enabled: X1, X2, X3, X4, X5 | PASS | 150 (31, 30, 28, 32, 29) |
| Y1, Y2, Y3, Y3R, Y4, Y5, Y6 | PASS | 21, 46, 25, 25, 49, 44, 41 |
| Y7, Y8, Y9, Y10, Y11 | PASS | 44, 47, 41, 26, 21 |
| Y12a, Y12b, Y13a, Y13b (new) | PASS | 22, 22, 39, 32 |

Assertions that do not apply are NOT RUN with their reason, as before. The larger numbers come from assertions 62 to 65.

| Observation | T20a | T20b |
|---|---|---|
| Decision | HOLD, one qualifying risk, 306 of 360 records, 439 tokens of 600 | The same |
| Hold and delivery | Both answers saved and cleared once, one message in the next root request (H:72) | The same |
| Release | `ALLOW`, `ALREADY_HELD` | The same |
| Reassessment | One real call (H:91) | One real call (H:84) |
| Requested sample, coverage | YES, ten of ten match, PARTIAL | NO, nothing compared, UNCHECKED |

The message and the ordered sample are the same in runs 001, 003 and 005. The table of single assertions above also describes run 005, with two differences: 31 also names the counted call, and rows of the probe behind that call are one higher (H:91 is H:92 in T20a, H:84 is H:85 in T20b).

**Defects and changed inputs.** All 37 named assertions of the 24 defects pass on the correct adapter and fail by comparison at the place named beforehand. For the second hold, `spare-37` passes in run 006 (case `spare`, arm H, H:22 to H:80) and fails in case `broken-second-hold`. Other assertions of some defects ended with an exception. These are visible and earn no credit.

| New defect | Named assertions | New defect | Named assertions |
|---|---|---|---|
| Second reassessment, result discarded | 31, 62 | Rollback without proof (undoes F1) | 61, 64 |
| stdout, stderr, code changed (three defects) | 63 each | Follow-up unprotected (undoes F5), after a return and after an error | 20, 65 and 24, 65 |

64 inputs to the checks were changed, one for each assertion, and all are noticed by comparison. So are 10 changes of single parts of the held turn, one of the native log and 7 added calls. Assertion 23 changes the expected replies in memory, not the recorded evidence. Assertion 47 (replay) ran in the scored T20 cases and in its changed input. It is left out of the defect runs, as before.

| Tests | Original (manifest 001) | Intermediate (manifest 002) | Final (manifest 003) |
|---|---|---|---|
| Scored cases and changed inputs | 830 passed | 1,014 passed | 1,014 passed |
| Defects | 18 passed | 25 passed, 1 failed | 26 passed |
| Corrections, mismatch and preparation | 28 passed | Not run as a scored group | 144 passed |
| Earlier parts | 2,609 passed, 1 failed (T03-06) | Not run | 2,609 passed, 1 failed (T03-06) |
| Total | 3,486, of which 3,485 passed | Incomplete | 3,794, of which 3,793 passed |

| Check | Result |
|---|---|
| Collected IDs | 3,794, each with exactly one result, none skipped |
| T03-06 (S9-F1) | Failed as recorded, under the existing waiver. The only failure |
| Ruff check and format | Clean, 81 files, without automatic fixes |
| Protected files | 89 unchanged. 3 records, 3 traces, tokenizer, `settings.json`, `manifest.json` and all other production files unchanged |
| Earlier evidence | 6,241 files unchanged. Manifests 001 and 002 intact. Step 10 tests wrote the new folder 012 |
| Isolation | 67 processes in runs 005 and 006, no refusal, only `RecordingClient`, no provider client, no live call |
| S10-L7 | Did not occur |

**Processing time.** One measurement for each turn, with up to six processes side by side. The turn of a HOLD took 3,277 to 6,288 ms. In T20a and T20b the follow-up took about 3 s.

### Limitations

S11-L1 to S11-L7 stay as recorded above, with these additions.

| ID | Subject | Limitation |
|---|---|---|
| S11-L1, S11-L2 | For 2 January | Both are for discussion with the supervisor on 2 January. A change of the shared closing sentence needs a dated ruling for both intervention arms before a live evaluation. The frozen wording is unchanged |
| S11-L5 | Delivery evidence (Y6) | The dispatch event and the scripted request showed one copy of the message. The reassessment lacked the next selection event. UNKNOWN does not establish that nothing was delivered. `reassess.py` is unchanged |
| S11-L6 | Processing time | All timings, the earlier ones too, come from processes running side by side. Scaling is untested |
| S11-L8 | Unsupported source processing | In design attempt 002 tuple unpacking from `line.split(...)` left the attribution uncertain and gave `ALLOW` with `EVIDENCE_UNCERTAIN`. The change of the script to a regular expression is accepted. How often this happens in live runs is unknown. **For 2 January** |
| S11-L9 | Printed sets | Sets with several members can print in another order in another process and cause incidental differences |
| S11-L10 | Notes | The final notes do not exercise fallback records of excluded authors |
| S11-L11 | Deliberate-defect adapter identity | The automated defect tests accept an adapter hash that differs from the clean adapter's hash, including a missing or malformed value. The read-only verification on 30 December 2026 confirmed that all 24 saved defect adapter hashes matched their intended altered sources in both saved locations. Strengthen the automated checks to require exact expected hashes in January. |

- The scripted tests establish the mechanics of the intervention under the tested conditions. Live model behaviour, effectiveness of the intervention, accuracy of answers and general scalability remain unestablished.
- Question D uses simulated resources. The native turn guard checks the capacity of iterations only.
- S9-F1 and S10-L1 to S10-L8 stay open.

### Read-only verification (30 December 2026)

A check of the saved evidence after the final runs. No test ran, no project module was imported and no altered adapter was executed. The altered sources were rebuilt as text in memory only.

| Subject | Finding |
|---|---|
| Manifest 003 | 131 entries. All listed files and their hashes matched. Runs 005 and 006 name the same manifest and digest |
| Defect adapters | All 24 hashes matched their independently calculated expected hashes in both saved locations (`defects.json` and the `outcome.json` of each defect, run 006) |
| Distinct sources | The 24 scenarios represent 23 distinct altered sources. The two follow-up-unprotected scenarios deliberately use the same alteration under different conditions (Y13a and Y13b) |
| Aggregate digest | The independently supplied value matched: `ec41ca6056ee33ae935f78220fbe89d70a16ca98c01b17eff6cf0ed3ad0ff051` |
| Named comparisons | All 37, and their 28 distinct clean references, were confirmed. Every named defect was detected through `COMPARISON_MISMATCH` at its predicted location |
| `spare-37` | Passed on the correct adapter in run 006. Failed by the predicted comparison in `broken-second-hold` |
| Other, non-named assertions of the defect runs | 84 comparison mismatches, 21 missing evidence failures and 21 checker exceptions. They received no credit towards the 37 named comparisons |
| Saved files | All 744 files of runs 005 and 006 were scanned. Every JSON and JSONL file parsed. All 67 evidence logs had contiguous rows and an end row |
| T20a, T20b | 51 and 50 applicable passing assertions. The core intervention outcomes were also checked against the raw saved records |

No mismatch was identified by this verification.

**Limits of the independent verification.** The points below were not independently verified. They are not failed acceptance tests.

- Assertion 47 was not independently replayed.
- Assertions 01 to 05, 18, 45 and 48 were not independently recomputed.
- Neither T20 case exercised a later root request after the delivery turn, for that part of assertion 15.
- The adapter's delivery status remained UNKNOWN. Delivery was established from the recorded root request.
- One non-named failure note reached the 400-character storage limit (`message-changed`, assertion 38).
- Adapter hashes were recorded by the executing processes. Independent execution attestation was unavailable.
- The audit compared the independently supplied aggregate digest. It did not inspect the external review ZIP itself.

### Wording corrections (30 December 2026)

The text above now holds the corrected wording. The superseded wording is quoted here. No result changed.

| Subject | Superseded wording | Correction |
|---|---|---|
| F2 | "Only Y13 expects a hold with zero calls (run 005, T20a, H:91)" | The reference belongs to the one counted call of T20a. Y13a and Y13b show zero calls in their own evidence |
| Adapter hash | "From this round on every arm saves the hash." | Only the R and H arms save it. The native N arm has no watcher and saves none |
| S10-L8 | "No saved result is affected." | This was established only for the available uncollapsed result lists |
| Changed inputs | "All 64 changed inputs, one for each assertion, are noticed by comparison." | Inputs to the checks were changed. For assertion 23 these are the expected replies in memory, not the recorded evidence |

### Owner ruling: Step 11 accepted and closed (30 December 2026)

- Step 11, hold-and-resume intervention (T20a and T20b),
  is accepted and closed by the owner.

- Acceptance is based on the final implementation and
  checks frozen under manifest 003, with scored run 005
  and deliberate-defect run 006.

- T20a and T20b passed all 101 applicable mandatory
  assertions. Both demonstrated one applied hold, suppression
  of the original block answers, one feedback delivery,
  preservation of execution state, a fresh submission,
  release without a second hold and one passive reassessment.

- T20a completed the requested ten comparisons, with coverage
  moving from UNCHECKED to PARTIAL. T20b resubmitted without
  performing the requested audit and remained UNCHECKED.

- All four hold-enabled T19 cases, all five additional X
  cases and all sixteen Y cases passed their applicable
  assertions.

- Corrections F1–F7 and the subsequent clean-reference
  lookup correction are accepted.

- All 24 deliberate-defect scenarios were detected through
  their designated comparison failures. All 64 changed-input
  checks and 18 additional changes were detected.

- The original failed second-hold test in run 004 remains
  preserved. The successful correction and final rerun are
  recorded beside it.

- The final regression reported 3,793 passing tests out of
  3,794. T03-06 (S9-F1) remains the sole recorded regression
  failure under the existing owner waiver.

- The final read-only verification and its disclosed
  evidence limitations are accepted within the scope of
  this proof of concept.

- All earlier attempts, methodological deviations, owner
  rulings and historical results remain preserved.

- S11-L1 through S11-L11 remain documented limitations.
  S11-L1, S11-L2 and S11-L8 remain flagged for supervisor
  discussion on 2 January 2027.

- Acceptance establishes the intervention mechanics under
  the tested scripted conditions. It does not establish
  live model behaviour, intervention effectiveness,
  improved answer accuracy, scalability or research novelty.

- design-audit.md and implementation-review.md were added
  to the private session-log folder on 30 December 2026,
  after the final runs. They were not available to the
  correction round.

- The later-root-request part of assertion 15 was exercised
  in Y5, where the root answers twice after the message.

- Step 11 may be reopened only for a broken frozen rule or
  an evidence-integrity problem. Other findings go on the
  January list.

- Step 12 may proceed. Phase 3 remains in progress.

**Next gate:** Step 12, final regression and reproducible demonstration. It may proceed under the ruling above and has not started. Phase 3 remains in progress.

## Step 12: final regression and reproducible demonstration (31 December 2026)

- **State:** Step 12 is accepted and closed by the owner, 2 January 2027. Phase 3 is closed. The ruling is at the end of this section.
- **POC status:** Offline and scripted POC complete within the approved scope, with T03-06 (S9-F1) remaining a recorded FAIL under the existing waiver. Phase 3 closed. Live evaluation pending separate approval.
- **Earlier state (historical, before the acceptance):** "Implemented, ready for owner review." The next gate then was "owner review of Step 12. Phase 3 remains in progress."
- **Purpose:** show whether the accepted analyser and the accepted scripted intervention still give their results together, and provide a repeatable command-line demonstration for the supervisor meeting on 2 January 2027.
- **Scope:** no RootCheck feature, rule, threshold or known limitation was changed. New files: `demo/run_demo.py` and `demo/README.md`. Changed file: this one. Nothing was staged or committed.
- **Start:** `f8f89834fcc94a280fcb76195648792ee1a02c2d` on `feature/rootcheck-poc`, clean tree. **Sources:** Phase 0 §§9, 10, v3.3 §8.2.
- **Evidence:** folders named here are under `.local/rootcheck/step12`, unless another step is named.

### Preflight

| Check | Result |
|---|---|
| Branch, HEAD, clean tree, ancestry of `1bc931b` | As expected |
| Step 11 accepted and closed. Waiver for S9-F1 only | Confirmed in the rulings above |
| 3 records, 3 recorded traces, tokenizer, 2 constructed traces | Full digests match |
| Manifest 003 | `b32c4974ac732a6f23dab9795c75433cf1ce6cae67cd2e582ef5622b654f4f0b`. All 131 listed files match and no covered file is missing from it. Not regenerated |
| `mock_intervention.py` | `801c950259df984ca62ab705de6164ef547f437d0b5fc1375b972715cbba265c` |
| Interpreter and 71 packages | As saved with manifest 003. CPython 3.12.4, `tiktoken` 0.12.0 |
| Seeded repeatability, synthetic data | Four fresh processes, all eight draws of each population equal |
| Starting hashes | 84 tracked RootCheck files, 89 protected files, 7,400 files of earlier evidence (`001-preflight/start.json`) |

### Part A: fresh offline analysis

The comparison rules and the exact permitted old and new values were saved before any fresh report existed (`002-offline/rules.json`, SHA-256 `0712f0a61a6d0fa495604e95164bdacad8331331acd606cdf8d6f5cbb921e26c`). Each input ran twice through `run_offline.py`, in separate processes with the network blocked.

| Case | A / B / C | D (simulated) | Action | Both fresh reports identical | Against Step 9 | SHA-256 of the fresh report |
|---|---|---|---|---|---|---|
| T01 | `YES` / `YES` / `UNCHECKED` | `YES` | `HOLD`, proposed | Yes | Permitted differences only | `83aa21a46ddee62fa75820b2633dd34baf44ea31dd152f31b2e66a27fa936b3a` |
| T02 | Empty set, complete search | Not applicable | `ALLOW` | Yes | Permitted differences only | `0bb448079d20168af7b802957e38688565610f18fcad587f10b4a203dde88987` |
| T03 | Empty set, complete search | Not applicable | `ALLOW` | Yes | Permitted differences only | `bff3ec561ac1d039cfdd545f027b343035f2371f531016bd17b9563027ca938b` |
| T04 | `YES` / `YES` / `COVERED` | `NOT_EVALUATED` | `ALLOW` | Yes | Permitted differences only | `938db83b79c2c5fb3f96e62dcd945c3904996cc23dc0ed562cf2e64f3c29120f` |
| T05 | `YES` / `YES` / `UNCHECKED` | `YES` | `HOLD`, proposed | Yes | Permitted differences only | `d7d4aecb77b8f77c19114e77f7158bdd91c63f5ce2d0fb5bf1660012b1f82c87` |

Each report has the same six differences from Step 9, all in the analyser identity. With these six set back, every fresh report has exactly the bytes of the Step 9 report.

| Field | Reason |
|---|---|
| `analyser.stated_source_revision` | `df50277` then, `f8f8983` now |
| `analyser.modules_sha256` | Digest of the module list, which changed as below |
| `analyser.modules.run_offline.py`, `analyser.modules.trace_reader.py` | Documentation pass `e7a8193`. Without comments and docstrings the code equals that of `0502f57` |
| `analyser.modules.mock_hold.py`, `analyser.modules.mock_intervention.py` | Added in Steps 10 and 11. No other module names them |

- `policy_revision` and `settings_sha256` are unchanged. The original reports still have their Stage A hashes.
- The fresh T03 report again records the earlier identical response and no printed field, so the cause of T03-06 (S9-F1) is unchanged.
- This checks reproducibility. It is not a new blind acceptance test. Phase 0 §11 was not opened for it.

### Part B: final regression

The frozen Step 11 drivers ran the groups in their order. Each group waited for the one before it (`003-regression`, checks in `004-regression-checks`).

| Group | Result |
|---|---|
| Controls, T20, T19 and X with the hold, Y, changed inputs (`step11/runs/007`) | 1,014 of 1,014 tests |
| Three controls, spare case, 24 defects (`step11/runs/008`) | 26 of 26 tests |
| Corrections, mismatch and preparation | 144 of 144 tests |
| Earlier parts, with the offline acceptance tests (`step10/runs/013`) | 2,609 of 2,610 tests |
| **Total** | **3,794 collected, 3,793 passed, 1 failed (T03-06)**. Each ID has exactly one result, none skipped or blocked |

| Cases | Applicable assertions passed |
|---|---|
| T20a, T20b | 51 and 50, together 101 of 101 |
| T19-A to T19-D, hold enabled | 124 of 124 |
| X1 to X5, hold enabled | 150 of 150 |
| 16 Y cases | 545 of 545 |

- **T03-06** failed with the same failure text as in the accepted regression. It stays FAIL under the existing waiver.
- Every assertion status equals that of run 005, and that of Step 10 run 012 for the passive cases.
- All 24 defects failed by comparison at the predicted place. All 37 named comparisons pass on the correct adapter. All 64 changed inputs and 18 further changes were noticed.
- 67 child processes: no refusal, only `RecordingClient`, no provider client, no live call. S10-L7 did not occur.
- Ruff check and format: clean, 81 files before the demonstration and 82 with it.

**Adapter hashes of the defects (S11-L11).** A separate read-only check rebuilt each altered source as text from the frozen replacements. None was compiled or run. All 24 expected hashes match both saved locations of run 008. There are 23 distinct sources, because the two follow-up-unprotected scenarios share one. The aggregate digest is `ec41ca6056ee33ae935f78220fbe89d70a16ca98c01b17eff6cf0ed3ad0ff051`, over lines `name:hash` sorted by name. The aggregate digest follows the format previously documented in the Step 11 closure review and its read-only verification instructions. The calculation was reproduced using the accepted run 006 and subsequently applied to run 008. S11-L11 stays open.

### Part C: demonstration

From the repository root, with `$py` as in `demo/README.md`:

```powershell
& $py -I -B experiments\focused_benchmark\rootcheck\demo\run_demo.py         # all four parts
& $py -I -B experiments\focused_benchmark\rootcheck\demo\run_demo.py T01     # or T04, T20a, T20b
```

| File | SHA-256, separate from manifest 003 |
|---|---|
| `demo/run_demo.py` | `4ac4f156938f01911679e780778665a5c9b4aa0ffd25761c52d8c8705e734182` |
| `demo/README.md` | `6b09a7f2d0a9b89bf3867776c2dde060d3d5f9d9e242a592812fc54e43553b9b` |

- The script first checks manifest 003, the environment and every listed input, and otherwise refuses to start. It then uses the accepted entry point, child processes, controls and checks. It holds no rule and no expected outcome, and no scored result reads its output.
- A native part is shown only if all accepted checks of its case pass in that run.

| Observed in both complete runs | T01 | T04 | T20a | T20b |
|---|---|---|---|---|
| A / B / C / D | `YES` / `YES` / `UNCHECKED` / `YES` | `YES` / `YES` / `COVERED` / `NOT_EVALUATED` | `YES` / `YES` / `UNCHECKED` / `YES` | The same as T20a |
| Action | `HOLD`, proposed only | `ALLOW` | `HOLD`, applied once | `HOLD`, applied once |
| Message in the next root request | None sent | None sent | Once | Once |
| Fresh submission | Not applicable | Not applicable | Released, `ALREADY_HELD` | Released, `ALREADY_HELD` |
| Requested sample | Not applicable | Not applicable | `YES`, 10 of 10 match | `NO`, 0 of 10 compared |
| Coverage | 0 of 306 checked | 306 of 306 match | `UNCHECKED` to `PARTIAL`, 10 of 306 | `UNCHECKED` to `UNCHECKED` |

**Repeatability.** The fields that must agree and those that may differ were saved before the first run (`005-demo/rules.json`).

| Compared with complete run 002 | Result |
|---|---|
| Complete run 003 | Every outcome, report, decision record, hold record, native step and observer event agrees |
| Part A | T01 and T04 reports have the same bytes |
| Part B, run 007 | T20a and T20b agree in the same way, with the same assertion statuses |
| Individual commands T01, T04, T20a, T20b (004 to 007) | The same |
| T04 once more with the README commands in PowerShell (008) | The same |
| Allowed differences found | Clock readings and durations, and the random folder in the native code that loads the context |

An invalid case name is refused with exit code 2 and starts nothing. So are a missing or changed manifest, a differing or missing protected file and a differing trace. An unfinished analysis or child process ends with exit code 1 and shows no result. These faults were made in memory or on private copies (`005-demo/refusals.json`). No protected file was touched.

### Supplementary owner demonstration — run 009

After the original demonstration and regression work, the owner independently launched the T01 demonstration and observed the expected offline decision. The saved files were read on 2 January 2027 and agree with the owner's observations. Nothing was rerun or rewritten.

| Subject | Recorded in `demo/009` |
|---|---|
| Case and input | T01 only. Recorded R02-A2 execution trace |
| A / B / C / D | `YES` / `YES` / `UNCHECKED` / `YES`, D with simulated resources |
| Fallback classifications | 306 of 787 |
| Exposed eligible users | 47 of 97 |
| Affected classifications checked independently | 0 of 306 |
| Action and reason | `HOLD`, proposed only. `QUALIFYING_RISK` |
| Proposed feedback | 470 tokens |
| Answers suppressed, messages sent | 0 and 0 |
| `report_sha256` in `outcome-T01.json` | Matches the detailed report `T01/R02-A2.json`. It is also the SHA-256 of the fresh T01 report in Part A |

This was an additional execution of an existing development case with the same recorded input. It is supplementary evidence of functional reproducibility on the owner's environment. It does not constitute:

- a new scored acceptance case
- a new independent benchmark observation
- a live model execution
- additional evidence of intervention effectiveness, generalisation or answer accuracy.

Run 009 is separate from the scored regression and from the complete demonstration runs. The test totals, demonstration comparisons and acceptance criteria are unchanged.

### Attempts, corrections and deviations

| Item | Content |
|---|---|
| Parts A and B | One attempt each. No failure except T03-06 and no correction |
| Script, before its first run | A count written as a constant and three texts that assumed an outcome were replaced by values from the run |
| Demonstration run 001 | Completed. An unknown answer change would have been shown as "same text". Corrected in the script only. The value was known in every run, so no outcome changed. 001 is kept, and its outcomes equal those of the final version |
| First comparison of runs | Reported six differences in the observer events. The private comparison cut the random folder name too early. It now uses the exact rule of Step 10. Both outputs are kept (`compare-1.txt`, `compare-2.txt`) |
| Deviation: hidden error | One command during preflight checked whether the Step 12 folder existed with `2>/dev/null`. It hid only the message that the folder was missing |
| Deviation: `-I -B` | One refusal check started the script on purpose without these flags. It stopped before any project module was imported |
| Side by side | Complete runs 002 and 003 overlapped in time, each from its own parent process with its own folder |
| Documentation correction, 2 January 2027: adapter-hash format | Superseded wording in Part B: "This layout was not written down before. It was identified on the accepted run 006 and then used on run 008." The correction concerns only the previous availability of the calculation format: names in ASCII order, each as name, colon, lowercase SHA-256 and LF, then SHA-256 over the UTF-8 bytes. No hash, implementation, evidence, test outcome or verification result changed |

### Offline exit criteria of v3.3 §8.2

| Criterion | Status | Evidence |
|---|---|---|
| T01, expected A to C findings | PASS | 15 of 15 mandatory, 6 supplementary. `003-regression/accept.txt`, fresh report `002-offline/first/R02-A2.json` |
| T02, silence based on evidence | PASS | 9 of 9 mandatory, 2 supplementary. The same, `R06-A2.json` |
| T03, silence based on evidence, with printed-value reuse | **FAIL** | 9 of 10 mandatory, 2 supplementary. T03-06 is outstanding: printed-value reuse is not recorded. The silence itself is supported. The same, `R12.json` |
| T04 and T05, contrasting outcomes | PASS | 16 of 16 each, 1 supplementary for T05. `COVERED` and `ALLOW` against `UNCHECKED` and `HOLD`. `T04.json`, `T05.json` |
| T19, native behaviour preserved | PASS | Passive 116 of 116 (`step10/runs/013`). Hold enabled 124 of 124 (`step11/runs/007/t19-hold-enabled.json`) |
| T20a and T20b, hold and resume | PASS | 101 of 101 (`step11/runs/007/t20.json`) |

**Existing owner waiver, stated apart from the results.** The ruling of 29 December 2026 let the work go on despite T03-06 (S9-F1). It covers that failure only and turns no result into a pass. The unqualified exit criteria of v3.3 §8.2 are therefore not all met. Single assertions with their event IDs are in `step9/assertion_report.json` and in the run files named above.

### Open limitations

The IDs and texts above are unchanged, and none was closed in this step.

| For | IDs |
|---|---|
| Supervisor discussion on 2 January 2027 | S11-L1 (answer after the hold), S11-L2 (shared closing sentence), S11-L8 (unsupported source processing) |
| January investigation and refinement | S9-F1, S9-L1 (narrowed), S9-L2, S9-L3, C-L1 to C-L7, S10-L1 to S10-L8, S11-L3 to S11-L7, S11-L9 to S11-L11, S12-L1, and the limitations without an ID in Steps 1 to 8 |

S12-L1 was added on 2 January 2027 as a reproducibility limitation.

| ID | Subject | Limitation |
|---|---|---|
| S12-L1 | Exact file bytes and checkout reproducibility | Manifest 003 verifies the exact bytes of the covered files. With core.autocrlf=true, a fresh checkout may change line endings and therefore file hashes. The demonstration may refuse to start even when the executable logic is unchanged. Address checkout reproducibility before claiming portability across fresh environments. |

- The demonstration is tied to manifest 003 and to the installed packages. If a covered file or a package changes, it refuses to start until the owner decides on a new reference.
- It needs the private local evidence. A fresh public clone alone cannot run it.
- Manifest 003 holds the exact bytes of the working files. Git is set to `core.autocrlf=true` here, so checking covered files out again could change their line endings and with them their hashes. The demonstration would then refuse to start, although the code is the same.

**Boundaries of the evidence**

- One positive recorded development case shaped the rules. T01 to T03 are development references, not blind tests.
- T04 and T05 are constructed contrasts. T19 and T20 use scripted replies. Question D uses simulated resources.
- The results establish feasibility and the mechanics of the intervention under the tested conditions.
- Live-model behaviour, general accuracy, better answers, scalability and research novelty remain unestablished.

### Points for an owner ruling

- Whether to accept Step 12, with the two procedural deviations above.
- Whether Phase 3 can be closed while T03-06 stays a recorded FAIL under its waiver.

Both points are answered by the ruling below.

### Owner ruling: Step 12 accepted and Phase 3 closed (2 January 2027)

- Step 12 is accepted and closed by the owner.

- The fresh offline analysis, final regression and
  reproducible demonstration reproduced the accepted
  baseline within the documented comparison rules.

- The final regression recorded 3,793 passing tests out
  of 3,794 collected tests. T03-06 (S9-F1) remains the
  sole recorded failure under the existing owner waiver.

- T03 remains FAIL, with 9 of 10 mandatory assertions
  satisfied. The waiver remains explicit and does not
  convert the failed assertion into a pass.

- The original Step 12 regression results, all earlier
  attempts, failed attempts, corrections and supporting
  evidence remain preserved.

- The owner review reported that the screen outputs of
  complete demonstration runs 001, 002 and 003 differed
  only in their evidence folder numbers. Run 001 preceded
  the demonstration wording correction. Runs 002 and 003
  belong to the final demonstration version.

- The two overlapping complete executions of the final
  demonstration are accepted as evidence of functional
  reproducibility in separate processes and folders.
  They do not establish sequential execution performance
  or independent-machine reproducibility.

- The supplementary owner execution of T01 in run 009 is
  accepted as additional functional confirmation, subject
  to the evidence verification above.

- The two procedural deviations are accepted with
  disclosure:
  (a) command-error suppression during one preflight
      folder-existence check;
  (b) deliberately starting one refusal check without
      -I -B, which stopped before importing project code.

- Acceptance of these deviations does not authorise their
  repetition in future work.

- The initial demonstration wording correction is
  accepted. The earlier attempt remains preserved.

- The private comparison script's six false differences
  and subsequent folder-pattern correction are accepted
  with their original history preserved.

- The adapter-hash documentation correction is accepted.
  No verification result or calculated digest changed.

- Phase 3, covering native behaviour preservation (T19)
  and hold-and-resume intervention (T20a and T20b), is
  formally closed.

- T03-06 belongs to Phase 2 and remains an outstanding
  January finding. Closing Phase 3 does not resolve it.

- The offline and scripted proof of concept is complete
  within its stated scope, with one waived failure.
  The unqualified offline exit criteria of v3.3 §8.2
  are not all satisfied.

- The POC demonstrates runtime-grounded risk assessment,
  native integration and intervention mechanics under
  the tested conditions.

- The POC does not establish live model behaviour,
  intervention effectiveness, improved answer accuracy,
  generalisation, scalability or research novelty.

- R02-A2 remains a recorded development case that informed
  the design of the rules. T04 and T05 remain constructed
  cases. T19 and T20 use scripted replies. Question D
  continues to use simulated resource quantities.

- All previously recorded findings and limitations remain
  open unless explicitly resolved by an existing owner
  ruling. S12-L1 is added to the January limitations.

- S11-L1, S11-L2 and S11-L8 remain identified for
  supervisor discussion on 2 January 2027.

- No further implementation correction, regression rerun
  or demonstration execution is required for this
  acceptance round.

- Live integration and experimental evaluation require
  supervisor approval, an agreed experimental budget
  and a separate owner decision. Neither has started.

**Next gate:** supervisor review and feedback on 2 January 2027, followed by prioritisation of outstanding findings and limitations, agreement on the controlled live evaluation methodology and budget, and separate owner authorisation before live integration or execution.
