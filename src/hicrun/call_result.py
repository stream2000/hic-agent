"""The public result types, shared by measures, comparisons, queries and output handlers."""
import csv
from dataclasses import dataclass, field
from pathlib import Path

from hicrun import page
from hicrun.data import Dataset
from hicrun.definitions import MeasureError


@dataclass
class MeasureResult:
    """The .jobs field is a dict mapping each job label to its JobResult."""
    name: str
    record: dict
    params: dict
    changed: dict
    jobs: dict                      # label -> JobResult
    folder: Path
    dataset: Dataset = None
    per: str = 'sample'
    notes: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    call: dict = field(default_factory=dict)          # how it was called (to redo it on equal-depth maps)
    depth: dict = field(default_factory=dict)         # {sample: map_depth row} of the maps it read, directly or not
    equal_depth: list = field(default_factory=list)   # the equal-depth MeasureResults (one per draw), if drawn
    problems: list = field(default_factory=list)      # the call's gates (hicrun.result.problem: every kind is hard)
    choices: list = field(default_factory=list)       # the decisions of this call: changed, resolved, rules, decisions
    readings: list = field(default_factory=list)      # the measure's readings with this call's values (rs.readings)
    records: list = field(default_factory=list)       # the readings as the page gives them (hicrun.page records)
    forks: list = field(default_factory=list)         # the forks on the page (page.shown)
    text: str = ''                                    # the call's result file (RESULT.md), as printed
    card_lines: list = field(default_factory=list)    # lines of the card for people (units, weights, depth, ...)
    weights_line: str = ''                            # the card's line on the weights its maps were read with
    depth_line: str = ''                              # the card's line on the depth of the maps it read
    equal_gaps: str = ''                              # what its <column>_equal_depth columns lack (maps.equal_gaps)
    entry: int = None                                 # its run log line number, when the agent made the call
    depth_range: str = ''                             # full-depth support on a pileup page

    def tables(self, table=None):
        """{label: path} of one output table (the first declared output by default)."""
        table = table or next(iter(self.record.get('outputs') or {'out': None}))
        return {label: Path(job.tables[table]) for label, job in self.jobs.items() if table in job.tables}

    def table(self, table=None, label=None):
        paths = self.tables(table)
        if label is None:
            if not paths:
                raise MeasureError(f'{self.name} has no table {table or ""}: '
                                   + ('; '.join(e.splitlines()[0] for e in self.errors[:3]) if self.errors
                                      else 'no job wrote it (see the card)') + f'; card {self.folder}/CARD.md')
            if len(paths) != 1:
                raise MeasureError(f'{self.name} has one table per sample; give label= (one of {list(paths)})')
            return next(iter(paths.values()))
        return paths[label]

    @property
    def values_path(self):
        return self.folder / 'values.tsv'

    def values(self):
        if not self.values_path.exists():
            return []
        with self.values_path.open() as handle:
            return list(csv.DictReader(handle, delimiter='\t'))

    def card(self):
        return (self.folder / 'CARD.md').read_text()

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def gates(self):
        """The call's Problems section: its problems (every problem kind is hard, hicrun.result.KINDS)."""
        return self.problems

    @property
    def status(self):
        return page.status(self.gates, self.forks, failed=bool(self.jobs) and len(self.errors) == len(self.jobs))

    def __repr__(self):
        return (f'MeasureResult({self.name}: {self.status}; {len(self.jobs)} job(s); result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + ')')


@dataclass
class CompareResult:
    folder: Path
    rows: list
    design: dict
    entry: int = None              # its run log line number, when the agent made the call
    problems: list = field(default_factory=list)     # hicrun.result problems (the input's ones carried)
    choices: list = field(default_factory=list)
    beside: dict = field(default_factory=dict)       # {reading: its CompareResult}: the other readings of the question
    differs_by: dict = field(default_factory=dict)   # {reading: what it differs by}
    choose_by: dict = field(default_factory=dict)    # {reading: its `fork`, what choosing it or the compared one turns on}
    not_compared: dict = field(default_factory=dict)  # {reading: why it was not compared, and where it is}
    across: dict = field(default_factory=dict)       # {'<column> across <choice>': the design at each value (_compare_across)}
    yardstick: dict = field(default_factory=dict)    # {contrast: the strata at the reference and the change in each}
    paired: dict = field(default_factory=dict)       # {contrast: the change paired by key (pair_by), its summary}
    by_key: dict = field(default_factory=dict)        # {tuple of (column, value): CompareResult} for a keyed call
    chromosome_ranges: dict = field(default_factory=dict)
    depth: dict = field(default_factory=dict)        # {sample: nuclear trans share}
    depth_rows: dict = field(default_factory=dict)   # full map_depth rows for the Depth section
    compare_notes: dict = field(default_factory=dict)  # measure-specific context for strata and row keys
    order: dict = None                               # conditions the registry orders: the trend and the steps
    readings: list = field(default_factory=list)     # the Result as records (hicrun.page)
    forks: list = field(default_factory=list)        # the open forks among them (compare_page.records)
    text: str = ''                                   # the call's result file (RESULT.md)
    measured: object = None                          # the MeasureResult it compared (its figures are the call's)

    @property
    def path(self):
        return self.folder / 'comparison.tsv'

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def gates(self):
        """The call's Problems section: its problems (every problem kind is hard, hicrun.result.KINDS)."""
        return self.problems

    @property
    def status(self):
        return page.status(self.gates, self.forks)

    def card(self):
        return (self.folder / 'CARD.md').read_text()

    def __repr__(self):
        return (f'CompareResult({self.design.get("value")}: {self.status}; result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + ')')


@dataclass
class QueryResult:
    """The .results dict maps step names to MeasureResult or CompareResult objects, with comparisons keyed
    as comparisons.<metric> and failed comparisons recorded under the same keys in .step_errors.
    A query's result, given as records (hicrun.page): gates (hard problems: hic.gate), readings (hic.reading) and
    the forks the query declares (hic.fork: readings that are ways to read one thing, open or settled), with the design
    line, a subject line, the columns of each section's table, extra files for More and its detail (the report's every
    listed value and table). The runtime renders RESULT.md (the decision page), REPORT.md (every record in full, the
    steps, the detail) and steps.tsv, and gives its steps' hard problems as gates. Scripts read the records: .gates,
    .readings and .forks (each a list of dicts; an open fork on the page has its number in 'id', F1..Fk, a settled
    one 'settled')."""
    name: str
    folder: Path
    results: dict = field(default_factory=dict)       # step name -> MeasureResult / CompareResult
    entry: int = None                                 # its run log line number, when the agent made the call
    choices: list = field(default_factory=list)       # the query parameters the caller changed, and its decisions
    text: str = ''                                    # the call's result file (RESULT.md)
    gates: list = field(default_factory=list)         # the query's gates (hic.gate); after the call, every gate of
                                                      # the call (its own and its steps', merged by kind and object,
                                                      # naming the steps)
    readings: list = field(default_factory=list)      # hic.reading
    forks: list = field(default_factory=list)         # hic.fork; after the call, the forks on the page
    design: str = ''                                  # the design line (units, pairing, test, smallest p)
    subject: str = ''                                 # what was compared, on which data ('TNF vs Unstim, ...')
    columns: dict = field(default_factory=dict)       # {section: (value column, third column)} of its table
    more: list = field(default_factory=list)          # [(file, what)] for More, after REPORT.md and values.tsv
    detail: str = ''                                  # Markdown after the records in REPORT.md
    replaces: list = field(default_factory=list)      # step gates the query's own design replaces, each
                                                      # {'kind', 'object', 'items'}: not carried to its page (see
                                                      # _replaced); the step's own page keeps them
    depth: dict = field(default_factory=dict)         # {'ratio': <deeper over shallower cis contacts of the maps
                                                      # the query compares>, 'what': which maps}: with a depth
                                                      # parameter that declares `check:`, the Choices line says when
                                                      # the data put its full-depth value in question

    step_errors: dict = field(default_factory=dict)

    def __post_init__(self):
        # Queries can collect comparisons by metric (sometimes a tuple) and record a failed test as text.
        steps = {}

        def add(key, value):
            if isinstance(value, dict):
                for metric, step in value.items():
                    add(f'{key}.{metric}', step)
            elif isinstance(value, str):
                self.step_errors[key] = value
            else:
                if key in steps:
                    raise MeasureError(f'{self.name}: duplicate query step {key}')
                steps[key] = value

        for key, value in (self.results or {}).items():
            add(str(key), value)
        self.results = steps

    def report(self):
        return (self.folder / 'REPORT.md').read_text()

    @property
    def result_path(self):
        return self.folder / 'RESULT.md'

    @property
    def problems(self):
        """The call's gates (as MeasureResult.problems and CompareResult.problems)."""
        return self.gates

    @property
    def status(self):
        return page.status(self.gates, self.forks)

    def __repr__(self):
        return (f'QueryResult({self.name}: {self.status}; result file {self.result_path}'
                + (f'; run log line {self.entry}' if self.entry else '') + f'; steps: {", ".join(self.results)})')


def summary_rows(result, samples_by_label, *, column=None):
    spec = result.record.get('summary') or {}
    table = spec.get('table')
    cols = [column] if column is not None else spec.get('columns') or []

    def fields(row):
        return {c: row.get(c, '') for c in cols if column is None or c in row}
    rows = []
    for label, job in result.jobs.items():
        if job.error or table not in job.tables:
            continue
        with open(job.tables[table]) as handle:
            reader = list(csv.DictReader(handle, delimiter='\t'))
        sample = samples_by_label.get(label)
        units = result.call.get('units', 'registry')
        base = _registry_fields(label, sample, units)
        # a group measure over one map writes one row naming its sample: take that name, not the job label
        if table == 'agreement' or len(reader) > 1 or (result.per == 'group' and reader and reader[0].get('sample')):
            for row in reader:
                label2 = row.get('sample', label)
                rows.append({**_registry_fields(label2, samples_by_label.get(label2), units), **fields(row)})
        elif reader:
            rows.append({**base, **fields(reader[0])})
    return rows


REGISTRY_FIELDS = ('cohort', 'batch', 'series', 'replicate', 'paired_control', 'study_sample')


def _registry_fields(label, sample, units):
    """The columns a values.tsv row carries from the registry: the sample, and when it is a registered sample its
    condition, unit and each of REGISTRY_FIELDS it has."""
    out = {'sample': label}
    if sample is not None:
        out.update(condition=sample.condition, unit=sample.unit_for(units))
        out.update({k: sample.record[k] for k in REGISTRY_FIELDS if sample.record.get(k) not in (None, '')})
    return out


def arg_text(value, *, complete=False):
    """An argument as an example call writes it: a result by its measure, a long dict by its first entries."""
    if isinstance(value, (MeasureResult, CompareResult, QueryResult)):
        return f'<{getattr(value, "name", None) or "the"} result>'
    if isinstance(value, dict):
        entries = list(value.items()) if complete else list(value.items())[:2]
        items = [f'{k!r}: {arg_text(v, complete=complete)}' for k, v in entries]
        return '{' + ', '.join(items + (['...'] if len(entries) < len(value) else [])) + '}'
    if isinstance(value, Path):
        return repr(str(value))
    return repr(value)


def example_call(func, first, given, *, dataset=None, complete=False, include_none=()):
    """'hic.<func>(<first>, ds, k=v, ...)': the call as given, with the arguments `given` holds (a fixed one in its
    place), for an argument error to show one valid call."""
    args = [repr(first) if isinstance(first, str) else arg_text(first), 'ds' if dataset is None else repr(dataset)]
    args += [f'{k}={arg_text(v, complete=complete)}' for k, v in given.items() if v is not None or k in include_none]
    return f'hic.{func}(' + ', '.join(args) + ')'
