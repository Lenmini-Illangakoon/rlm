"""The assertions of Step 11 notice deliberate defects of the adapter (v3.3 §8.2 T20).
Each defect exists only in the memory of one child process. No result here is a scored case. The
scored cases have to pass first, under the same manifest, and are the clean side of each defect.
"""

import json

import hold_checks as checks
import hold_gates as gates
import pytest
from hold_cases import BROKEN, PREDICTED, SPARE
from hold_checks import FAIL, judge


@pytest.fixture(scope="module")
def clean():
    """The status of every scored check. Asked for first, so nothing starts without it."""
    return gates.scored_results()[1]


@pytest.fixture(scope="module")
def folder(clean):
    return checks.new_run("deliberate defects of the adapter, in memory only, never scored")


@pytest.fixture(scope="module")
def controls(folder):
    """The supporting controls and the correct adapter with a spare turn, complete and saved."""
    return gates.defect_controls(folder)


def failed(j):
    results = judge(j, gates.in_defect_suite(j.case))
    return {int(item.id[-2:]) for item in results if item.status is FAIL}


@pytest.fixture(scope="module")
def noticed(folder, controls, clean):
    """What every defect made fail and why, saved as a group of its own."""
    return gates.run_defects(folder, controls, clean)


def test_the_correct_adapter_passes_with_a_spare_turn(folder, controls):
    j = gates.judged(controls, SPARE, SPARE["id"])
    assert failed(j) == set()
    numbers = gates.in_defect_suite(SPARE)
    items = [checks.step10.plain_result(item) for item in judge(j, numbers)]
    assert checks.shortfalls(items, [f"spare-{number:02d}" for number in numbers]) == []
    (saved,) = json.loads((folder / "spare.json").read_text(encoding="utf-8"))["cases"]
    assert (saved["status"], saved["shortfalls"]) == ("PASS", [])


def test_every_defect_has_a_predicted_difference_for_each_named_assertion():
    assert {name: set(places) for name, places in PREDICTED.items()} == {
        name: numbers for name, (_, numbers, _) in BROKEN.items()
    }


@pytest.mark.parametrize("name", list(BROKEN))
def test_a_broken_adapter_is_noticed(noticed, name):
    case, numbers, _ = BROKEN[name]
    found = noticed[name]
    assert found["problem"] is None  # so the evidence shows the defect
    assert found["adapter_sha256"] != checks.sha256(checks.ADAPTER)  # and it was really injected
    assert numbers <= set(gates.in_defect_suite(case))
    assert numbers <= set(found["failed"])
    # The clean case passes these assertions, and here they fail in the predicted place.
    assert found["clean case"] == dict.fromkeys(numbers, "PASS")
    assert found["not proven"] == {}
