"""Tests for `hic ui --build --public`, `--session` filtering, `--max-asset-kb` capping, and decoupled catalog."""
import hashlib
import json
import os
import re
import struct
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from hicrun import cli, config, ledger, runlog, ui
from hicrun.ui import Pages, build, live, public_transform, shell
from hicrun.ui.history import History


def _png_bytes(width=40, height=20, extra=0):
    """Minimal valid PNG header (for image_size/_wide) padded to at least `extra` extra bytes."""
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + struct.pack('>I', len(ihdr)) + b'IHDR' + ihdr + b'\x00' * (4 + extra)


def _assert_no_broken_links(site_root, *, require_csp=False):
    """Every local href/src in every generated HTML file resolves to an existing file under `site_root`,
    and no un-relativized root-relative links remain."""
    import base64
    html_files = sorted(site_root.rglob('*.html'))
    assert html_files
    for page in html_files:
        text = page.read_text(encoding='utf-8')
        # CSP script hash remains valid (sanitizer never mutates inline <script>)
        script_match = re.search(r'<script>(.*?)</script>', text, re.S)
        if require_csp:
            assert script_match, f'missing script in {page}'
        if script_match:
            digest = hashlib.sha256(script_match[1].encode()).digest()
            expected = "'sha256-" + base64.b64encode(digest).decode() + "'"
            assert expected in text, f'CSP script hash mismatch in {page}'

        for attr, raw in re.findall(r'\b(href|src)="([^"]+)"', text):
            url = unquote(raw)
            if url.startswith(('#', 'http://', 'https://', 'mailto:', 'data:')):
                continue
            assert not url.startswith('/'), f'un-relativized {attr}="{raw}" in {page.relative_to(site_root)}'
            rel_path = urlsplit(url).path
            if not rel_path:
                continue
            resolved = (page.parent / rel_path).resolve()
            assert resolved.is_relative_to(site_root.resolve()), (
                f'link escapes site root: {attr}="{raw}" in {page.relative_to(site_root)}'
            )
            assert resolved.is_file(), (
                f'broken {attr}="{raw}" in {page.relative_to(site_root)} (missing {resolved})'
            )


def _make_fixture(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    work.mkdir()
    reg = tmp_path / 'registry'
    reg.mkdir()

    # Referenced dataset + unreferenced private dataset in the machine registry
    lab_dir = '/data/lab'
    fake_tok = '-'.join(('sk', 'proj', 'a' * 24))
    fake_ssh = '@'.join(('alice', 'gpu01'))
    (reg / 'GSE_DEMO.yaml').write_text(
        'assembly: hg38\n'
        'samples:\n'
        '  ctrl_1:\n'
        '    condition: Control\n'
        '    replicate: 1\n'
        '    files:\n'
        '      mcool:\n'
        '        path: /home/testuser/data/ctrl_1.mcool\n'
        '        resolutions:\n'
        '          10000: {}\n'
        '          100000: {}\n'
        '  treat_1:\n'
        '    condition: Treated\n'
        '    replicate: 1\n'
        '    files:\n'
        '      mcool:\n'
        f'        path: {lab_dir}/treat_1.mcool\n'
        '        resolutions:\n'
        '          10000: {}\n'
        '          100000: {}\n',
        encoding='utf-8',
    )
    (reg / 'PRIVATE_LAB_COHORT.yaml').write_text(
        'assembly: mm10\n'
        'samples:\n'
        '  secret_sample:\n'
        '    condition: Private\n'
        '    files:\n'
        '      mcool:\n'
        '        path: /home/testuser/private/secret.mcool\n'
        '        resolutions:\n'
        '          25000: {}\n',
        encoding='utf-8',
    )
    (reg / 'UNREFERENCED_SECRET.yaml').write_text(
        'assembly: hg38\n'
        'samples:\n'
        '  hidden:\n'
        '    condition: Hidden\n'
        '    files:\n'
        '      mcool:\n'
        '        path: /home/testuser/hidden/secret.mcool\n'
        '        resolutions:\n'
        '          50000: {}\n',
        encoding='utf-8',
    )

    monkeypatch.setenv('HICRUN_REGISTRY', str(reg))
    monkeypatch.setattr(config, 'work', lambda: work)
    config.config.cache_clear()

    # External file read by the agent's script (outside work)
    ext_input = tmp_path / 'external_input.tsv'
    ext_input.write_text('x\ty\n1\t2\n', encoding='utf-8')

    # --- Session 1 (target public showcase session) ---
    sid1 = '20261212-100000-pub1'
    s1_dir = work / 'sessions' / sid1
    for sub in ('log', 'figures', 'tables', 'scripts', 'calls', 'report'):
        (s1_dir / sub).mkdir(parents=True)

    # Call 1 belonging to session 1
    call1_dir = work / 'queries' / 'loop_comparison-0'
    (call1_dir / 'figures').mkdir(parents=True)
    (call1_dir / 'RESULT.md').write_text(
        '# query loop_comparison\n\n'
        f'Folder: {call1_dir}\n\n'
        '## Result\n'
        '| reading | value |\n'
        '|---|---|\n'
        '| loop strength | Control 2.8; Treated 1.4 |\n\n'
        '## About\n'
        'Read from /home/testuser/secret/input_loops.bedpe.\n',
        encoding='utf-8',
    )
    (call1_dir / 'REPORT.md').write_text(
        '# Full report\n\n## Extra\nGenerated under /home/testuser/secret/work_copy.\n',
        encoding='utf-8',
    )
    (call1_dir / 'CARD.md').write_text(
        f'Card summary referencing {lab_dir}/internal_card.tsv.\n',
        encoding='utf-8',
    )
    (call1_dir / 'small.tsv').write_text(
        'region\tpath\tscore\n'
        'chr1:1-100\t/home/testuser/secret/cell_source.mcool\t2.8\n'
        f'chr2:1-100\t{lab_dir}/other.mcool\t1.4\n',
        encoding='utf-8',
    )
    # Oversized TSV (> 512 KB, ~600 KB)
    big_row = 'chr1\t10000\t20000\t' + ('A' * 100) + '\n'
    (call1_dir / 'huge.tsv').write_text(
        'chrom\tstart\tend\tpayload\n' + (big_row * 5200),
        encoding='utf-8',
    )
    assert (call1_dir / 'huge.tsv').stat().st_size > 512 * 1024

    # Oversized PNG (> 512 KB) to prove figures are ALWAYS copied regardless of --max-asset-kb
    big_png = _png_bytes(800, 400, extra=600 * 1024)
    (call1_dir / 'figures' / 'pileup.png').write_bytes(big_png)
    (s1_dir / 'figures' / 'call-1-pileup.png').write_bytes(big_png)
    (s1_dir / 'figures' / 'custom_plot.png').write_bytes(_png_bytes(300, 200))
    (s1_dir / 'scripts' / 'make_plot.py').write_text(
        f'inp = "{ext_input}"\n'
        'out = "figures/custom_plot.png"\n',
        encoding='utf-8',
    )
    # Pre-existing INTERNAL report with cost/server path (must NEVER be copied in --public mode!)
    (s1_dir / 'report' / 'report.html').write_text(
        '<html><body><p>Cost $1.23 On the server: cd /home/testuser/secret/internal_report.txt</p></body></html>',
        encoding='utf-8',
    )

    monkeypatch.setenv(runlog.SESSION_ENV, sid1)
    with runlog.call('query', 'loop_comparison'):
        ledger.append(
            kind='query',
            query='loop_comparison',
            folder=str(call1_dir),
            dataset='GSE_DEMO',
            assembly='hg38',
            samples={'ctrl_1': 'Control', 'treat_1': 'Treated'},
            params={'resolution': 10000, 'loops': '/home/testuser/secret/loops.bedpe'},
            changed={'loops': {'default': None, 'value': '/home/testuser/secret/loops.bedpe'}},
        )
        runlog.write('query', 'loop_comparison', 'ok', call1_dir / 'RESULT.md')
    # Record detached call argv containing a local path
    calls_dir = work / runlog.CALLS
    calls_dir.mkdir(exist_ok=True)
    (calls_dir / 'c1.json').write_text(json.dumps({
        'id': 'c1', 'number': 1, 'kind': 'query', 'name': 'loop_comparison',
        'session_id': sid1, 'started': '2026-12-12T10:01:00+00:00', 'state': 'ended',
        'argv': ['query', 'loop_comparison', 'GSE_DEMO', 'loops=/home/testuser/secret/loops.bedpe'],
    }), encoding='utf-8')

    answer_md = (
        '# Loop strength drops after treatment\n\n'
        'Loops drop by half in Treated compared with Control (call 1).\n\n'
        '![Pile-up comparison (call 1).](figures/call-1-pileup.png)\n\n'
        '![Custom scatter.](figures/custom_plot.png)\n\n'
        'Notes originally kept at `/home/testuser/secret/notes.txt` and '
        f'[large table]({call1_dir / "huge.tsv"}).\n'
    )
    (s1_dir / 'answer.md').write_text(answer_md, encoding='utf-8')

    transcript_events = [
        {'type': 'item.completed', 'item': {
            'id': 'r1', 'type': 'reasoning', 'text': 'SECRET_INTERNAL_THOUGHT_CODEX about /home/testuser/secret',
        }},
        {'type': 'assistant', 'message': {'content': [
            {'type': 'thinking', 'thinking': 'SECRET_INTERNAL_THOUGHT_CLAUDE private scratchpad'},
            {'type': 'text', 'text': 'Inspecting the dataset before running loop_comparison.'},
            {'type': 'tool_use', 'id': 't_read1', 'name': 'Read',
             'input': {'file_path': '/home/testuser/file.py'}},
            {'type': 'tool_use', 'id': 't_read2', 'name': 'Read',
             'input': {'file_path': '/home/testuser/secret/file.py'}},
            {'type': 'tool_use', 'id': 't_grep', 'name': 'Grep',
             'input': {'pattern': 'loops', 'path': '/home/testuser'}},
            {'type': 'tool_use', 'id': 't_bash', 'name': 'Bash',
             'input': {'command': 'hic query loop_comparison GSE_DEMO # /home/testuser/secret/run.sh'}},
        ]}},
        {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 't_read1', 'content': 'ok from /home/testuser/file.py'},
            {'type': 'tool_result', 'tool_use_id': 't_read2', 'content': f'token={fake_tok}'},
            {'type': 'tool_result', 'tool_use_id': 't_grep', 'content': f'match in {lab_dir}/output.tsv'},
            {'type': 'tool_result', 'tool_use_id': 't_bash',
             'content': f'Done; ssh -N -L 8765:127.0.0.1:8765 {fake_ssh}'},
        ]}},
        {'type': 'item.completed', 'item': {
            'id': 'f1', 'type': 'file_change',
            'changes': [{'path': '/home/testuser/patch.py', 'kind': 'edit'}],
            'status': 'completed',
        }},
        {'type': 'item.completed', 'item': {
            'id': 'm_final', 'type': 'agent_message', 'text': answer_md,
        }},
    ]
    (s1_dir / 'log' / 'transcript.jsonl').write_text(
        '\n'.join(json.dumps(e) for e in transcript_events) + '\n', encoding='utf-8',
    )
    (s1_dir / 'log' / 'prompt.md').write_text('Internal prompt text\n', encoding='utf-8')
    (s1_dir / 'log' / 'agent.stderr').write_text('stderr line\n', encoding='utf-8')

    (s1_dir / 'session.json').write_text(json.dumps({
        'id': sid1,
        'question': 'Compare loops in /home/testuser/secret/cohort.mcool',
        'agent': 'claude',
        'model': 'claude-opus-4-6',
        'status': 'done',
        'started': '2026-12-12T10:00:00+00:00',
        'ended': '2026-12-12T10:05:00+00:00',
        'cost_usd': 1.23,
        'answer': 'answer.md',
        'transcript': 'log/transcript.jsonl',
        'call_attribution': 'session_id',
        'data': ['GSE_DEMO'],
        'spec': {
            'question': 'Compare loops in /home/testuser/secret/cohort.mcool',
            'data': ['GSE_DEMO'],
            'cores': 16,
            'profile': {'name': 'internal-profile', 'harness': 'claude', 'model': 'claude-opus-4-6'},
            'submitted_by': 'alice_lab',
            'assets': {'ref': 'main', 'sha': 'abcdef1234567'},
        },
    }), encoding='utf-8')

    # --- Session 2 (unrelated private session) ---
    sid2 = '20261212-110000-other2'
    s2_dir = work / 'sessions' / sid2
    s2_dir.mkdir(parents=True)
    call2_dir = work / 'queries' / 'decay-0'
    call2_dir.mkdir(parents=True)
    (call2_dir / 'RESULT.md').write_text('# query decay\n\n## Result\nPrivate.\n', encoding='utf-8')
    monkeypatch.setenv(runlog.SESSION_ENV, sid2)
    with runlog.call('query', 'decay'):
        ledger.append(kind='query', query='decay', folder=str(call2_dir), dataset='PRIVATE_LAB_COHORT')
        runlog.write('query', 'decay', 'ok', call2_dir / 'RESULT.md')
    (s2_dir / 'answer.md').write_text('Private cohort answer.\n', encoding='utf-8')
    (s2_dir / 'session.json').write_text(json.dumps({
        'id': sid2,
        'question': 'Private cohort question',
        'agent': 'codex',
        'status': 'done',
        'started': '2026-12-12T11:00:00+00:00',
        'ended': '2026-12-12T11:02:00+00:00',
        'answer': 'answer.md',
        'call_attribution': 'session_id',
        'data': ['PRIVATE_LAB_COHORT'],
    }), encoding='utf-8')

    # --- Call 3 (outside any session) ---
    monkeypatch.delenv(runlog.SESSION_ENV, raising=False)
    call3_dir = work / 'measures' / 'outside_m'
    call3_dir.mkdir(parents=True)
    (call3_dir / 'RESULT.md').write_text('# measure outside_m\n\n## Result\nOutside.\n', encoding='utf-8')
    with runlog.call('measure', 'outside_m'):
        ledger.append(kind='measure', measure='outside_m', folder=str(call3_dir), dataset='PRIVATE_LAB_COHORT')
        runlog.write('measure', 'outside_m', 'ok', call3_dir / 'RESULT.md')

    return work, sid1, sid2, call1_dir


def test_public_build_with_session_filter_sanitizes_and_has_zero_broken_links(tmp_path, monkeypatch):
    work, sid1, sid2, _ = _make_fixture(tmp_path, monkeypatch)
    out = tmp_path / 'public-site'

    # Use unique suffix 'pub1' to exercise --session matching + --public mode
    rc = cli.main(['ui', '--work', str(work), '--build', str(out), '--public', '--session', 'pub1'])
    assert rc == 0

    # Expected pages exist: Home, Overview, Figures, Log, public Report, Call 1 + tabs, Dataset GSE_DEMO, Analyses
    expected_pages = [
        out / 'index.html',
        out / 'sessions' / sid1 / 'index.html',
        out / 'sessions' / sid1 / 'figures' / 'index.html',
        out / 'sessions' / sid1 / 'log' / 'index.html',
        out / 'sessions' / sid1 / 'report' / 'report.html',
        out / 'calls' / '1' / 'index.html',
        out / 'calls' / '1' / 'tables' / 'index.html',
        out / 'calls' / '1' / 'figures' / 'index.html',
        out / 'datasets' / 'index.html',
        out / 'datasets' / 'GSE_DEMO' / 'index.html',
        out / 'analyses' / 'index.html',
    ]
    for path in expected_pages:
        assert path.is_file(), f'expected page missing: {path}'

    # Excluded sessions, calls, outside groups, and unreferenced private datasets must NOT be built
    assert not (out / 'sessions' / sid2).exists()
    assert not (out / 'calls' / '2').exists()
    assert not (out / 'calls' / '3').exists()
    assert not (out / 'outside').exists()
    assert not (out / 'datasets' / 'PRIVATE_LAB_COHORT').exists()

    # Large table (>512 KB) is NOT copied anywhere under out/, while small.tsv and >512 KB PNG figures ARE copied
    assert not list(out.rglob('huge.tsv'))
    copied_small = list(out.rglob('small.tsv'))
    assert len(copied_small) == 1
    lab_dir = '/data/lab'
    assert '/home/testuser' not in copied_small[0].read_text(encoding='utf-8')
    assert lab_dir not in copied_small[0].read_text(encoding='utf-8')
    assert '…/cell_source.mcool' in copied_small[0].read_text(encoding='utf-8')

    copied_pngs = list(out.rglob('*.png'))
    assert any(p.name == 'pileup.png' and p.stat().st_size > 512 * 1024 for p in copied_pngs)
    assert any(p.name == 'call-1-pileup.png' and p.stat().st_size > 512 * 1024 for p in copied_pngs)

    # Tables tab renders HTML 10-row preview for huge.tsv with size text and NO download link to huge.tsv
    tables_html = (out / 'calls' / '1' / 'tables' / 'index.html').read_text(encoding='utf-8')
    assert 'huge.tsv' in tables_html
    assert '(preview only)' in tables_html
    assert 'AAAAAAAAAA' in tables_html                    # preview table rows rendered
    assert 'download="call-1-huge.tsv"' not in tables_html
    assert 'download="call-1-small.tsv"' in tables_html

    # Overview keeps inline call markers + call page link, and sanitizes script reads
    overview_html = (out / 'sessions' / sid1 / 'index.html').read_text(encoding='utf-8')
    assert 'href="#call-1"' in overview_html
    assert 'href="../../calls/1/index.html"' in overview_html
    assert 'href="../../sessions/' + sid1 + '/report/report.html"' in overview_html
    assert '…/external_input.tsv' in overview_html

    # Log page keeps sanitized commands/tools and omits thoughts & Log files
    log_html = (out / 'sessions' / sid1 / 'log' / 'index.html').read_text(encoding='utf-8')
    assert 'Inspecting the dataset' in log_html
    assert '…/file.py' in log_html
    assert '…/patch.py' in log_html
    assert 'Call 1' in log_html

    # Copied REPORT.md / CARD.md are sanitized too
    copied_reports = list(out.rglob('REPORT.md')) + list(out.rglob('CARD.md'))
    assert len(copied_reports) == 2
    for doc in copied_reports:
        txt = doc.read_text(encoding='utf-8')
        assert '/home/testuser' not in txt and lab_dir not in txt

    # Zero private leaks across EVERY generated text/HTML file
    forbidden = [
        'On the server',
        'Registered in',
        'Take it home',
        'Log files',
        '$1.23',
        'alice_lab',
        'internal-profile',
        '/home/testuser',
        'testuser/',
        lab_dir,
        'SECRET_INTERNAL_THOUGHT_CODEX',
        'SECRET_INTERNAL_THOUGHT_CLAUDE',
        '-'.join(('sk', 'proj', 'a' * 24)),
        '@'.join(('alice', 'gpu01')),
        'PRIVATE_LAB_COHORT',
        sid2,
        'internal_report.txt',
        str(work),
    ]
    text_suffixes = {'.html', '.md', '.tsv', '.csv', '.txt', '.json', '.py', '.sh'}
    for path in sorted(out.rglob('*')):
        if path.is_file() and path.suffix.lower() in text_suffixes:
            content = path.read_text(encoding='utf-8', errors='replace')
            for needle in forbidden:
                assert needle not in content, f'leak {needle!r} found in {path.relative_to(out)}'

    # Zero broken links & valid CSP script hashes across every HTML file
    _assert_no_broken_links(out, require_csp=True)

    # --public without --session still excludes unreferenced registry datasets
    all_pub = tmp_path / 'public-all'
    assert cli.main(['ui', '--work', str(work), '--build', str(all_pub), '--public']) == 0
    assert (all_pub / 'datasets' / 'GSE_DEMO' / 'index.html').is_file()
    assert not (all_pub / 'datasets' / 'UNREFERENCED_SECRET').exists()
    assert 'UNREFERENCED_SECRET' not in (all_pub / 'datasets' / 'index.html').read_text(encoding='utf-8')
    _assert_no_broken_links(all_pub, require_csp=True)


def test_max_asset_kb_zero_copies_large_tables_and_custom_limit_caps_non_public(tmp_path, monkeypatch):
    work, sid1, _, _ = _make_fixture(tmp_path, monkeypatch)

    # --max-asset-kb 0 disables capping even in --public mode
    unlimited = tmp_path / 'public-unlimited'
    assert cli.main(['ui', '--work', str(work), '--build', str(unlimited),
                     '--public', '--session', sid1, '--max-asset-kb', '0']) == 0
    assert len(list(unlimited.rglob('huge.tsv'))) == 1
    assert 'download="call-1-huge.tsv"' in (unlimited / 'calls' / '1' / 'tables' / 'index.html').read_text(encoding='utf-8')
    _assert_no_broken_links(unlimited)

    # Custom cap works without --public too, while still copying figures
    capped = tmp_path / 'capped-normal'
    assert cli.main(['ui', '--work', str(work), '--build', str(capped),
                     '--session', sid1, '--max-asset-kb', '10']) == 0
    assert not list(capped.rglob('huge.tsv'))
    assert any(p.name == 'pileup.png' for p in capped.rglob('*.png'))
    _assert_no_broken_links(capped)


def test_session_selection_and_cli_flag_validation(tmp_path, monkeypatch, capsys):
    work, sid1, sid2, _ = _make_fixture(tmp_path, monkeypatch)

    # Flags without --build fail cleanly
    for bad_args in (
        ['ui', '--work', str(work), '--public'],
        ['ui', '--work', str(work), '--session', sid1],
        ['ui', '--work', str(work), '--max-asset-kb', '128'],
    ):
        assert cli.main(bad_args) == 2
        assert '--build' in capsys.readouterr().err

    # Negative --max-asset-kb fails cleanly
    assert cli.main(['ui', '--work', str(work), '--build', str(tmp_path / 'neg'), '--max-asset-kb', '-1']) == 2
    assert '0 or greater' in capsys.readouterr().err

    # Unknown session fails cleanly
    assert cli.main(['ui', '--work', str(work), '--build', str(tmp_path / 'missing'), '--session', 'nope']) == 2
    assert 'no session matching' in capsys.readouterr().err

    # Ambiguous prefix '20261212' matches both sessions -> fails cleanly
    assert cli.main(['ui', '--work', str(work), '--build', str(tmp_path / 'ambig'), '--session', '20261212']) == 2
    assert 'matches multiple sessions' in capsys.readouterr().err

    # Repeatable --session (prefix + suffix, plus duplicate) builds both sessions cleanly, excluding outside call 3
    both = tmp_path / 'both-sessions'
    assert cli.main(['ui', '--work', str(work), '--build', str(both),
                     '--session', '20261212-100000', '--session', 'other2', '--session', sid1]) == 0
    assert (both / 'sessions' / sid1 / 'index.html').is_file()
    assert (both / 'sessions' / sid2 / 'index.html').is_file()
    assert (both / 'calls' / '1' / 'index.html').is_file()
    assert (both / 'calls' / '2' / 'index.html').is_file()
    assert not (both / 'calls' / '3').exists()
    assert not (both / 'outside').exists()
    _assert_no_broken_links(both)


def test_live_short_path_bypass_and_thought_omission(tmp_path):
    folder = tmp_path / 'sess'
    folder.mkdir()
    transcript = [
        {'type': 'item.completed', 'item': {'id': 'r1', 'type': 'reasoning', 'text': 'internal reasoning'}},
        {'type': 'item.completed', 'item': {
            'id': 'fc1', 'type': 'file_change',
            'changes': [{'kind': 'edit', 'path': '/home/alice/answer.md'},
                        {'kind': 'add', 'path': '~bob/notes/plan.txt'}],
            'status': 'completed',
        }},
        {'type': 'assistant', 'message': {'content': [
            {'type': 'thinking', 'thinking': 'internal thinking'},
            {'type': 'tool_use', 'id': 'u1', 'name': 'Read', 'input': {'file_path': '/home/alice/answer.md'}},
            {'type': 'tool_use', 'id': 'u2', 'name': 'Grep', 'input': {'pattern': 'x', 'path': '/home/alice'}},
            {'type': 'tool_use', 'id': 'u3', 'name': 'Bash',
             'input': {'command': 'cat /Users/alice/secret.mcool::/resolutions/10000'}},
        ]}},
    ]
    (folder / 'transcript.jsonl').write_text('\n'.join(json.dumps(e) for e in transcript) + '\n', encoding='utf-8')
    scrub = public_transform(tmp_path)

    # Default (non-public) keeps thoughts and normal short paths
    normal = live.events({'directory': folder, 'status': 'done'})
    assert [e['kind'] for e in normal] == ['thought', 'tool', 'thought', 'tool', 'tool', 'command']
    assert normal[3]['summary'] == 'alice/answer.md'

    # Public mode omits thoughts and scrubs BEFORE _short_path
    pub = live.events({'directory': folder, 'status': 'done'}, transform=scrub, public=True)
    assert [e['kind'] for e in pub] == ['tool', 'tool', 'tool', 'command']
    assert pub[0]['summary'] == 'edit …/answer.md, add …/plan.txt'
    assert pub[1]['summary'] == '…/answer.md'
    assert pub[1]['detail'] == 'path: …/answer.md'
    assert pub[2]['summary'] == 'x in [local path]'
    assert pub[3]['command'] == 'cat …/secret.mcool::/resolutions/10000'
    dumped = json.dumps(pub)
    assert 'alice' not in dumped and 'bob' not in dumped and 'internal' not in dumped

    # public_transform preserves public URLs and cooler layer URIs while scrubbing bare home dirs and credentials
    assert scrub('https://example.org/a/b/c.mcool') == 'https://example.org/a/b/c.mcool'
    assert scrub('https://alice:pw123@example.org/a/b') == 'https://[redacted]example.org/a/b'
    assert scrub('/home/alice') == '[local path]'
    assert scrub('/Users/bob/') == '[local path]'
    assert scrub('~carol/dir/file.tsv') == '…/file.tsv'
    assert scrub('See /home/alice/project/data.mcool::/resolutions/10000.') == 'See …/data.mcool::/resolutions/10000.'


def test_non_public_build_unchanged_and_catalog_decoupled_from_export_instructions(tmp_path, monkeypatch):
    work, sid1, sid2, _ = _make_fixture(tmp_path, monkeypatch)
    out = tmp_path / 'normal-site'
    assert cli.main(['ui', '--work', str(work), '--build', str(out)]) == 0

    # Non-public build retains all sessions, outside calls, private datasets, server/cost/log metadata, and large tables
    assert (out / 'sessions' / sid1 / 'index.html').is_file()
    assert (out / 'sessions' / sid2 / 'index.html').is_file()
    assert (out / 'outside' / '1' / 'index.html').is_file()
    assert (out / 'datasets' / 'PRIVATE_LAB_COHORT' / 'index.html').is_file()
    assert len(list(out.rglob('huge.tsv'))) == 1

    s1_html = (out / 'sessions' / sid1 / 'index.html').read_text(encoding='utf-8')
    assert 'On the server' in s1_html
    assert 'Take it home' in s1_html
    assert '$1.23' in s1_html
    assert 'internal-profile' in s1_html
    assert 'alice_lab' in s1_html

    ds_html = (out / 'datasets' / 'index.html').read_text(encoding='utf-8')
    assert 'Registered in' in ds_html
    assert 'PRIVATE_LAB_COHORT' in ds_html

    log_html = (out / 'sessions' / sid1 / 'log' / 'index.html').read_text(encoding='utf-8')
    assert 'Log files' in log_html
    assert 'SECRET_INTERNAL_THOUGHT_CLAUDE' in log_html

    # Decoupled include_catalog vs export_instructions
    hist = History(work)
    decoupled = tmp_path / 'decoupled'
    decoupled.mkdir()
    build(hist, decoupled, sessions=[hist.sessions[-1]], calls=hist.sessions[-1]['items'],
          export_instructions=False, include_catalog=True, catalog_groups=[])
    assert (decoupled / 'analyses' / 'index.html').is_file()
    assert 'Take it home' not in (decoupled / 'sessions' / sid1 / 'index.html').read_text(encoding='utf-8')

    # Backward-compatible export.py call (export_instructions=False without include_catalog -> no catalog)
    legacy = tmp_path / 'legacy'
    legacy.mkdir()
    build(hist, legacy, sessions=[hist.sessions[-1]], calls=hist.sessions[-1]['items'],
          datasets={}, export_instructions=False)
    assert not (legacy / 'analyses').exists()
