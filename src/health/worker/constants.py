from typing import Literal

WORKER_STATUS = Literal["down", "idle", "processing"]

# procrastinate updates the heartbeat every 10 s; past this the worker counts as down
HEARTBEAT_TIMEOUT_SECONDS = 60

# Queue whose jobs are transcriptions; jobs of other queues are not reported here
RECORDING_QUEUE = "recording"

# The status query never waits longer than this, so the endpoint can't hang
QUERY_TIMEOUT_SECONDS = 2.0
