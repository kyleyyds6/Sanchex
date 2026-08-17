# Sanchex

Sanchex is a local coding agent that keeps operational conversation state and
durable reviewed knowledge as separate concepts.

## Language

**Memory**:
A bounded, durable statement that may remain useful across CLI sessions and
retains its type, tags, lifecycle, and provenance.
_Avoid_: Conversation summary, transcript

**Memory Candidate**:
A proposed Memory awaiting user review; it is not trusted and cannot be used as
active request context.
_Avoid_: Pending memory, remembered fact

**Active Memory**:
A user-approved Memory eligible for relevance retrieval and request injection.
_Avoid_: Accepted candidate, trusted prompt

**Rejected Candidate**:
A reviewed Memory Candidate the user declined, retained only as lifecycle
history.
_Avoid_: Deleted memory

**Archived Memory**:
A preserved but inactive Memory that is expired, superseded, conflicting, or
manually retired.
_Avoid_: Deleted memory, old fact

**Memory Event**:
An immutable record of a proposal, approval, rejection, or archival transition.
_Avoid_: Memory record, mutable row

**Source Reference**:
Bounded provenance that identifies the kind and opaque origin of a Memory
without retaining the underlying conversation or content source.
_Avoid_: Raw prompt, transcript link

**Supersession**:
The explicit relationship by which a newly approved Memory retires an older
Active Memory while preserving both histories.
_Avoid_: Update, overwrite

**Relevant Memory Set**:
The bounded subset of Active Memories selected for one current user request.
_Avoid_: Memory dump, full memory context
