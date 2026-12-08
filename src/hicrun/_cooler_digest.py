"""Hash the data and interpretation attributes of each Cooler layer in bounded chunks."""
import hashlib
import json
import sys

import h5py
import numpy as np


VERSION = 'v2'


def _attr(value):
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='surrogateescape')
    if isinstance(value, (np.ndarray, np.generic)):
        return _attr(value.tolist())
    if isinstance(value, (list, tuple)):
        return [_attr(item) for item in value]
    return value


def digest(path):
    result = hashlib.sha256()

    def add(value):
        result.update(json.dumps(value, sort_keys=True).encode() + b'\0')

    add(VERSION)
    fields = ('storage-mode', 'bin-type', 'bin-size', 'genome-assembly', 'assembly')
    with h5py.File(path, 'r') as handle:
        layers = handle['resolutions'] if 'resolutions' in handle else {'/': handle}
        add({key: _attr(handle.attrs[key]) for key in fields if key in handle.attrs})
        for layer, group in sorted(layers.items()):
            add([layer, {key: _attr(group.attrs[key]) for key in fields if key in group.attrs}])
            for name in ('chroms', 'bins', 'pixels', 'indexes'):
                for column, values in sorted(group[name].items()):
                    add([name, column, values.shape])
                    if name == 'bins':
                        add({key: _attr(value) for key, value in values.attrs.items()
                             if key.lower().replace('_', '-') not in {'creation-date', 'created', 'timestamp'}})
                    if values.dtype.kind in 'OSU':
                        for start in range(0, len(values), 1 << 17):
                            add(values.asstr()[start:start + (1 << 17)].tolist())
                    else:
                        dtype = values.dtype.newbyteorder('<')
                        add(h5py.check_enum_dtype(values.dtype))
                        add(dtype.str)
                        for start in range(0, len(values), 1 << 17):
                            block = values[start:start + (1 << 17)].astype(dtype, copy=False)
                            if dtype.kind == 'f':
                                block[np.isnan(block)] = np.nan
                                block[block == 0] = 0
                            result.update(block.tobytes())
    return f'{VERSION}:{result.hexdigest()}'


if __name__ == '__main__':
    print(digest(sys.argv[1]))
