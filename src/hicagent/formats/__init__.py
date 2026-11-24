"""Format reader scripts: one module per file format, each a set of functions over a file path that return plain
JSON-able data (the standard library and the format's own libraries; no import from hicagent, here or between the
modules). They are written to move into the asset sets as scripts with a declared environment. This file imports
nothing: the registry that turns their data into the contract's record is hicagent/readers.py."""
