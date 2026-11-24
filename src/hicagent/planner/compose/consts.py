"""The composer's own constants: names of the engine's parameters and markers, not of any set. The set's names
are in its composition.yaml (planner/compose/assets.py reads them)."""

MARK = '# ---- generated below by tools/render.py from measures/ and vocabulary/; not written by hand ----\n'
# The template parameter naming the measures a call asks for: the engine computes only what they read (their outputs in
# `measure_outputs`, written below the outputs, and the steps those need; compiler.asked_outputs). Empty = all of them.
ASKED = 'measures'
READ = '@'   # a derived step's binding to another family's output, resolved once the families are put together
DEFAULT_KEYS = ('default', 'default_from', 'dataset_default')
MARK_KEYS = ('depth_match', 'only_with', 'choices', 'item_choices', 'enabled_by', 'report_off')   # markers the engine reads off a parameter (equal-depth switch; a parameter read only beside another; a switch the call turns on by giving a name its branch reads; an output reported as an off measure)
UNIMPLEMENTED = 'not_implemented'
SWITCH_ON = ['enabled']   # a vocabulary switch is on when given [enabled] (each switch's means: Switch: given [enabled] …)
NO_FAMILY = 'no family'   # catalog heading of measures outside every family
