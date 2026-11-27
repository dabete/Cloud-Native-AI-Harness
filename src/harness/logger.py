import uuid
import json
from datetime import datetime, timezone
from pathlib import Path
from enum import Enum


class LogKind(Enum):
    MODEL_CALL = 1
    TOOL_CALL = 2
    STOP = 3


class Logger:
    def __init__(self, file_path):
        self.file_path = file_path

        # create logs folder if it doesn't already exist
        file_path_as_path_object = Path(self.file_path)
        parent = file_path_as_path_object.parent
        parent.mkdir(parents=True, exist_ok=True)

        # so log() works even before the first explicit start_run()
        self.start_run()

    def start_run(self):
        # assign a new run_id
        new_run_id = uuid.uuid4()
        new_run_id = str(new_run_id)
        self.run_id = new_run_id

    def log(self, kind, budget, **fields):
        if not isinstance(kind, LogKind):
            raise ValueError(f"Unknown log kind: {kind!r}")

        base_entry = {
            "run_id": self.run_id,
            "step": budget.get_llm_calls(),
            "kind": kind.name,  # use the enum
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        # base_entry last so callers can't overwrite run_id/step/kind/timestamp
        merged = {**fields, **base_entry}
        entry = json.dumps(merged)

        # write json to file
        with open(self.file_path, "a") as f:
            f.write(entry + "\n")
