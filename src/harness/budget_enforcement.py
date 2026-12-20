import time


class Budget:
    def __init__(self, config):
        self.max_llm_calls = config.max_llm_calls
        self.max_tool_calls = config.max_tool_calls
        self.max_seconds = config.max_seconds
        self.max_tokens = config.max_tokens
        self.tokens = 0
        self.llm_calls = 0
        self.tool_calls = 0
        self.start_time = time.monotonic()

    def get_max_seconds(self):
        return self.max_seconds

    def get_max_tokens(self):
        return self.max_tokens

    def get_max_llm_calls(self):
        return self.max_llm_calls

    def get_tokens(self):
        return self.tokens

    def get_llm_calls(self):
        return self.llm_calls

    def update_tokens(self, extra_tokens):
        self.tokens = self.get_tokens() + extra_tokens

    def return_elapsed_time(self):
        return time.monotonic() - self.start_time

    def increment_llm_calls(self):
        self.llm_calls += 1

    def increment_tool_calls(self):
        self.tool_calls += 1

    def constraints_violated(self, include_tool_calls=True):
        constraints_violated = False
        issues = []
        # time
        if self.return_elapsed_time() >= self.get_max_seconds():
            constraints_violated = True
            issues.append(f"Violated time constraint of {self.get_max_seconds()}s.")

        # tokens
        if self.get_tokens() >= self.get_max_tokens():
            constraints_violated = True
            issues.append(
                f"Violated token constraint of {self.get_max_tokens()} tokens."
            )

        # llm calls
        if self.get_llm_calls() >= self.get_max_llm_calls():
            constraints_violated = True
            issues.append(
                f"Violated LLM call constraint of {self.get_max_llm_calls()} calls."
            )
        # tool calls
        if include_tool_calls and self.tool_calls >= self.max_tool_calls:
            constraints_violated = True
            issues.append(
                f"Violated tool call constraint of {self.max_tool_calls} calls."
            )
        return (constraints_violated, issues)

    def restore(self, llm_calls, tokens, seconds):
        """Carry on from what was used before a crash."""
        self.llm_calls = llm_calls
        self.tokens = tokens
        self.start_time = time.monotonic() - seconds

    def reset(self):
        self.start_time = time.monotonic()
        self.tokens = 0
        self.llm_calls = 0
        self.tool_calls = 0
