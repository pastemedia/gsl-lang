"""Per-run correction history. Keep hashes and scores, never entire rendered pages."""
from collections import Counter


class RepairHistory:
    def __init__(self, project, report):
        self.accepted = set()
        self.examined = set()
        self.repeated = 0
        self.steps = []
        self.best = None
        self.best_key = None
        self.record(project, report, [])

    def examine(self, revision):
        if revision in self.examined:
            self.repeated += 1
            return False
        self.examined.add(revision)
        return True

    def record(self, project, report, changes):
        revision = project.revision
        self.accepted.add(revision)
        self.examined.add(revision)
        errors = Counter(d["code"] for d in report["diagnostics"] if d["severity"] == "error")
        visibility = min((s["visible"] for s in report["subjects"]), default=1.)
        key = (sum(errors.values()), -visibility, len(report["crop_suggestions"]))
        self.steps.append({"revision": revision, "errors": dict(errors), "change_count": len(changes),
                           "minimum_subject_visibility": visibility})
        if self.best_key is None or key < self.best_key or report["passed"]:
            self.best_key = key
            self.best = len(self.steps) - 1, project, report

    def finish(self, reason):
        index, project, report = self.best
        report["history"] = {"steps": self.steps, "selected_step": index, "stop_reason": reason,
                             "rejected_candidates": len(self.examined - self.accepted),
                             "repeated_candidates": self.repeated}
        return project, report
