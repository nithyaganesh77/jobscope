"""JSON exporter."""

from __future__ import annotations

import json
from typing import Optional

from app.models.job import JobRecord
from app.models.search import RunSummary


def export_json(records: list[JobRecord], summary: Optional[RunSummary] = None) -> str:
    payload = {
        "summary": summary.model_dump(mode="json") if summary else None,
        "jobs": [r.model_dump(mode="json") for r in records],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
