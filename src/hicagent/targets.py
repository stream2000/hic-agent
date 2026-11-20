"""What a sample's perturbation targets are (registry `samples.<name>.perturbation_target`, data/registry/FIELDS.md) and what
the lab vocabulary (vocabulary/group_classes/, each class's `targets`) says a target is: the lab-standard
way a question sorts samples into "cohesin and loaders", "cohesin unloaders" and "others (including control)" when the
registry declares no grouping of its own, and the one representative map per perturbation target of the selected-region
similarity (Nakato 2023 Fig. 7e).

The registry fact is read as registered: a target list (a single string is read as one target), `none` for a control or
vehicle. Nothing here reads a sample's name or condition; a sample without the field has no registered target and is
never given a class or a similarity label."""
NONE = 'none'
_NONE_KEY = 'NONE'


def registered(record):
    """The registered targets of a sample record as a list of strings (['none'] for a control or vehicle); None when the
    registry records none for it."""
    value = (record or {}).get('perturbation_target')
    if value is None or value == [] or value == '':
        return None
    values = [value] if isinstance(value, str) else list(value)
    return [str(v).strip() for v in values if str(v).strip()] or None


def is_control(targets):
    return targets is not None and [t.upper() for t in targets] == [_NONE_KEY]


def label(targets):
    """The name of a target set as the similarity labels it: the symbols in alphabetical order joined by +."""
    return '+'.join(sorted(dict.fromkeys(targets), key=str.upper))


def vocabulary(group_classes, class_key):
    """{SYMBOL: {class, name, source}} from the vocabulary's group classes (each class's `targets` entries:
    {names, source}); the class is class_key(name), as the compiler compares registered group values."""
    out = {}
    for c in group_classes or []:
        for entry in c.get('targets') or []:
            for name in entry.get('names') or []:
                out[str(name).upper()] = {'class': class_key(c['name']), 'name': c['name'], 'source': entry.get('source')}
    return out


def classify(targets, known):
    """(class name, why) of a target set by the lab vocabulary `known` ({SYMBOL: {class, name, source}}): the class every
    target belongs to (control and vehicle: `others`, the class "others (including control)" names them). None with the
    reason when a target is not in the vocabulary, when the targets fall in different classes, or when the sample has
    no registered target (targets None)."""
    if targets is None:
        return None, 'no registered perturbation target'
    keys = [t.upper() for t in targets]
    if keys == [_NONE_KEY]:
        entry = known.get(_NONE_KEY)
        return (entry['name'], 'control or vehicle') if entry else (None, 'the vocabulary does not place controls')
    unknown = [t for t in targets if t.upper() not in known]
    if unknown:
        return None, 'not in the lab vocabulary: ' + ', '.join(unknown)
    classes = {known[k]['name'] for k in keys}
    if len(classes) > 1:
        return None, 'targets in different classes: ' + ', '.join(f"{t} ({known[t.upper()]['name']})" for t in targets)
    return classes.pop(), '+'.join(targets)


def derived_grouping(dataset, known, reference_maps, exclude=()):
    """The registry's perturbation targets as a grouping by the lab vocabulary, for a registry that declares no grouping:
    ({value: [samples]}, {sample: why it has no class}) with the values the class names spelt with underscores
    (cohesin_and_loaders, cohesin_unloaders, others), the DRF reference map(s) `reference_maps` apart as `reference`
    (a reference is not one of its own comparison units). None when no sample records a target."""
    names = [s for s in dataset.samples if s not in set(exclude)]
    targets = {s: registered(dataset.samples[s]) for s in names}
    if all(t is None for t in targets.values()):
        return None
    held, unresolved = {}, {}
    for s in names:
        if s in reference_maps:
            held.setdefault('reference', []).append(s)
            continue
        cls, why = classify(targets[s], known)
        if cls is None:
            unresolved[s] = why
        else:
            held.setdefault(cls.replace(' ', '_'), []).append(s)
    return held, unresolved


def disagreements(dataset, held, kind, known, skip=()):
    """Samples whose registry-declared group (value in `held`, `kind[value]` its lab class or None) is not the class the
    lab vocabulary gives their targets: [{sample, declared, declared_class, targets, vocabulary_class}]. The declared
    grouping wins; these are reported. A sample the vocabulary cannot classify is not a disagreement, nor is a sample of
    `skip` (the DRF reference map: a role, not a class the registry assigned)."""
    out = []
    for value, members in held.items():
        declared_class = kind.get(value)
        for s in members:
            targets = registered(dataset.samples[s])
            cls, _ = classify(targets, known)
            if cls is None or s in skip:
                continue
            if declared_class is None or declared_class != _key_of(cls, known):
                out.append({'sample': s, 'declared': value, 'declared_class': declared_class,
                            'targets': list(targets), 'vocabulary_class': cls})
    return out


def _key_of(name, known):
    return next((v['class'] for v in known.values() if v['name'] == name), None)


def similarity_default(dataset, allowed):
    """One representative map per perturbation target among the perturbed samples (a control or vehicle is not a
    perturbation), the merged map when one exists: ({label: sample}, None) or (None, why not). The target of a sample is
    its registered target set (a double knockdown is its own target); several candidates for one target with no single
    merged map among them are not decided between: the default is withheld and says which targets."""
    targets = {s: registered(dataset.samples[s]) for s in allowed}
    if all(t is None for t in targets.values()):
        return None, {'reason': 'no_targets'}
    by_target = {}
    for s, t in targets.items():
        if t is not None and not is_control(t):
            by_target.setdefault(label(t), []).append(s)
    merged = lambda m: str(dataset.samples[m].get('map_kind') or '') == 'merged'
    picks, ambiguous = {}, {}
    for name, members in by_target.items():
        maps = [m for m in members if merged(m)]
        choose = maps if maps else members
        if len(choose) == 1:
            picks[name] = choose[0]
        else:
            ambiguous[name] = choose
    if ambiguous or not picks:
        return None, {'reason': 'ambiguous' if ambiguous else 'no_perturbed', 'ambiguous': ambiguous}
    return picks, None


def pc1_default(dataset, treated):
    """The maps whose compartment PC1 the lab standard's transition and profile part needs besides the reference map: one
    representative map per perturbation target on the treated side (`treated`, the sample names), the merged map where one
    exists (Nakato 2023 Fig. 7c/7d show the reference and one treated map, NIPBL; a PC1 for every sample is not what the
    figure reads). A target with several maps and no single merged map is not decided between: all its maps are kept (more
    PC1 than the figure needs, never fewer). ([sample, ...], None) or (None, why): no registered target, nothing is assumed."""
    targets = {s: registered(dataset.samples[s]) for s in treated}
    if all(t is None for t in targets.values()):
        return None, {'reason': 'no_targets'}
    by_target = {}
    for s, t in targets.items():
        if t is not None and not is_control(t):
            by_target.setdefault(label(t), []).append(s)
    merged = lambda m: str(dataset.samples[m].get('map_kind') or '') == 'merged'
    keep = []
    for members in by_target.values():
        maps = [m for m in members if merged(m)]
        choose = maps if len(maps) == 1 else members
        keep += [m for m in choose if m not in keep]
    # a treated sample with no registered target is kept too: it has no target to stand for
    keep += [s for s, t in targets.items() if t is None and s not in keep]
    return (keep, None) if keep else (None, {'reason': 'no_perturbed'})
