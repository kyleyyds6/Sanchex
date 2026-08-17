from ..skills.catalog import list_skills, load_skill


def run_list_skills(query: str = "", offset: int = 0, limit: int = 20) -> str:
    """Search and page through available skill metadata."""
    return list_skills(query=query, offset=offset, limit=limit)


def run_load_skill(name: str, offset: int = 0) -> str:
    """Load one bounded chunk of a named skill manifest."""
    return load_skill(name, offset=offset)
