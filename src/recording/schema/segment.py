from pydantic import BaseModel, Field

from src.recording.constants import SPEAKER


class RecordingSegment(BaseModel):
    speaker: SPEAKER = Field()
    start: float = Field()
    end: float = Field()
    text: str = Field()
