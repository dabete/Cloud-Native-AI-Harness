import time
from dataclasses import dataclass


@dataclass
class BudgetStatus:
    tokens: int = 0
    llm_calls: int = 0
    tool_calls: int = 0
    seconds: float = 0.0


class Budget:
    def __init__(self, config):
        self.max_llm_calls = config.get("max_llm_calls", 25)
        self.max_tool_calls = config.get("max_tool_calls", 10)
        self.max_seconds = config.get("max_seconds", 120)
        self.max_tokens = config.get("max_tokens", 2000)
