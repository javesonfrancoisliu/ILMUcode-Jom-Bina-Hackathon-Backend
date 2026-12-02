from pydantic import BaseModel


class CursorPage[T](BaseModel):
    data: list[T]
    next_cursor: str | None = None
