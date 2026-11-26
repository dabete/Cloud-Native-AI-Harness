import time
from dataclasses import dataclass


class Budget:
    def __init__(self, config):
        self.max_llm_calls = config.get("max_llm_calls", 25)
        self.max_tool_calls = config.get("max_tool_calls", 10)
        self.max_seconds = config.get("max_seconds", 120)
        self.max_tokens = config.get("max_tokens", 2000)
        self.tokens = 0
        self.llm_calls = 0
        self.tool_calls = 0
        self.seconds = 0.0
