"""Compile the worker identity from metadata. The runner verifies the image at dispatch."""

from .library.load import execution_image_identity
from .runners import worker_image


def step_execution_identity(config, library, environment):
    if config.get("runner", "image") == "host":
        return {"mode": "host"}
    name, path, record = worker_image(config, library, environment)
    if "://" in path:
        # The runner uses the resolved OCI digest, including an explicit transport override.
        record = dict(getattr(library, "image_records", {}).get(name, record), path=path)
    return {"mode": "image", **execution_image_identity(record)}
