from typing import Literal

MODEL_CHECK_KIND = Literal["integrity", "load"]
MODEL_CHECK_STATUS = Literal["queued", "running", "ok", "corrupted", "error"]

MODEL_QUEUE = "model"

INTEGRITY_CRON = "0 4 * * *"
