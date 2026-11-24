"""A card names, in one "Not shown here" line, the delivered tables of its measure that hold more than the card prints (per
chromosome, per sample, per position), by the path detail(section="table") reads and what each holds. Its summary tables and
plot data are not listed: the card's numbers come from the summaries, and a plot's table is the plot's."""
import csv

from hicagent.library import module_at
from tests.helpers.library_tree import REPO


def test_the_not_shown_line_names_the_delivered_tables_beyond_the_summaries(tmp_path):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    render = cards._catalog()
    tables = {'trans/trans_pairs.tsv': 'Trans contact ratio of each chromosome pair',
              'trans/chromosomes.tsv': 'Per-chromosome trans share',
              'plots/example.tsv': 'Plot data',
              'summary/levels.tsv': 'Summary levels'}
    items = []
    for name, quantity in tables.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', newline='') as stream:
            csv.writer(stream, delimiter='\t').writerows([['chrom', 'value'], ['chr1', 1]])
        items.append(dict(table=name, path=name, quantity=quantity))
    measure = dict(render.registry()['compartment_strength'], readings=None, e1_used=None)
    card = cards.card(measure, {}, items, tmp_path, {}, set(), render, [], depth='full depth only')
    for layer in ('brief', 'full'):
        [line] = [x for x in card[layer] if x.startswith(cards.COVERAGE_PREFIX)]
        assert 'trans/trans_pairs.tsv (Trans contact ratio of each chromosome pair)' in line
        assert 'trans/chromosomes.tsv (Per-chromosome trans share)' in line
        assert 'plots/example.tsv' not in line and 'summary/levels.tsv' not in line
