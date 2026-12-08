"""Runtime settings shared by the engine and independent benchmark code."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import yaml


def _xdg(name, fallback):
    return Path(os.environ.get(name) or Path.home() / fallback).expanduser()


class Config:
    def __init__(self):
        explicit = os.environ.get('HICAGENT_CONFIG')
        self.file = Path(explicit).expanduser() if explicit else (
            _xdg('XDG_CONFIG_HOME', '.config') / 'hicagent/config.yaml')
        self.file = self.file.absolute()
        if explicit or self.file.exists():
            values = yaml.safe_load(self.file.read_text())
            if values is not None and not isinstance(values, dict):
                raise ValueError(f'{self.file}: expected a mapping of settings')
            self.values = values or {}
        else:
            self.values = {}
        if 'presentation' in self.values:
            raise ValueError(f"{self.file}: 'presentation' is retired. Layered is the only presentation. Remove the 'presentation' key.")
        if 'HICAGENT_PRESENTATION' in os.environ:
            raise ValueError('HICAGENT_PRESENTATION is retired. Layered is the only presentation. Unset HICAGENT_PRESENTATION.')
        self.home = self.path('home', _xdg('XDG_DATA_HOME', '.local/share') / 'hicagent')

    def get(self, key, default=None, *, env=None):
        return os.environ.get(env or f'HICAGENT_{key.upper()}') or self.values.get(key, default)

    def _path(self, value):
        return (self.file.parent / Path(value).expanduser()).absolute()

    def path(self, key, default=None):
        if value := os.environ.get(f'HICAGENT_{key.upper()}'):
            return Path(value).expanduser().absolute()
        value = self.values.get(key)
        return self._path(value) if value is not None else default

    @property
    def export_code_package(self):
        """Deliver standalone code when a run finishes."""
        return str(self.get('export_code_package', True)).lower() not in ('false', 'off', 'no', '0')

    @property
    def registry(self):
        return self.path('registry', self.home / 'registry')

    @property
    def references(self):
        return self.path('references', self.home / 'references')

    @property
    def images(self):
        return self.path('images', self.home / 'images')

    @property
    def runs(self):
        return self.path('runs', self.home / 'runs')

    @property
    def workspaces(self):
        return self.path('workspaces', self.home / 'workspaces')

    @property
    def scratch(self):
        return self.path('scratch', self.home / 'scratch')

    @property
    def cache(self):
        return self.path('cache', _xdg('XDG_CACHE_HOME', '.cache') / 'hicagent')

    @property
    def input_roots(self):
        return tuple(self._path(root).resolve() for root in self.values.get('input_roots', ()))

    def reference_path(self, record, bundled_root):
        path = Path(record['path']).expanduser()
        if record.get('external'):
            return self.references / path
        return (Path(bundled_root) / path).resolve()

    def image_path(self, name, record):
        """Where image `name` runs from on this host. A registered image with a local build runs its SIF under the images
        root (HICAGENT_IMAGES, the config's `images:`, else <home>/images), whether or not a root is set: a run never
        pulls its registry path. Only `container_images[name]`, an explicit choice, may name a registry URL, and a
        record with nothing but a registry path keeps it, for hicagent.container.image_unavailable to refuse.
        A workspace registration runs from the absolute SIF path it recorded."""
        if record.get('workspace'):
            return record['local']
        override = self.values.get('container_images', {}).get(name)
        if override is None and '://' in record['path']:
            override = record.get('local')
        value = override or record['path']
        if urlsplit(value).scheme:
            return value
        return str(self.images / Path(value).expanduser())


def registry_file(location, dataset):
    location = Path(location)
    if location.suffix in ('.yaml', '.yml') and not location.is_dir():
        if location.stem != dataset:
            raise ValueError(f'Dataset {dataset!r} does not match registry filename {location.name!r}')
        return location
    return location / f'{dataset}.yaml'
