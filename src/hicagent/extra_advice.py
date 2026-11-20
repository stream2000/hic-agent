"""Describe optional side products left out of a plan."""


def side_products(named, values, sources):
    out = []
    grouping = 'saddle_groupings'
    if 'compartment_strength' in named and values.get(grouping) in (['shared'], ['own']):
        shared = values[grouping] == ['shared']
        why = ('the call selected a single grouping' if sources.get(grouping) == 'caller' else
               'the shared control E1 supplies the requested saddle strength')
        out.append(dict(what='per-sample E1 saddle grouping' if shared else 'shared control E1 saddle grouping',
                        why=why, switch=grouping, value=['shared', 'own'], recommended=False))
    baseline = 'random_baseline'
    if 'boundary_retention' in named and baseline in values and not values[baseline]:
        why = ('the call set random_baseline=[]' if sources.get(baseline) == 'caller' else
               'the requested retention can be measured from the observed boundary calls')
        out.append(dict(what='random retention baseline', why=why, switch=baseline,
                        value=['enabled'], recommended=False))
    return out
