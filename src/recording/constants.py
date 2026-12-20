from typing import Literal

EXTENSION_FORMAT = Literal[".mp3", ".m4a"]
MAX_AUDIO_FILE_SIZE = 100 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
PARTIAL_SUFFIX = ".part"
DIRECTION = Literal["incoming", "outgoing", "call"]
STATUS = Literal["pending", "transcribing", "embedding", "done", "failed"]
SPEAKER = Literal["uplink", "downlink"]
DELETED_FILTER = Literal["exclude", "include", "only"]

PURGE_CRON = "30 3 * * *"
PARTIAL_MAX_AGE_SECONDS = 24 * 60 * 60
