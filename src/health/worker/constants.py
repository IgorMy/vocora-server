from typing import Literal

WORKER_STATUS = Literal["down", "idle", "processing"]

HEARTBEAT_TIMEOUT_SECONDS = 60

RECORDING_QUEUE = "recording"

QUERY_TIMEOUT_SECONDS = 2.0
