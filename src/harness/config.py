from dataclasses import dataclass


@dataclass
class Config:
    max_llm_calls: int
    max_tool_calls: int
    max_seconds: float
    max_tokens: int
