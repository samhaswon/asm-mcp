class ReferenceError(Exception):
    """Report invalid input, unavailable reference data, or a database failure."""


class ToolchainError(Exception):
    """Report invalid toolchain input, backend diagnostics, or a resource limit."""
