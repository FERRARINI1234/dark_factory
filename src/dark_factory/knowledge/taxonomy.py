"""The closed knowledge vocabulary: note kinds, relations and the folder where each kind lives."""

from __future__ import annotations

FOLDER_BY_TYPE: dict[str, str] = {
    "map": "",
    "glossary": "business",
    "entity": "business/entities",
    "rule": "business/rules",
    "metric": "business/metrics",
    "component": "architecture/components",
    "integration": "architecture/integrations",
    "decision": "architecture/decisions",
    "pattern": "patterns",
    "runbook": "operations",
    "module": "code",
    "spec": "history",
    "agent": "agents",
    "note": "notes",
}
TYPES = frozenset(FOLDER_BY_TYPE)

RELATIONS = frozenset(
    {
        "part_of",
        "depends_on",
        "uses",
        "applies_to",
        "implemented_in",
        "decided_in",
        "replaces",
        "contradicts",
        "tested_by",
        "example_of",
        "changed_in",
        "owned_by",
        "mentions",
    }
)
CONFIDENCES = frozenset({"verified", "inferred", "unconfirmed"})

KNOWLEDGE_REGIONS = ("business", "architecture", "patterns", "operations", "code", "history", "notes", "agents")
