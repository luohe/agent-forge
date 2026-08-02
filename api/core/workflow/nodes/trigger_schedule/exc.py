"""Stub exceptions for the removed trigger_schedule workflow node."""


class ScheduleConfigError(Exception):
    """Raised when schedule configuration is invalid."""


class ScheduleNotFoundError(Exception):
    """Raised when a schedule plan cannot be found."""
