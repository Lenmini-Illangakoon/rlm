# RootCheck demonstration

A short command-line demonstration for a supervisor meeting. It runs the accepted RootCheck
analyser and the accepted scripted intervention again and shows what that run produced. It is not
an acceptance test, and no scored result reads its output.

## Before you start

- Windows PowerShell, in the repository root, on the project machine.
- The approved interpreter with its installed packages. Install nothing.
- The private files under `experiments\focused_benchmark\.local` must already be there: the
  recorded traces, the constructed trace, the tokenizer, the frozen Phase 0 record and the Step 11
  drivers, predictions and manifest 003. They are not in version control, so **a fresh Git clone
  alone cannot run this demonstration**.
- No network, API key or live model is used.

## Commands

```powershell
$py = 'D:\iit\4th Year\FYP\RLM\envs\rootcheck-py312\Scripts\python.exe'
$demo = 'experiments\focused_benchmark\rootcheck\demo\run_demo.py'

# All four parts, in order
& $py -I -B $demo

# One part
& $py -I -B $demo T01
& $py -I -B $demo T04
& $py -I -B $demo T20a
& $py -I -B $demo T20b
```

Exit codes: 0 completed, 1 a part failed, 2 not started.

## The four parts

RootCheck asks four questions about a result behind an answer: A, does the answer depend on it?
B, is there an observable risk in it? C, was that risk checked independently? D, could a check
still be made? It proposes a hold only for A `YES`, B `YES`, C `UNCHECKED` and D `YES`.

| Part | What runs | Expected reading |
|---|---|---|
| T01 | Fresh offline analysis of one **recorded** run | The answer depends on default labels that nothing checked. RootCheck proposes `HOLD`. Nothing is held, because the run is over |
| T04 | Fresh offline analysis of a **constructed** variant of T01 with one full, independent check of those labels added | The risk is `COVERED`, so D is not asked and the action is `ALLOW` |
| T20a | The real native RLM loop with **scripted** replies. The root makes the requested check | One hold is applied, the message is seen once in the next root request, the sample is completed and the fresh answer is released. Coverage is `PARTIAL`, because only the sample was checked |
| T20b | The same loop and start. The root ignores the message | One hold is applied and the fresh answer is released without a second hold. Coverage stays `UNCHECKED` |

The screen shows what the run really gave. If it differs from this table, trust the screen and
investigate.

## What is real and what is not

| Kind | Where |
|---|---|
| Recorded | The trace of T01 |
| Constructed | The check that T04 adds, with its synthetic replies |
| Scripted | Every model reply in T20a and T20b, and the notes they work on |
| Simulated | The resource amounts of Question D, in every part |
| Proposed only | The action in T01 and T04 |
| Actually applied | The hold in T20a and T20b, inside the scripted run |

## Evidence

Each run writes a new numbered folder under
`experiments\focused_benchmark\.local\rootcheck\step12\demo`. Earlier folders are never changed.
`outcome-<part>.json` holds the facts on the screen, and the folder of each part holds the evidence
behind them. T20a and T20b also need two supporting control runs, kept in `T20-C`. These files are
private: do not commit or share them.

## What it establishes, and what it does not

It shows that the final implementation gives these findings on these inputs, and that the mechanism
can hold an answer once, deliver one message, keep the run going and release the next answer.

It does not show live model behaviour, better answers, general accuracy, scalability or novelty.
T01 is one development case that shaped the rules, not a blind test. `ALLOW` never means that an
answer is correct, and `PARTIAL` is not full verification.

## If something fails

- **`NOT STARTED`**: a file is missing, a protected file or input differs from manifest 003, or the
  environment is another one. The message names it. Do not edit the manifest or the file to get
  past this. Restore the accepted version, or ask for an owner decision.
- **`FAILED`**: a part gave no complete evidence, so no result is shown for it. Read `failure.txt`
  in the new evidence folder and keep that folder. Never show an earlier result in its place.
- **`invalid choice`**: the part name is not one of the four above. Nothing was started.
