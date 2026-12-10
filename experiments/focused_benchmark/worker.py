"""Restricted entry point: public input only, no provider credentials or evaluator truth."""

import json
import sys
import traceback
from pathlib import Path


def main():
    work = Path(sys.argv[1])
    try:
        from experiments.focused_benchmark.guard import install

        install()
        request = json.loads((work / "request.json").read_text(encoding="utf-8"))
        from experiments.focused_benchmark.temp_permissions import install as temp_install

        temp_install(work, request["appcontainer_sid"])
        if request["operation"] == "runtime":
            from experiments.focused_benchmark.runtime import run

            result = run(request, work)
        elif request["operation"] == "evaluate":
            from experiments.focused_benchmark.evaluate import check_vendor, score_row

            check_vendor()
            result = [
                score_row(row["domain"], row["task"], row["output"]) for row in request["cases"]
            ]
        elif request["operation"] == "probe":
            namespace = {"__name__": "__offline_probe__"}
            exec(request["code"], namespace, namespace)
            result = namespace["result"]
        else:
            raise ValueError("Unknown restricted operation")
        response = {"ok": True, "result": result}
    except BaseException:
        response = {"ok": False, "traceback": traceback.format_exc()}
    (work / "response.json").write_text(
        json.dumps(response, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
