"""Every file path a run reply and the deliverables page name exists once the run is done. The files are delivered into the
caller's directory, which is not the workspace (MCP milestone, 11-20: 21 answers linked workspace/result/…, a directory that
does not exist, because the only absolute path beside the relative result/… ones was the receipt's, under the workspace)."""
import re
from pathlib import Path

from hicagent.mcp_server import wire
from tests.helpers.engine import toy_workspace

PATH = re.compile(r'(?<![\w/.-])((?:/[\w.+-]+)*/?result/[\w./+-]+|/[\w.+-]+(?:/[\w.+-]+)+)')


def named_paths(text, base):
    """Each result/… or absolute path in the text, resolved the way the text says: relative ones against the directory it states."""
    stated = re.search(r'Delivered files are under (\S+) \(every result/… path below is relative to it\)', text)
    out = []
    for match in PATH.finditer(text):
        raw = match.group(1).rstrip('.,;:)')
        if 'result/' in raw and not raw.startswith('/'):
            assert stated, f'{raw} is relative and the reply states no directory'
            out.append(Path(stated.group(1)) / raw)
        elif raw.startswith('/') and 'result/' in raw:
            out.append(Path(raw))
    return out


def test_every_delivered_path_the_run_reply_and_the_deliverables_page_name_exists(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.run(query='time-course-endpoints', params={'chroms': ['chrA'], 'condition_order': ['Control', 'Treatment'],
                                                           'measures': ['decay_slope']})
    assert result['status'] == 'completed', result.get('errors')
    for reply in (wire(result).content[0].text, wire(ws.detail(result['run_id'], section='deliverables', page_size=500)).content[0].text):
        paths = named_paths(reply, tmp_path)
        assert paths, 'the reply names no delivered path'
        missing = [p for p in paths if not p.exists()]
        assert not missing, [line for line in reply.splitlines() if any(p.name in line for p in missing)]
    assert len(result['delivery_info']['files']) > 20                            # the reply lists only a count past 20 (mcp_server.shaped)
    [line] = re.findall(r'^Report for the user: .*$', wire(result).content[0].text, re.M)
    report = re.search(r'Report for the user: (\S+)', line).group(1)
    assert Path(report).is_absolute() and Path(report).is_file()                           # the file the agent is told to hand over
    assert Path(result['delivery_directory']) == tmp_path and not (Path(ws.store.root) / 'result').exists()                                   # the workspace is not where the files are
