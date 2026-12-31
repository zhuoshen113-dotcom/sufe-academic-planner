"""Fields retained from the original post spider. No profile / author fields."""

from dataclasses import dataclass, field


@dataclass
class Post:
    pid: str
    content: str
    create_time: int
    school_id: int = 16
    comment_sum: int | None = None
    zan_sum: int | None = None
    replies: list[str] = field(default_factory=list)
