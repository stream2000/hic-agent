"""Compile the worker identity from metadata. The runner verifies the image at dispatch."""

import platform

from .library.load import execution_image_identity
from .runners import cuda_device, cuda_identity, worker_image


def step_execution_identity(config, library, environment, *, cuda=False):
    if config.get("runner", "image") == "host":
        # No image runs the step: the Python and the environment the library names decide what its numbers are
        return {"mode": "host", "python": platform.python_version(), "environment": getattr(library, "environment", None)}
    name, path, record = worker_image(config, library, environment)
    if "://" in path:
        # The runner uses the resolved OCI digest, including an explicit transport override.
        record = dict(getattr(library, "image_records", {}).get(name, record), path=path)
    identity = {"mode": "image", **execution_image_identity(record)}
    if cuda_device(config, cuda) is not None:
        identity.update(cuda_identity(config))
    return identity
