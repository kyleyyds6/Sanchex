import shlex

from ..memory.store import MemoryStore


MEMORY_USAGE = """Memory commands:
  /memory pending [--tag TAG ...]
  /memory search QUERY [--tag TAG ...] [--status active|pending|rejected|archived|all]
  /memory approve ID [--supersede ID ...]
  /memory reject ID [--reason TEXT]
  /memory archive ID [--reason TEXT]"""


def memory_usage(error: str | None = None) -> str:
    return f"Error: {error}\n{MEMORY_USAGE}" if error else MEMORY_USAGE


def parse_tags_and_status(
    arguments: list[str],
    *,
    allow_status: bool = True,
) -> tuple[str, list[str], str] | None:
    query: list[str] = []
    tags: list[str] = []
    status = "active"
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in {"--tag", "--status"}:
            if token == "--status" and not allow_status:
                return None
            if index + 1 >= len(arguments) or arguments[index + 1].startswith("--"):
                return None
            value = arguments[index + 1]
            if token == "--tag":
                tags.append(value)
            else:
                status = value
            index += 2
            continue
        if token.startswith("--"):
            return None
        query.append(token)
        index += 1
    return " ".join(query), tags, status


def parse_supersedes(arguments: list[str]) -> tuple[str, list[str]] | None:
    if not arguments or arguments[0].startswith("--"):
        return None
    memory_id = arguments[0]
    supersedes: list[str] = []
    index = 1
    while index < len(arguments):
        if arguments[index] != "--supersede":
            return None
        index += 1
        start = index
        while index < len(arguments) and not arguments[index].startswith("--"):
            supersedes.append(arguments[index])
            index += 1
        if index == start:
            return None
    return memory_id, supersedes


def parse_reason(arguments: list[str]) -> tuple[str, str | None] | None:
    if not arguments or arguments[0].startswith("--"):
        return None
    if len(arguments) == 1:
        return arguments[0], None
    if arguments[1] != "--reason" or len(arguments) == 2:
        return None
    return arguments[0], " ".join(arguments[2:])


def execute_memory_command(
    store: MemoryStore,
    query: str,
) -> tuple[bool, str]:
    """Execute an exact main-CLI memory command without invoking the model."""
    stripped = query.strip()
    if not stripped or stripped.split(maxsplit=1)[0] != "/memory":
        return False, ""
    try:
        tokens = shlex.split(stripped, posix=True)
    except ValueError:
        return True, memory_usage("invalid quoting")
    if len(tokens) < 2:
        return True, MEMORY_USAGE

    action = tokens[1]
    arguments = tokens[2:]
    if action == "pending":
        parsed = parse_tags_and_status(arguments, allow_status=False)
        if parsed is None or parsed[0]:
            return True, memory_usage("invalid pending arguments")
        result = store.search("", tags=parsed[1], status="pending")
    elif action == "search":
        parsed = parse_tags_and_status(arguments)
        if parsed is None or not parsed[0]:
            return True, memory_usage("search requires a query")
        result = store.search(parsed[0], tags=parsed[1], status=parsed[2])
    elif action == "approve":
        parsed_approval = parse_supersedes(arguments)
        if parsed_approval is None:
            return True, memory_usage("invalid approve arguments")
        result = store.approve(
            parsed_approval[0],
            supersedes=parsed_approval[1],
            actor="user",
        )
    elif action in {"reject", "archive"}:
        parsed_reason = parse_reason(arguments)
        if parsed_reason is None:
            return True, memory_usage(f"invalid {action} arguments")
        memory_id, reason = parsed_reason
        if action == "reject":
            result = store.reject(
                memory_id,
                reason=reason or "rejected by user",
                actor="user",
            )
        else:
            result = store.archive(
                memory_id,
                reason=reason or "archived by user",
                actor="user",
            )
    else:
        return True, memory_usage("unknown memory command")
    return True, store.render_result(result)
