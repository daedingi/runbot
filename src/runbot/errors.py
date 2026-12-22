"""Failures that are reported to the person as one clear line."""


class RunbotError(Exception):
    """Something the person can act on; shown as a message, not a traceback."""
