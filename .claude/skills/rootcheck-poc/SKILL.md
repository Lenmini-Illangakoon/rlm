---
name: rootcheck-poc
description: Build, test and demonstrate the offline RootCheck readiness analyser and scripted native RLM intervention in Phases 1–3. Use for RootCheck implementation, regression tests and mock integration in this project. Supersedes the older rootcheck guide.
---

# RootCheck POC

> Implement the complete research contribution within the frozen scope. Trace the proposed answer to the result version it used, identify a supported risk, and establish whether an independent check covered that same result, version, risk and scope. Demonstrate each decision with executable tests and event evidence. Matching the expected HOLD or ALLOW alone earns no pass.

## 1. Project context and contribution

*RootCheck: A Runtime-Grounded Approach to Validating Execution Strategies in Recursive Language Models.*

The root runs Python in a persistent REPL, may call helpers and proposes an answer. In R02-A2, fallback classifications fed the eligibility computation without a recorded independent check of that risk. Keep origin, dependency, verification and correctness separate.

> RootCheck is a runtime-grounded verification-readiness analyser that determines whether an answer-relevant intermediate result carries an unresolved verification risk for its applicable version.

> RootCheck does not need to establish that the root made a wrong move. It needs to establish that there is sufficient observable evidence to justify additional verification before accepting the answer.

**Core.** Implement version-aware verification readiness, especially Questions A and C. The research direction is P1 + A, supported by scoped P2-p + E through the ledger and dependency tracing. Frequency, a missing check or a familiar trace shape alone cannot justify intervention.

**Scope.** Root only, risk type (i) only, fallback classification in supported root-written Python. Implement all four questions, selective intervention and passive reassessment. One positive case shaped the rules. Passing these cases would demonstrate feasibility on these inputs only. General accuracy, recurrence, answer improvement and novelty remain unestablished.

## 2. Sources and precedence

Work from the repository root. `FB` denotes `experiments\focused_benchmark`. The following files live under `FB\.local\review\`.

| Role | File | Expected SHA-256 |
|---|---|---|
| Active Phase 0 specification | `rootcheck-phase0-record-20261225-amended2.md` | `53393c6969ec2f45897dc1b72df740dc67d18fe0e1bb3c57883a8309f09bbb62` |
| Design baseline v3.3 | `rootcheck-components-report-20261225.md` | `4e8654c91fee8ae264415b928ccc9e8c75c79b0a21e46d290d0399dc91d0aed9` |
| Original Phase 0, historical only | `rootcheck-phase0-record-20261225.md` | `159d952a48ae56b7e3cac9f4bd1bf9e6b79313ca309559a63aebf38cb72169f0` |

Verify hashes before reading. Never use the superseded `-amended1` copy, whose text is damaged. Use amended Phase 0 for settings and acceptance, v3.3 for method and behaviour, and this guide for workflow. The §13 amendments govern the interpreter version (§12) and the meaning of "network calls" (§1.3). Follow §6 below for restricted sections. Stop affected work and report any other substantive conflict. Never silently change a research decision.

Background on request only includes `FB\DECISION_RULES.md` and the review records `matrix-1-consolidated-20261222.md`, `matrix-2-consolidated-20261224.md` and `focused-novelty-investigation-20261224.md`.

## 3. Hard rules and preflight

- Work on `feature/rootcheck-poc`, based on `1bc931b` (tag `focused-benchmark-pilot-v1.8`). The tag pins configuration and source references. Preserve existing work. No upstream sync, dependency changes or Git mutations. The owner types every commit, tag and push. Run read-only Git, tests and lint only as authorised. Request missing permission for the affected step.
- Edit implementation files only in `FB\rootcheck\`. Write generated evidence and private fixtures under `FB\.local\rootcheck\`, outside version control. Protect `rlm\`, `vendor\`, existing harness files, original evidence and frozen records. Never write to `.local\review\`.
- Never open gold, `result.json`, `evaluation.json`, scores or credentials. Count `sk-or-` matches before quoting output. Withhold output on any match. Respect academic disclosure requirements. Never invent evidence or write the owner's judgements.
- No external networking, downloads, provider calls, verifier models or training. Block external destinations before startup. Install scripted root and helper clients before the native loop creates its clients. Never create a live provider client, and never treat `live_enabled` in `config.json` as permission. Only Phase 3 may use the native loop's own `127.0.0.1` connection between local scripted components (Phase 0 §13). Fail on any other connection or provider access.
- Use the approved interpreter with `-I -B` for Python commands. Never use the repository `.venv`, bare Python or `uv run`. Limit Ruff to `FB\rootcheck\`.

```powershell
$py = 'D:\iit\4th Year\FYP\RLM\envs\rootcheck-py312\Scripts\python.exe'
$env:TIKTOKEN_CACHE_DIR = (Resolve-Path 'experiments\focused_benchmark\.local\tokenizer').Path
```

**Step 0.** When authorised, record `git branch --show-current`, `git rev-parse HEAD` and `git status --short`. Confirm the branch and baseline ancestry. Stop for unexpected protected changes. Verify all three records and the three trace hashes in Phase 0 §1.1. Confirm CPython 3.12.4 and `tiktoken` 0.12.0. Hash the §8 cache file before loading it. Expect `446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d`. On mismatch stop, because `tiktoken` would delete the file and try to download it. Then load `o200k_base` offline. Check seeded repeatability on synthetic data. Reserve the recorded sample comparison for acceptance testing. Stop on mismatch. Mark missing prerequisites `BLOCKED` and report the reason.

## 4. Shared algorithm and integration

Follow v3.3 §§3–7 and Phase 0 §§2–8. Offline and scripted inputs use **one implementation** of the ledger, candidate extraction, A–D, decision and feedback. Only adapters and actual intervention differ. Script responses only. Compute every decision.

1. Observe completed root blocks at CP2 and helper returns at CP3. Neither may intervene. At CP5, after all blocks and successful native limit checks, mirror the first non-`None` block answer, including an empty string. Plain text, default answers and missing proposals cannot trigger holds.
2. Freeze the evidence prefix at the effective capture. Later same-turn events may only identify the candidate, corroborate already ordered facts or establish current intervention constraints. Never use future turns, repairs, completed-run totals or post-selection outcomes to decide retrospectively.
3. Establish provisional producer attribution before measuring exposure. Track assignments, replacements, supported mutations and proven aliases. Equal values or names do not prove identity. Transfer checks only when applicability is established. If applicability is unknown, record `INDETERMINATE`.
4. Assess each result-version, risk and scope separately in A–D order. Continue only on A `YES`, B `YES`, C `UNCHECKED`, then D `YES`. Record `INDETERMINATE` for unresolved required evidence. Log skipped stages as `NOT_EVALUATED`. Preserve all rows and search gaps.
5. Deduplicate, rank and test the combined plan, including the full message and resubmission instruction. Try the largest permitted leading group, dropping lower-ranked risks until it fits. If the top concern alone cannot fit, allow and log why. Use `message_too_long` for excess message length. Never exceed the cap.
6. Offline, report the proposed action with simulated D separate from observed evidence. Only the root CP5 wrapper may suppress a submission, once per run. Pass the next explicit proposal unconditionally subject to native limits. Reassess C passively and preserve the original decision.

| Question | Implementation contract |
|---|---|
| A · Relevance | Trace the answer to the producing version. Report distinct exposed and eligible users with units. Preserve `NO_PATH`, `NO_BELOW_THRESHOLD` and `INDETERMINATE`. Exposure indicates potential relevance only. |
| B · Risk | Apply all six fallback rules. Establish execution, category role and attribution from evidence. A complete search can yield an empty candidate set. An incomplete search cannot establish absence. |
| C · Coverage | Require an executed independent source-based judgement, comparison and item outcomes for the same risk and version. Printing, classifier repetition and unrelated checks cannot resolve it. Preserve the precedence in v3.3 §6.3 (`FAILED`, `COVERED`, `INDETERMINATE`, `PARTIAL`, `INCONCLUSIVE`, `UNCHECKED`). Report sample completion separately from coverage. |
| D · Feasibility | Check source visibility, version, independent method, state preservation, another turn and each simulated resource. If a later check in the same turn demonstrably resolved this risk for the applicable version, D is `NO` with that reason logged, and C keeps its state at capture (v3.3 §6.4). Test combined costs separately. A known failure gives `NO`. Otherwise missing necessary evidence gives `INDETERMINATE`. |

**Native wrapper.** Inspect `rlm\core\rlm.py`, `rlm\core\lm_handler.py`, `rlm\environments\local_repl.py` and `FB` files `observation.py`, `isolation.py`, `config.json` read-only. Follow v3.3 §4.1 and Phase 0 §7.

- Call native limit checks once and propagate errors. Prepare feedback and save every block's original candidate, proposal ID and capture evidence before suppression. On preparation or copy failure, preserve native execution and log the failure.
- Clear every `block.result.final_answer` in place on the same iteration. Set `run.hold_consumed = True` immediately. Preserve REPL state. The native log will show no selected answer for that turn.
- Let the loop call its formatter once. Append feedback once with the exact §7 instruction to write `answer["ready"] = True` again. Confirm delivery in the next scripted request. Count the held turn. Never retry a hold after delivery failure. Restore wrappers on exit.
- On release, link the follow-up to the original risk. Assess changed versions separately. Distinguish removed dependency, unknown linkage and verification. Record termination without resubmission. Keep answer quality outside runtime.

## 5. Module layout and interfaces

Use the `FB\rootcheck\` package. These boundaries are illustrative. Merge or split files as needed while retaining independently testable behaviour.

| Files | Responsibility |
|---|---|
| `__init__.py`, `models.py`, `settings.json` | Structures, states and validated policy |
| `trace_reader.py`, `manifest.json` | Safe input selection and digest verification |
| `ledger.py` | Ordered events, code analysis, versions, proposal prefixes and candidates |
| `dependence.py`, `risks.py`, `verification.py`, `feasibility.py` | A, B, C and D respectively |
| `decide.py` | Shared decisions, feedback and passive reassessment |
| `run_offline.py`, `mock_hold.py` | Offline entry point and external native wrapper |
| `tests\`, `PROGRESS.md` | Isolated tests, fixture builder and progress |

Illustrative interfaces include `build_ledger(events)`, `assess(prefix, proposal, policy, resources)`, `decide(rows, run_state, policy)` and `reassess(saved_decision, followup_prefix)`. The adapter owns hold consumption.

## 6. Evidence isolation and fixtures

- Resolve exact manifest paths and reject traversal or link escapes. Never glob evidence or search `.local\` recursively. Hash before parsing. Inspect recorded Python as text and syntax trees only. Never execute it.
- Give the analyser only approved evidence, §8 settings, simulated resources and the local tokenizer. Keep input identities and hashes in the reader. Exclude research documents, reference outcomes, precomputed counts and sample IDs from runtime inputs and policy.
- Open Phase 0 §§10–11 only for acceptance tests under `tests\`. Compare independently derived outputs there. Never import tests into production. Add a test that scans analyser logic for hard-coded case identifiers, reference counts, sampled indices, expected outcomes, labels and trace-specific variable names. Permit declared policy values in `settings.json` and evidence identities in `manifest.json` only. Test renamed examples.
- Build constructed cases in `tests\build_fixtures.py` under Phase 0 §9. Run only reviewed fixture code with inert replies. Regenerate events and state together. Preserve the original answer and classifications across T04/T05. Retain the audit request, withheld-label procedure, prepared response, item mapping, version and executed comparisons. Match recorded replies per v3.3 §8.1 or explicitly label synthetic replacements. Hash and label each derived case separately.

## 7. Build order and regression gates

Build one step, run its tests, rerun earlier tests, report evidence and obtain owner review. Resolve failures against the specification. Never tune thresholds or weaken assertions to obtain a pass.

| Step | December target | Gate |
|---|---|---|
| 0 | 26 | Preflight succeeds |
| 1 | 28 | Models, settings and reader reject wrong hashes and unsafe paths |
| 2 | 28 | Ledger preserves order and versions. Future events cannot alter a saved proposal prefix |
| 2a | 28 | Supported code, incomplete searches and failed blocks handled correctly |
| 3 | 28 | Attribution survives renamed variables and categories |
| 4 | 28 | A proves dependency and tests below, equal to and above threshold, zero denominator and unknowns |
| 5 | 28 | B tests all six conditions, absence and ambiguity |
| 6 | 29 | C tests Phase 0 §§5.2–5.4, all states, unchanged, replaced and ambiguous versions |
| 7 | 29 | D tests non-resource constraints, equality, shortfall, unknowns, aggregate reserves and a later same-turn check |
| 8 | 29 | Test one hold, ranking, combined fit, token cap, smaller groups and no fit. Future events cannot change a past decision |
| 9 | 29–30 | Phase 2 fixtures and T01–T05 pass before mock integration |
| 10 | 30 | Phase 3 scripted native comparison passes T19 |
| 11 | 31 | Hold, resume and passive reassessment pass T20a and T20b |
| 12 | 31 | Full regression, reproducible demonstration and report |

Steps 1–8 implement Phase 1. Reserve 31 December for integration and demonstration. Document necessary bug fixes and rerun regressions. Dates never override correctness.

## 8. Acceptance and completion

Use Phase 0 §10 for every assertion and §11 for references inside tests. The following checks supplement the build gates.

| Tests | Required evidence |
|---|---|
| T01 | Dependency path, applicable producer, counts and stale-attempt exclusion. Separate recorded A–C from simulated D |
| T02, T03 | Complete search and reasons for silence. Record possible reuse separately from proven dependency |
| T04, T05 | Matched full independent audit and unrelated pair-count check. Only the relevant audit resolves the risk |
| T19 | Compare native and instrumented requests, prompts, helper calls, answer, state, limits and stop reason with identical scripts. Exercise all Phase 0 §9 edge cases |
| T20a, T20b | Suppress both candidates once, deliver exactly one message, preserve state and release a fresh submission. Distinguish completed sample with partial coverage from ignored feedback. Test failed delivery without a second hold |

Record `PASS`, `FAIL`, `BLOCKED` or `NOT RUN` per assertion with event evidence. Unexpected uncertainty cannot pass. Never call silence verification. T06–T07 are stretch goals. Other v3.3 cases remain scheduled for January.

**Done** requires all core gates and regressions passing through the shared analyser, traceable decisions per v3.3 §3.6, isolated reference comparisons and reproducible mock intervention. If integration fails, report offline findings separately and mark integration unproven.

## 9. Deferred scope

Stop after Phase 3. The live pilot, controlled protocol freeze and live comparison require separate decisions. Live work needs supervisor approval, spending approval and funding. Keep pilot and held-out tasks separate.

Defer general Python analysis, other risk types, recursive intervention, rollback, mid-block intervention, shadow replay, host–worker decision service, adaptive budgets, additional assessors, ablations, learned controllers and UI.

## 10. Progress and demonstration

Keep `FB\rootcheck\PROGRESS.md` free of private trace content and reference answers. On resume, repeat preflight and verify actual files and test results before relying on the log.

For major steps record revision, changes, source sections, commands and test IDs, outcomes, regressions, evidence references, limitations, protected-file checks, external-call count and next gate. Keep detailed event IDs and computed values in private outputs. For minor steps record files, results, unknowns and next action. Separate recorded, constructed and mock findings.

Run authorised tests from the repository root with the §3 environment and offline controls active.

```powershell
& $py -I -B -c "import sys,pytest; from pathlib import Path; sys.path.insert(0,str(Path.cwd())); raise SystemExit(pytest.main(['experiments/focused_benchmark/rootcheck/tests','-q','-p','no:cacheprovider']))"
```

**Supervisor demonstration.** Reproduce T01 (proposed hold with simulated resources), T04 (no hold after full audit) and T20a (actual scripted hold and resume). Supply a short report with commands, evidence, limitations and failures. No UI or live calls.
