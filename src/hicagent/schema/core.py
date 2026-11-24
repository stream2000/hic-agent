"""Plain values passed between the engine and asset functions (ENGINE §7–8)."""
from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)


def sha256_bytes(value):
    return 'sha256:' + hashlib.sha256(value).hexdigest()


def sha256_json(value):
    return sha256_bytes(canonical_json(value).encode())


# A file record names its size under one of these keys: registries built at different times use size, size_bytes or
# (conversion provenance: source_hic, source_image) bytes.
SIZE_KEYS = ('size', 'size_bytes', 'bytes')


def recorded_size(record):
    return next((record[key] for key in SIZE_KEYS if key in record), None)


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            h.update(block)
    return 'sha256:' + h.hexdigest()


TYPE_PREFIX = {'matrix':'mat', 'insulation_track':'ins', 'boundary_set':'bnd',
               'boundary_delta':'bdl'}


def make_object_id(type_, content_hash, provenance, declared):
    return TYPE_PREFIX.get(type_, type_[:3]) + '-' + sha256_json(
        [type_, content_hash, provenance, declared]).split(':')[1][:12]


@dataclass
class Fact:
    value: Any
    source: str

    def to_dict(self):
        return asdict(self)


@dataclass
class Verdict:
    unit: str
    result: str
    measured: Any = None
    required: str = ''
    reason: str = ''

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class StepInput:
    object_id: str
    type: str
    path: Path
    internal: str | None
    facts: Mapping[str, Any]

    @property
    def uri(self):
        return f'{self.path}::{self.internal}' if self.internal else str(self.path)


@dataclass(frozen=True)
class StepContext:
    staging: Path
    tmp: Path
    nproc: int
    references: Mapping[str, Any]
    run_id: str = ''
    container: Any = None      # hicagent.container.ContainerRun for operators registered with `container`
    job_cores: int | None = None  # fixed grant explicitly requested for this step


@dataclass
class StepOutput:
    files: dict[str, Path]
    facts: dict[str, dict[str, Any]] = field(default_factory=dict)
    # read_bin_size optionally records the actual matrix resolution in bp. Use an int,
    # a sorted list for several layers, or a mapping from sample to its int or list.
    stats: dict[str, Any] = field(default_factory=dict)
