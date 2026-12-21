"""Limits for the Rooms protocol, spec files and OpenCode responses."""

KIB = 1024
MIB = 1024 * KIB

MAX_FRAME = 2 * MIB
MAX_FIELD_CHARS = 256
MAX_PROMPT_BYTES = 16 * KIB
MAX_SPEC_BYTES = 256 * KIB
MAX_MESSAGE_BYTES = 128 * KIB
MAX_CHAT_BYTES = MIB
MAX_UPSTREAM_BYTES = 16 * MIB


def valid_field(value: str) -> bool:
    return bool(value.strip()) and len(value) <= MAX_FIELD_CHARS and "\0" not in value
