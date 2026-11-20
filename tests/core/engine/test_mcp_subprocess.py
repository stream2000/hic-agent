"""The MCP wire: which replies are errors, and the progress line. The server subprocess itself is exercised in
tests/e2e/test_mcp_subprocess.py."""
from hicagent.mcp_server import running_text, wire


def test_only_a_failed_run_is_an_error_on_the_wire():
    assert wire({'status': 'failed', 'errors': [{'what': 'actual operator error'}]}).is_error             # only a failed run is an error
    assert not wire({'status': 'needs_input', 'errors': [{'what': 'wrong parameter'}]}).is_error and not wire({'status': 'stopped', 'checks': []}).is_error


def test_the_progress_line_names_the_jobs_computing_now():
    from datetime import datetime
    assert running_text({'steps_done': 1}) == ''
    row = {'step': 'full.chain.script_segments', 'job': 'j1', 'operator': 'reference_drf_custardpy', 'since': '2026-11-17T10:00:00+00:00'}
    text = running_text({'running': [row, row, row, row, row]}, now=datetime.fromisoformat('2026-11-17T10:12:30+00:00'))
    assert 'full.chain.script_segments (reference_drf_custardpy) 12 min 30 s' in text and 'and 2 more' in text
