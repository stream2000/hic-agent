"""The suite never reads the developer's or the lab's settings (REVIEW-1 F1; root conftest.py)."""
import os
from pathlib import Path

from hicagent_config import Config


def test_settings_come_from_a_private_directory_and_the_synthetic_registry():
    config = Config()
    home = Path.home()
    assert not config.file.exists() and not str(config.file).startswith(str(home / '.config'))
    assert (config.registry / 'toy.yaml').is_file()
    for key in ('runs', 'references', 'images', 'scratch', 'workspaces'):
        assert getattr(config, key).is_relative_to(config.home)
    assert 'ANTHROPIC_API_KEY' not in os.environ
