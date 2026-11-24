"""Every test leaves the working directory where it found it.

Many tests and fixtures `os.chdir` into their `tmp_path` (the toy workspace helpers, the module fixtures of the
engine tests). With `tmp_path_retention_policy = failed` a passing test's directory is deleted when it ends, and a worker
whose cwd is inside it then fails the next test's setup with FileNotFoundError from `os.getcwd()`. These autouse fixtures put
the cwd back after every test and after every module, so the class cannot recur. The fixtures are autouse, so they are
set up before (and torn down after) the `tmp_path` and any module fixture a test asks for.
"""
import os

import pytest

_HOME = os.path.realpath(os.path.dirname(os.path.dirname(__file__)))


def _here():
    try:
        return os.getcwd()
    except FileNotFoundError:   # the worker's cwd was deleted by something else: go to a directory that exists
        return _HOME


def _restore(path):
    try:
        os.chdir(path)
    except FileNotFoundError:
        os.chdir(_HOME)


@pytest.fixture(autouse=True)
def _restore_cwd_after_test():
    before = _here()
    yield
    _restore(before)


@pytest.fixture(autouse=True, scope='module')
def _restore_cwd_after_module():
    before = _here()
    yield
    _restore(before)
