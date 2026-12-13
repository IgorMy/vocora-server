import re

from sqlalchemy.orm import declared_attr
from sqlmodel import SQLModel


class TableModel(SQLModel):
    @declared_attr  # pyright: ignore[reportArgumentType]
    def __tablename__(cls) -> str:  # pyright: ignore[reportIncompatibleVariableOverride]
        return re.sub(r"(?<!^)(?=[A-Z])", "_", cls.__name__).lower()
