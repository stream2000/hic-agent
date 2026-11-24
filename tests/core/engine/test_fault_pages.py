"""A page whose cause is a fault of the engine or the library does not tell the caller to change the call and send it again."""
from hicagent.mcp_server import crash_text, needs_page, refusal_page


def test_a_crash_page_does_not_say_the_line_above_says_what_the_call_needs():
    page = refusal_page('compose', None, crash_text('compose', KeyError('x')), fault=True).content[0].text
    assert page.splitlines()[-1] == 'Nothing ran; this is a fault of the engine, not something the call can change.'
    assert 'what the call needs' not in page


def test_a_page_of_library_defects_alone_does_not_say_to_send_the_call_again():
    defect = {'where': 'm', 'what': 'an internal value (x) that no call parameter sets is missing; this is a library defect, '
                                    'not something the call can give. Leave this measure out (see the last line).'}
    page = needs_page({'run_id': 'run-1', 'query': {'name': 'composed-1'}, 'errors': [defect], 'needs': []})
    assert 'send the call again' not in page and 'To run it' not in page
    assert page.splitlines()[-1].startswith('Nothing ran.') and 'leave this measure out' in page.splitlines()[-1]


def test_a_page_with_something_to_give_still_says_to_send_the_call_again():
    page = needs_page({'run_id': 'run-1', 'query': {'name': 'composed-1'},
                       'errors': [{'where': 'params.x', 'what': 'required parameter not given'}], 'needs': []})
    assert 'send the call again' in page
