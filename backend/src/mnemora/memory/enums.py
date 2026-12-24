"""Memory domain enums (spec 7.1, 7.2)."""

from enum import StrEnum


class MemoryType(StrEnum):
    """Supported memory scopes/types."""

    PROJECT_MEMORY = "PROJECT_MEMORY"
    PERSONAL_GLOBAL_KNOWLEDGE = "PERSONAL_GLOBAL_KNOWLEDGE"
    USER_MEMORY = "USER_MEMORY"


class MemoryState(StrEnum):
    """Memory lifecycle states; DELETED is terminal."""

    CANDIDATE = "CANDIDATE"
    ACTIVE = "ACTIVE"
    UNCERTAIN = "UNCERTAIN"
    DEPRECATED = "DEPRECATED"
    DELETED = "DELETED"


class MemoryScope(StrEnum):
    """Visibility scope of a memory result: the target project or global."""

    PROJECT = "project"
    GLOBAL = "global"


class MemoryKind(StrEnum):
    """Kinds a memory can carry; `fact` is the default for older rows."""

    FACT = "fact"
    DECISION = "decision"
    CONSTRAINT = "constraint"
    CONVENTION = "convention"
    GOTCHA = "gotcha"
    DEAD_END = "dead_end"
    PREFERENCE = "preference"


class Confidence(StrEnum):
    """Confidence level, a dimension separate from memory state."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    VERIFIED = "VERIFIED"


class SourceTrust(StrEnum):
    """Server-assigned trust of a memory or evidence origin (S16)."""

    USER = "USER"
    AGENT = "AGENT"
    UNTRUSTED = "UNTRUSTED"


class FeedbackOutcome(StrEnum):
    """Outcome signal recorded for one memory and session (S10)."""

    USEFUL = "useful"
    DEAD_END = "dead_end"
    CORRECTED = "corrected"


class IngestionChannel(StrEnum):
    """Server-side channel that delivered an ingestion write."""

    HUMAN = "human"
    CLI = "cli"
    CONSOLE = "console"
    AGENT_TOOL = "agent_tool"
    AGENT_ADAPTER = "agent_adapter"
    TOOL_OUTPUT = "tool_output"
    WEB = "web"
    UNKNOWN = "unknown"
