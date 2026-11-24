"""The only part of the engine an asset set may import.

Operators return StepOutput (and may read StepInput); checks return Verdict. A set's verdict cards put the accepted
checks on top of the page with accepted_lines (the chromosomes a run's chroms leaves out of a registered input with chrom_scope_lines), the same text the engine's reply without cards gives.
A set's list pages and its cards read its measure catalog (registry, vocabulary, families and their depth words, what users say, the
switches, the combined verdicts and the verdict operator, the comparisons) with measure_index(set root).
Everything else an asset needs lives in the asset set itself.
"""
from hicagent.checks import accepted_lines
from hicagent.gap_script import run_gap_hint
from hicagent.chrom_scope import chrom_scope_lines, standard_default_lines
from hicagent.method_choices import method_choice_lines
from hicagent.quality import judge as judge_quality, rests_on_quality_line
from hicagent.readings_text import rests_on_line
from hicagent.step_names import plain as plain_step
from hicagent.schema import StepInput, StepOutput, Verdict, sha256_file
from hicagent.schema.file_facts import file_record


def measure_index(root):
    """The measure catalog of the set at `root`, for its list pages. Imported when called: the operators in a worker image
    import this module and do not need the composer."""
    from hicagent.catalog import of_root
    return of_root(root)


def run_stated_limits(receipt):
    """What the run said it could not do on this data (the receipt's dataset_notes that a job's data_notes gave and that begin with
    the tool that gave up), for the Trust list of a card. The same notes the run page and detail(section='limits') show. Imported
    when called, for the reason measure_index is."""
    from hicagent.delivery_summary import run_stated_limits as stated
    return stated(receipt)


__all__ = ['StepInput', 'StepOutput', 'Verdict', 'sha256_file', 'file_record', 'accepted_lines', 'chrom_scope_lines',
           'standard_default_lines', 'method_choice_lines', 'rests_on_line', 'judge_quality', 'rests_on_quality_line', 'run_gap_hint',
           'measure_index', 'run_stated_limits', 'plain_step']
