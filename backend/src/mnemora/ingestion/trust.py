"""Server-side mapping from ingestion channel to source trust (S16)."""

from mnemora.memory.enums import IngestionChannel, SourceTrust

_CHANNEL_TRUST: dict[IngestionChannel, SourceTrust] = {
    IngestionChannel.HUMAN: SourceTrust.USER,
    IngestionChannel.CLI: SourceTrust.USER,
    IngestionChannel.CONSOLE: SourceTrust.USER,
    IngestionChannel.AGENT_TOOL: SourceTrust.AGENT,
    IngestionChannel.AGENT_ADAPTER: SourceTrust.AGENT,
    IngestionChannel.TOOL_OUTPUT: SourceTrust.UNTRUSTED,
    IngestionChannel.WEB: SourceTrust.UNTRUSTED,
    IngestionChannel.UNKNOWN: SourceTrust.UNTRUSTED,
}


def source_trust_for_channel(channel: IngestionChannel | str | None) -> SourceTrust:
    """Map an ingestion channel to its trust level, defaulting to UNTRUSTED.

    Callers pass a channel chosen by server transport code, never a client
    supplied trust value. Unknown or invalid channel names stay UNTRUSTED.
    """
    if channel is None:
        return SourceTrust.UNTRUSTED
    try:
        resolved = IngestionChannel(channel)
    except ValueError:
        return SourceTrust.UNTRUSTED
    return _CHANNEL_TRUST.get(resolved, SourceTrust.UNTRUSTED)
