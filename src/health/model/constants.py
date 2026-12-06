from typing import Literal

MODEL_CHECK_KIND = Literal["integrity", "load"]
MODEL_CHECK_STATUS = Literal["queued", "running", "ok", "corrupted", "error"]

# Health tasks (integrity check, load test) run in their own queue, handled by the
# same worker with concurrency 1: they never run at the same time as a transcription
MODEL_QUEUE = "model"

# Integrity check: every day at 04:00 UTC, besides once when the worker starts
INTEGRITY_CRON = "0 4 * * *"
