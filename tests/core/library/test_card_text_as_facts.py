"""Card and first-page texts say facts, not judgments (I arms): the legend calls the rule's result a rule outcome, and the
one-sample lines name the flag the card prints ([single sample side]) rather than "weak evidence". Source-level, so it
needs no run."""
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[3] / 'assets' / 'sets' / 'core' / 'tools'


def read(name):
    return (TOOLS / name).read_text()


def test_the_card_legend_names_rule_outcomes_not_verdicts():
    cards = read('cards.py')
    for new in ('Result cards: ', "'Rule outcomes (the strict pairwise rule against replicate variation; each term is defined here; "
                'an outcome of the rule, not a conclusion about the biology): ', 'rule outcome (strict pairwise rule): ',
                '(each card: rule outcomes, numbers,', 'how strong an outcome is', 'not a rule outcome',
                '(that is the rule outcome, from replicate pairs)'):
        assert new in cards, new
    for old in ('f"Verdict cards: ', 'Verdict words (copy them as written)', 'not a verdict of the engine',
                'a verdict on one depth draw', 'the verdict on every pair named', '(that is the verdict, from replicate pairs)'):
        assert old not in cards, old


def test_one_sample_lines_name_the_flag_the_card_prints():
    for name in ('find_short.py', 'listing.py'):
        text = read(name)
        assert 'weak evidence' not in text, name
        assert '[single sample side]' in text, name


def test_the_pages_say_no_one_supplies_new_files_in_this_session():
    """Item 19: presence only."""
    sentence = 'No one will supply new or replacement files during this session'
    from hicagent.compiler import NO_NEW_FILES
    from hicagent.mcp_server import RULES
    assert sentence in NO_NEW_FILES and sentence in RULES and sentence in read('listing.py')
