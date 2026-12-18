from dataclasses import dataclass, field


@dataclass
class TimingStats:
    """Live and average timing telemetry emitted during batch execution."""

    node_times: dict[str, float] = field(default_factory=dict)
    avg_node_times: dict[str, float] = field(default_factory=dict)
    last_node_id: str = ""
    last_node_duration: float = 0.0
    last_generation_duration: float = 0.0
    avg_generation_duration: float = 0.0
    completed_generations: int = 0
