"""LinProof: Local linearizability & consistency model verifier and concurrent history workbench."""

__version__ = "1.0.0"

from .models import (
    Operation,
    History,
    ObjectModel,
    get_model,
    list_models,
    freeze_value,
    unfreeze_value,
)
from .linearizability import (
    verify_linearizability,
    LinearizabilityResult,
    PartitionResult,
    WitnessAnalysis,
)
from .consistency import (
    verify_consistency_hierarchy,
    verify_sequential_consistency,
    verify_causal_consistency,
    verify_session_guarantees,
)
from .parser import parse_history, export_history
from .simulator import (
    list_protocols,
    simulate_protocol,
    recommend_repair,
    verify_repair,
)
from .presets import list_presets, get_preset

__all__ = [
    "__version__",
    "Operation",
    "History",
    "ObjectModel",
    "get_model",
    "list_models",
    "freeze_value",
    "unfreeze_value",
    "verify_linearizability",
    "LinearizabilityResult",
    "PartitionResult",
    "WitnessAnalysis",
    "verify_consistency_hierarchy",
    "verify_sequential_consistency",
    "verify_causal_consistency",
    "verify_session_guarantees",
    "parse_history",
    "export_history",
    "list_protocols",
    "simulate_protocol",
    "recommend_repair",
    "verify_repair",
    "list_presets",
    "get_preset",
]
