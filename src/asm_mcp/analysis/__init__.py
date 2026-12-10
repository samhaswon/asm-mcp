"""Static instruction and microarchitecture analysis."""

from .comparison import compare_assembly, compare_compilers
from .instruction_census import instruction_census

__all__ = ["compare_assembly", "compare_compilers", "instruction_census"]
