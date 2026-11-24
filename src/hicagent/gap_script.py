"""The script-step pointer shown beside a gap in a plan or a receipt."""

INPUT_LIMIT = 6


def script_step_hint(inputs=()):
    """Show a short list of available inputs without implying the plan has run."""
    ids = list(dict.fromkeys(inputs))
    if not ids:
        return 'If you can fill this gap with a script step, see describe(names=["script"]). No computed inputs were identified.'
    shown = ', '.join(ids[:INPUT_LIMIT])
    more = f' (+{len(ids) - INPUT_LIMIT} more in the plan or receipt)' if len(ids) > INPUT_LIMIT else ''
    return f'If you can fill this gap with a script step, see describe(names=["script"]) and reuse {shown}{more}.'


def run_gap_hint(receipt, failed_step=None):
    """Use delivered files or completed jobs. For a failure, prefer the actual upstream bindings."""
    jobs = receipt.get('steps') or []
    completed = {oid for job in jobs if job.get('status') == 'completed' for oid in job.get('outputs') or []}
    earlier = [row['object'] for row in receipt.get('earlier_objects') or [] if row.get('inputs')]
    if failed_step:
        available = completed | set(earlier)
        inputs = [oid for job in jobs if job.get('id') == failed_step and job.get('status') == 'failed'
                  for ids in (job.get('inputs') or {}).values() for oid in ids if oid in available]
        return script_step_hint(inputs)
    files = (receipt.get('delivery_info') or {}).get('files') or {}
    by_table = [row['path'] for row in receipt.get('delivers') or [] if row.get('path') in files]
    paths = [path for path, row in files.items() if row.get('source_object_id') and row.get('source') != 'engine_record']
    outputs = [oid for job in reversed(jobs) if job.get('status') == 'completed' for oid in job.get('outputs') or []]
    return script_step_hint([*by_table, *paths, *outputs, *earlier])
