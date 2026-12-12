"""Stable imports for asset scripts and other Python callers. The runtime uses the owning modules directly.

What a call found, kept as structure and rendered twice: the call's result file (RESULT.md, printed whole on stdout
when the agent's own call ends) and the card for people (CARD.md).

A problem is a dict:
  kind     one of KINDS: failed jobs, left out, balance, resolution, depth, validity, design
  object   what it is about (maps, balancing, arms, a parameter, a reading column)
  n, of    how many of how many (None when not counted); unit: what they count (samples, maps, arms, contrasts)
  items    the objects it holds for (sample names, regions), most affected first
  text     what happened in this call
  means    what it means for the reading
  action   what can be done: a registered parameter value, column or call
  from     where it comes from when not from this call itself (an input, an equal-depth branch, query steps)
  via      for a problem carried from an input: where it is written in full ({result, entry, n, of, items}: the input's
           result file, its run log line, and the counts there). Rendered as one line pointing there, unless this call
           found it too or its counts changed here
  measure  the measure that found it, for a measure-specific kind ('' for kinds that hold for maps whatever reads them)
Problems are merged by (kind, object, measure): one line per thing, whatever the number of objects or steps.

A choice is a dict {param, value, how, default, text}: how is 'changed' (the caller's), 'lab' (a laboratory default,
hicrun.settings; PROBLEMS.md lists it with the decisions), 'hicrun' (set by the runtime),
'resolved' (a default resolved for this call), 'rule' (an `auto` rule of the measure), 'default' (a parameter marked
`decision:`, at its default) or 'note' (a runtime decision named by its text).

Readings (a measure's `readings:`): main, also, beside and across, each {column, table, where, answers, differs_by,
of, basis}, with this call's values. An `also` reading is the main reading of another comparison the call makes (each
stratum read alone, every map against every other, the rows against a control). A beside reading with `differs_by` is
another way to read the reading named by `of` (a column; the main reading when left out); one without it measures
something else. The runtime prints the values; it judges nothing. Its one fact between two readings: where both are
signed (`change: true`, or each declares its `neutral` value), the rows of the other sign (sign_differences), written
in the row's third column as 'opposite sign to <reading>'."""
from hicrun.definitions import (  # noqa: F401
    ACROSS_KEYS, AUTO_KEYS, AssetError, DECLARED_KINDS, MeasureError, PROBLEM_KEYS, READING_KEYS,
    UNITS_PER_CONDITION, WHEN, WHEN_WORD, _pattern, _where_text, check_record, names_reading, neutral_of, num,
    reading_base, reading_key, reading_name,
)
from hicrun.result_values import (  # noqa: F401
    DIRECTION_WORDS, FEWEST_UNITS, ROW_INTERVALS, WITHIN_MAP, direction, direction_state, fork_differences, g,
    intervals, is_number, same_value, side, sign, size, span, with_interval,
)
from hicrun.problems import (  # noqa: F401
    GENERIC, KINDS, SHOWN_ITEMS, WHEN_SAID, carried, count_text as _count_text, declared_problems, first_clause,
    key, merge, pointer, problem, reads_balanced_trans, refused, when_words,
)
from hicrun.problem_page import (  # noqa: F401
    PAGE_SAID, PAGE_SECTIONS, RUNLOG_PROBLEMS, page_key, page_section, problems_page, runlog_problems,
)
from hicrun.choices import (  # noqa: F401
    NUMBER, decision_of, depth_check_choice, first_sentence, given_text, is_decision, param_choices,
    rule_choices, same_text_merged,
)
from hicrun.reading_rows import (  # noqa: F401
    FLAGS, POSITIONS, file_of as _file_of, id_columns, matches as _matches, pair_key as _strip, paired_rows,
    positional, reading_rows, sign_differences,
)
from hicrun.readings import (  # noqa: F401
    ACROSS_COMPARED, DEPTH_NOTE, EQUAL_DEPTH_CHOICE, across_at, across_of, across_reading as _across,
    across_values, direction_by_value, fork_reads, readings,
)
from hicrun.reading_text import (  # noqa: F401
    ACROSS_LISTED, BY_CELL, CONDITIONS_LISTED, GROUP_NAMES, PAIR_LOWEST_MAPS, PAIR_MATRIX_MAPS, ROWS_A_CONDITION,
    ROWS_A_CONDITION_ENDS, ROWS_LISTED, SIGN_SHOWN_ROWS, across_rows, against_text, basis_text, interval_text,
    labels_by_key as _labels, opposite_text, pair_matrix, pair_matrix_rows, pair_order_text, ranked_text,
    reading_value, row_labels as _row_labels,
)
from hicrun.compare_rows import (  # noqa: F401
    P_COLUMNS, batch_text, compare_effect_text, compare_p_text, compared_row, design_line, order_texts,
    primary_rows, reference_positions, reference_range_text, result_rows, stratum_effects, stratum_effects_text,
    test_row_text,
)
