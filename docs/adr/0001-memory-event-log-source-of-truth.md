# Use a local event log as the memory source of truth

Structured cross-session memory uses a bounded JSONL event log as its canonical
history and generates Markdown as a replaceable human-readable projection. A
mutable dual-write snapshot would be simpler, but it would erase review,
conflict, supersession, and expiry provenance and make partial-write recovery
ambiguous; event replay keeps those transitions explainable while remaining a
local standard-library implementation.
