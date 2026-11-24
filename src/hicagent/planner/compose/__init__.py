"""The composer: a list of measure names becomes a template (steps, parameters, outputs, delivery items).

Moved from the asset set's `tools/render.py` in stage 2.4-b. The engine names no set: what it needs to know of the
composing set beyond its measures, vocabulary, fragments, variants and comparisons is in the set's `composition.yaml`
(assetset.yaml `composition:`). A `Composer` is made for one library and lives for one call.
"""
from .assets import Assets
from .combine import Combine
from .family import Family
from .generate import Generate
from .select import Select


class Composer(Generate, Combine, Family, Select, Assets):
    """The composer of one library: `compose`, `measure_selection` and `comparison_steps` are its entries."""


def compose(library, request):
    """Generate the ordinary query fields and typed port targets for a group of measure includes."""
    return Composer(library).compose(request)


def measure_selection(library, request, measures=None):
    """Complete a measure list and read its switches without generating steps."""
    return Composer(library).measure_selection(request, measures)


def comparison_steps(library, name, bindings, params):
    """An authored comparison block. Its inputs are the registered measures' typed pair-value ports."""
    return Composer(library).comparison_steps(name, bindings, params)
