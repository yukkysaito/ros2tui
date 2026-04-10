from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ResourceKind(str, Enum):
    NODE = "node"
    TOPIC = "topic"
    SERVICE = "service"
    PARAM = "param"


@dataclass(frozen=True)
class ResourceEntry:
    kind: ResourceKind
    key: str
    title: str
    subtitle: str = ""
    meta: dict[str, str] = field(default_factory=dict)
