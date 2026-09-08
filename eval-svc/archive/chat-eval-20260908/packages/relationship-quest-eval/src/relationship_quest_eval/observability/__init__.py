"""Langfuse prompt/dataset mirrors — evaluation tooling, not serving adapters.

Only the evaluation CLI and runners call these. The serving LLM adapters keep their own
`langfuse_tracing` provider option in `adapters/llm`; that is a provider flag, not a
prompt mirror. Moved from `adapters/observability` in hex alignment E.
"""
