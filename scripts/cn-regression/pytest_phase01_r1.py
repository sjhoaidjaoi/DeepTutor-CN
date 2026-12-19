"""Record actual test phases and verify the selected DeepTutor checkout."""

from collections import Counter
import json
import os
from pathlib import Path

import pytest


class Evidence:
    def __init__(self, source, output):
        self.source = source
        self.output = output
        self.collected = []
        self.results = {}
        self.collection_errors = []
        self.collection_skips = []
        self.subtests = Counter()

    def pytest_sessionstart(self, session):
        import deeptutor

        self.import_path = Path(deeptutor.__file__).resolve()
        if self.import_path != self.source / "deeptutor" / "__init__.py":
            pytest.exit(f"Unexpected DeepTutor import: {self.import_path}")
        print(f"OFFLINE source: {self.import_path}")

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_errors.append(report.nodeid)
        elif report.skipped:
            reason = report.longrepr
            if isinstance(reason, tuple) and len(reason) == 3:
                source, line, text = reason
                reason = f"{Path(source).name}:{line}: {text}"
            self.collection_skips.append({
                "nodeid": report.nodeid,
                "reason": str(reason),
            })

    def pytest_runtest_logreport(self, report):
        if getattr(report, "context", None) is not None:
            self.subtests[report.outcome] += 1
            return
        result = {"outcome": report.outcome}
        if getattr(report, "wasxfail", None) is not None:
            result["xfail"] = True
        if report.failed and getattr(report, "longrepr", None) is not None:
            crash = getattr(report.longrepr, "reprcrash", None)
            if crash is not None:
                result["exception"] = crash.message[:750]
        self.results.setdefault(report.nodeid, {})[report.when] = result

    def pytest_sessionfinish(self, session, exitstatus):
        self.output.write_text(json.dumps({
            "exit_code": int(exitstatus), "module_path": str(self.import_path),
            "collection_errors": self.collection_errors,
            "collection_skips": self.collection_skips,
            "collected": self.collected, "cases": self.results, "subtests": self.subtests,
        }, ensure_ascii=False), encoding="utf-8")


def pytest_configure(config):
    output = Path(os.environ["DEEPTUTOR_R1_PYTEST_REPORT"])
    source = Path(os.environ["DEEPTUTOR_OFFLINE_SOURCE"]).resolve()
    config.pluginmanager.register(Evidence(source, output))
