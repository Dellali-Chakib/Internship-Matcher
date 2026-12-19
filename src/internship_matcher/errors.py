"""Diagnostics contain fixed codes only, never remote bodies or credentials."""


class ListenerError(Exception):
    def __init__(self, code: str, retry_after_seconds: float | None = None):
        super().__init__(code)
        self.code = code
        self.retry_after_seconds = retry_after_seconds


class RetryableFailure(ListenerError):
    pass


class InvalidData(ListenerError):
    pass


class StateError(ListenerError):
    pass
