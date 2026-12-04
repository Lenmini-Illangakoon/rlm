"""Explicit public-data download only; no inference endpoints or credentials."""

import hashlib
import io
import json
import urllib.request
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent
REVISION = "81d2f8d9349f6ff329d695f9be494051e9f05cb9"
BASE = f"https://huggingface.co/datasets/oolongbench/oolong-synth/resolve/{REVISION}/"


class PublicRangeFile(io.RawIOBase):
    def __init__(self, path: str, size: int):
        self.path, self.size, self.position = path, size, 0
        self.receipts = []

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        self.position = offset + (self.position if whence == 1 else self.size if whence == 2 else 0)
        if not 0 <= self.position <= self.size:
            raise ValueError("Invalid public file offset")
        return self.position

    def read(self, size=-1):
        size = self.size - self.position if size < 0 else min(size, self.size - self.position)
        if not size:
            return b""
        start, end = self.position, self.position + size - 1
        url = BASE + self.path + f"?download=true&range_start={start}&range_end={end}"
        req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}"})
        with urllib.request.urlopen(req, timeout=60) as response:
            if response.status != 206:
                raise ValueError("Server did not honor byte range")
            if response.headers["Content-Range"] != f"bytes {start}-{end}/{self.size}":
                raise ValueError("Unexpected public file range")
            data = response.read(size + 1)
        if len(data) != size:
            raise ValueError("Incomplete public file range")
        self.receipts.append(
            {"start": start, "length": size, "sha256": hashlib.sha256(data).hexdigest()}
        )
        self.position += size
        return data


def main():
    private = ROOT / "researcher"
    items = json.loads((private / "release-files.json").read_text())
    selected, inventory, task_index = [], [], []
    for item in items:
        if "validation" not in item["path"]:
            continue
        remote = PublicRangeFile(item["path"], item["size"])
        local = private / Path(item["path"]).name
        source = local if local.exists() else remote
        parquet = pq.ParquetFile(source)
        metadata_columns = [
            "id",
            "dataset",
            "context_len",
            "context_window_id",
            "question",
            "task",
            "task_group",
            "input_subset",
            "answer_type",
        ]
        task_index.extend(parquet.read(columns=metadata_columns).to_pylist())
        groups = []
        for index in range(parquet.metadata.num_row_groups):
            group = parquet.metadata.row_group(index)
            length = group.column(1).statistics
            dataset = group.column(2).statistics
            eligible = (
                length.min <= 32768 <= length.max and dataset.min <= "trec_coarse" <= dataset.max
            )
            groups.append(
                {
                    "index": index,
                    "rows": group.num_rows,
                    "context_len_min": length.min,
                    "context_len_max": length.max,
                    "dataset_min": dataset.min,
                    "dataset_max": dataset.max,
                    "read_for_selection": eligible,
                }
            )
            if eligible:
                selected.extend(
                    row
                    for row in parquet.read_row_group(index).to_pylist()
                    if row["dataset"] == "trec_coarse" and row["context_len"] == 32768
                )
        inventory.append(
            {
                "path": item["path"],
                "size": item["size"],
                "lfs": item.get("lfs"),
                "groups": groups,
                "ranges": remote.receipts,
                "local_sha256": hashlib.sha256(local.read_bytes()).hexdigest()
                if local.exists()
                else None,
            }
        )
        print(item["path"], "matching rows so far:", len(selected), flush=True)
    (private / "candidates.json").write_text(
        json.dumps(selected, ensure_ascii=False), encoding="utf-8"
    )
    (private / "acquisition.json").write_text(
        json.dumps(
            {
                "revision": REVISION,
                "source": "public pinned Parquet files; byte-range reads where needed",
                "inventory": inventory,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (private / "task-index.json").write_text(json.dumps(task_index, indent=2), encoding="utf-8")
    print("Total matching task rows:", len(selected))


if __name__ == "__main__":
    main()
