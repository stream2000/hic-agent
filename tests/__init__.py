"""Shared builders for the test suite: synthetic data only (tests/fixtures), nothing under a lab data root."""
import sys

from tests.helpers.library_tree import library_tree

# Tests import the library's operators as `assets.operators...`, as a script step does; the asset repository holds them
# under sets/core and sets/lab, so the assembled test library (core + lab + synth) stands for `assets`.
sys.path.append(str(library_tree().parent))
