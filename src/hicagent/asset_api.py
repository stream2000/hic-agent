"""The only part of the engine an asset set may import.

Operators return StepOutput (and may read StepInput); checks return Verdict. A set's verdict cards put the accepted
checks on top of the page with accepted_lines (the chromosomes a run's chroms leaves out of a registered input with chrom_scope_lines), the same text the engine's reply without cards gives.
Everything else an asset needs lives in the asset set itself.
"""
from hicagent.checks import accepted_lines
from hicagent.chrom_scope import chrom_scope_lines, standard_default_lines
from hicagent.schema import StepInput, StepOutput, Verdict, sha256_file

__all__ = ['StepInput', 'StepOutput', 'Verdict', 'sha256_file', 'accepted_lines', 'chrom_scope_lines', 'standard_default_lines']
