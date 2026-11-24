"""Copy-on-write storage for compile-only calls."""

from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .store import SqliteStore, write_text


class PreviewStore(SqliteStore):
    """Keep compiler metadata and imported payloads in a disposable workspace."""

    def __init__(self, root, live):
        super().__init__(root)
        self._live = live

    def get(self, object_id):
        try:
            return super().get(object_id)
        except FileNotFoundError:
            return self._live.get(object_id)

    def objects(self):
        return list({**dict(self._live.objects()), **dict(super().objects())}.items())

    def resolve(self, object_id):
        if not self._identity_path(object_id).is_file():
            return self._live.resolve(object_id)
        resolved = super().resolve(object_id)
        object_dir = self.root / 'objects' / object_id
        if resolved.path.is_relative_to(object_dir) and not resolved.path.exists():
            # A provenance rewrite can shadow an identity without duplicating its payload.
            inherited = self._live.root / resolved.path.relative_to(self.root)
            if inherited.is_file():
                return replace(resolved, path=inherited)
        return resolved

    def register(self, identity, staged_dir=None):
        object_id = identity['object_id']
        try:
            self.get(object_id)
        except FileNotFoundError:
            return super().register(identity, staged_dir)
        return object_id

    def reuse(self, key):
        local = super().reuse(key)
        return self._live.reuse(key) if local is None else local

    def save_imports(self, path):
        """Keep the compiler's private imports beside its explanation for confirmation."""
        objects = self.root / 'objects'
        if objects.exists():
            shutil.copytree(objects, path / 'objects', copy_function=os.link)
        overlay = self.root / 'external_sets.json'
        if overlay.exists():
            shutil.copyfile(overlay, path / 'external_sets.json')

    def restore_imports(self, path):
        """Restore staged objects to a fresh preview, where validation can still discard them."""
        for identity_path in sorted((path / 'objects').glob('*/identity.json')):
            identity = json.loads(identity_path.read_text())
            payload = identity_path.parent / 'data'
            oid = identity['object_id']
            if payload.is_dir():
                shutil.copytree(payload, self.root / 'objects' / oid / 'data', copy_function=os.link)
            self.rewrite(identity)
        overlay = path / 'external_sets.json'
        if overlay.exists():
            shutil.copyfile(overlay, self.root / 'external_sets.json')
        return json.loads(overlay.read_text()) if overlay.exists() else {}

    def publish(self):
        """Publish successfully validated imports without rereading mutable sources."""
        for path in sorted((self.root / 'objects').glob('*/identity.json')):
            identity = super().get(path.parent.name)
            try:
                self._live.get(identity['object_id'])
            except FileNotFoundError:
                payload = path.parent / 'data'
                self._live.register(identity, payload if payload.is_dir() else None)
            else:
                self._live.rewrite(identity)
        overlay = self.root / 'external_sets.json'
        if overlay.exists():
            write_text(self._live.root / 'external_sets.json', overlay.read_text())

    def read_history(self):
        return [*self._live.read_history(), *super().read_history()]

    def read_receipt(self, run_id):
        try:
            return super().read_receipt(run_id)
        except FileNotFoundError:
            return self._live.read_receipt(run_id)


@contextmanager
def preview_store(live):
    """Yield an isolated compile store. Callers own the copied dataset and final receipt.

    Use the live store for timing helpers that read history and receipts by path.
    Resolved paths for existing inputs are borrowed for reading. Newly imported
    payload paths are valid only inside this context.
    """
    with TemporaryDirectory(prefix='.preview-', dir=live.root) as directory:
        store = PreviewStore(Path(directory), live)
        try:
            try:
                overlay = (live.root / 'external_sets.json').read_bytes()
            except FileNotFoundError:
                pass
            else:
                (store.root / 'external_sets.json').write_bytes(overlay)
            yield store
        finally:
            store.close()  # its lease and lock file, before the directory is removed (NFS keeps open files)
