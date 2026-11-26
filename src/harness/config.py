from dataclasses import dataclass


@dataclass
class Config:
    max_llm_calls: int = 25
    max_tool_calls: int = 10
    max_seconds: float = 120
    max_tokens: int = 2000
