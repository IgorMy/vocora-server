import datetime
from typing import Literal

from pydantic import BaseModel, Field

MODEL_STATUS = Literal["ok", "present", "missing", "no_manifest", "corrupted"]
INTEGRITY_STATUS = Literal["pending", "running", "ok", "corrupted", "error"]


class IntegrityInfo(BaseModel):
    status: INTEGRITY_STATUS = Field()
    checked_at: datetime.datetime | None = Field()
    files: list[str] | None = Field(default=None)


class ModelStatusResponse(BaseModel):
    status: MODEL_STATUS = Field()
    model: str = Field()
    integrity: IntegrityInfo | None = Field(default=None)
    missing_files: list[str] | None = Field(default=None)

    def to_content(self) -> dict[str, object]:
        content: dict[str, object] = {"status": self.status, "model": self.model}
        if self.status == "missing":
            content["missing_files"] = self.missing_files
        elif self.integrity is not None:
            integrity = self.integrity.model_dump(mode="json")
            if self.integrity.files is None:
                del integrity["files"]
            content["integrity"] = integrity
        return content
