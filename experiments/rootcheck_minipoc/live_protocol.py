"""Small, evaluator-free configuration shared by live preparation and its worker."""

from decimal import Decimal

from experiments.official_baseline_h2_h5_h6.runners.budget import Limits, Rate

ROOT_MODEL = "openai/gpt-5"
DELEGATE_MODEL = "openai/gpt-5-mini"
MODELS = (ROOT_MODEL, DELEGATE_MODEL)
# Previously used E3 rates, proposed as hard ceilings, not an assertion of current prices.
# The authorized host must recheck public model metadata and available balance.
RATES = {
    ROOT_MODEL: Rate(Decimal("1.25"), Decimal("10")),
    DELEGATE_MODEL: Rate(Decimal("0.25"), Decimal("2")),
}
LIMITS = Limits(
    run_usd=Decimal("1"),
    campaign_usd=Decimal("1"),
    attempts=8,
    input_tokens=48000,
    output_tokens=8192,
    seconds=600,
)
MAX_PAYLOAD = 128 * 1024
REQUEST_SECONDS = 120
PRESERVED_COMMIT = "8a9c7a3895c78df30b58d3f028faa1bb87615383"
SCENARIOS = ("A", "A-control", "B", "C")
AUTHORIZED_SCENARIOS = ("A",)


def reservation_schedule() -> tuple[str, ...]:
    # Four root iterations plus its default-answer request; all other requests
    # use the smaller model. The existing ledger independently enforces $1 total.
    return (ROOT_MODEL,) * 5 + (DELEGATE_MODEL,) * 3


def reserved_upper_each() -> Decimal:
    return sum(
        (RATES[model].cost(48000, 8192) * LIMITS.margin for model in reservation_schedule()),
        Decimal(0),
    )


SYSTEM_PROMPT = """You are an RLM operating in an isolated Python REPL. The source data is
available as context. Write executable Python inside ```repl``` blocks and print bounded
observations to see execution feedback on subsequent turns. Variables persist within
your own REPL. Choose direct Python, plain delegation, recursive delegation, or a
combination as appropriate to the task; no delegation strategy is required unless the
user explicitly requests path coverage.
Available tools: llm_query(prompt, model=None), a plain one-shot completion;
rlm_query(instruction, context, model=None), a child RLM with its own REPL when depth
allows, otherwise a plain completion; SHOW_VARS(); and answer. Only sequential single
calls are allowed. Do not use batched calls, threads, subprocesses or external services.
The root uses openai/gpt-5; plain helpers, recursive children and depth-limit fallback
use openai/gpt-5-mini. Omit model overrides or specify openai/gpt-5-mini for delegation.
Other delegation model overrides are refused. Outcome protocol keywords are described separately.
Plain helpers see only the prompt you give them: forward the relevant schema and source
rules. To finish, set answer['content'] to your final JSON string, then set
answer['ready'] = True inside your Python block. Do not replace the answer object.
Use only supplied synthetic sources and your scratch directory. No external files,
network access, reference solutions or evaluator are available. Validation is advisory;
a supported intermediate outcome does not prove the final answer correct.
{custom_tools_section}"""

TASK = """Reconcile the shipments in context. Each JSONL source record contains key,
source_id, scope, integer revision and integer value. Keys are request/SHIPMENT,
stock/SHIPMENT, quality/SHIPMENT and hold/SHIPMENT. For each key use only scope=current,
then the unique highest revision; archived records and superseded revisions do not win.
If highest revisions conflict, report ambiguity rather than choosing arbitrarily.
A shipment is eligible only if request > 0, stock >= request, quality == 1 and hold == 0.
Rank eligible shipments by request descending, breaking ties by shipment ID ascending.
Return exactly JSON with selected (the ordered IDs of up to three highest-ranked eligible
shipments) and total (sum of their requested quantities). If none qualify, use an empty
selected list and total zero. Compute from supplied evidence; do not invent values.
The registered manifest contract covers an intermediate extraction of ALL current/latest
request, stock, quality and hold records, with value and source_id. This is distinct
from your final selected/total answer. Use that contract when producing a matching
outcome. No contract automatically verifies arbitrary Python or the final selection.
Retain unresolved findings honestly and decide your own verification/recovery actions."""


def query(scenario: str) -> str:
    if scenario not in SCENARIOS:
        raise ValueError("Unknown live scenario")
    extra = {
        "A": "Choose your execution strategy independently. Direct Python is legitimate.",
        "A-control": "Choose your execution strategy independently. Direct Python is legitimate.",
        "B": "Instructed path coverage: use llm_query for the manifest extraction with outcome='manifest' and the entire original source. Generate your own helper instruction and Python; then compute the final result. No fault is injected.",
        "C": "Instructed path coverage: use rlm_query for the manifest extraction with outcome='manifest' and the entire original source. Ask the child to execute Python to inspect its context in its first turn, and use that execution feedback in a subsequent turn before returning the manifest. Generate your own instruction and Python. The child must not delegate further. No fault is injected.",
    }[scenario]
    return TASK + "\n\n" + extra


def config(scenario: str, contract: dict) -> dict:
    return {
        "scenario": scenario,
        "enabled": scenario != "A-control",
        "contract": contract,
        "root_model": ROOT_MODEL,
        "delegate_model": DELEGATE_MODEL,
        "max_depth": 2,
        "max_iterations": 4,
        "output_tokens": 8192,
        "system_prompt": SYSTEM_PROMPT,
        "protocol_matched_control": scenario == "A-control",
    }
