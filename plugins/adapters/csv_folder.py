"""Example adapter plugin: time series from a folder of CSV files.

Drop a file like this in plugins/adapters/ (or the folder named by AISEAM_ADAPTER_PLUGINS) and press
"Reload adapter plugins" in the GUI: the new type appears in the "Add source" dialog, with its form
generated from config_fields. No change to AISEAM's code, no restart.

Layout: <folder>/<file template>, default {asset}/{signal}.csv, with a header line:
    timestamp,temp                    (Unix ms, then one column per field)
"""
from __future__ import annotations

import csv
import os
from typing import Iterator

from aiseam.adapters.base import ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed


class CsvFolder(TimeSeriesSource):
    type_id = "csv-folder"
    label = "CSV folder (example plugin)"
    description = "Reads {asset}/{signal}.csv files with a timestamp column (Unix ms) and one column per field."
    standard = "CSV"
    config_fields = [
        ConfigField("folder", "Folder", default="data/csv", required=True),
        ConfigField("file_template", "File template", default="{asset}/{signal}.csv"),
    ]

    def _file(self, address: dict) -> str:
        return os.path.join(self.config["folder"], address["file"])

    def test(self) -> dict:
        def go():
            n = sum(len(f) for _, _, f in os.walk(self.config["folder"]))
            return f"{n} files under {os.path.abspath(self.config['folder'])}"
        return timed(go)

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        try:
            rel = render(self.config["file_template"], variables)
        except MissingVariable:
            return None
        return {"file": rel} if os.path.isfile(os.path.join(self.config["folder"], rel)) else None

    def _rows(self, address: dict):
        with open(self._file(address), newline="") as f:
            for r in csv.DictReader(f):
                yield r

    def describe(self, address: dict) -> dict | None:
        with open(self._file(address), newline="") as f:
            header = next(csv.reader(f))
            first = next(csv.reader(f), None)
        fields = {}
        for i, name in enumerate(header[1:], start=1):
            try:
                float(first[i]) if first else 0.0
                fields[name] = "NUMBER"
            except ValueError:
                fields[name] = "STRING"
        return {"fields": fields}

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        page = []
        for r in self._rows(address):
            t = int(r["timestamp"])
            if t_from <= t <= t_to:
                page.append({"timestamp": t, **{k: r.get(k) for k in fields}})
                if len(page) >= 20_000:
                    yield page
                    page = []
        if page:
            yield page
