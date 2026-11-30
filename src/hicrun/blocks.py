"""Evidence from independent blocks: whether a count is larger than another, or one share above another, beyond what
the blocks of the genome (chromosomes) vary by.

Items on one chromosome are not independent units: neighbouring boundaries, bin pairs, sites and segments share a
domain, an anchor, a compartment, a fit. An exact binomial or Fisher test that counts them as exchangeable is
optimistic where they cluster (18 hits from about ten clusters of sites) or where the count varies more between
chromosomes than a binomial allows (DI-HMM boundaries overdispersed 2 to 4 times). The evidence here comes from
the blocks instead, as the block intervals of the asset set (recipes/_spatial.py: the cluster bootstrap of Davison &
Hinkley 1997 §3.8, the ENCODE Genome Structure Correction kind, Bickel et al. 2010): in each of DRAWS draws as many
blocks as there are are drawn with replacement, every item of a drawn block enters with its multiplicity, the
statistic is recomputed, and the percentile 95 % interval is read. Fewer than FEWEST blocks holding items give no
interval (replicates_are_the_unit: fewer than three units, no spread). The draws are seeded (SEED), so the same items
give the same interval on every call.

Plain Python: the statistics are sums over a few dozen blocks."""
import random

DRAWS = 1000
SEED = 0
TAIL = 0.025
FEWEST = 3

_WEIGHTS = {}


def weights(n):
    """DRAWS lists of n multiplicities: n blocks drawn with replacement from n, seeded, the same for every call."""
    if n not in _WEIGHTS:
        rng = random.Random(SEED)
        out = []
        for _ in range(DRAWS):
            w = [0] * n
            for _ in range(n):
                w[rng.randrange(n)] += 1
            out.append(w)
        _WEIGHTS[n] = out
    return _WEIGHTS[n]


def quantile(values, q):
    """The q quantile of values, linear between order statistics (numpy's default)."""
    v = sorted(values)
    if not v:
        return None
    pos = q * (len(v) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def _interval(stats):
    stats = [s for s in stats if s is not None]
    if not stats:
        return None
    return quantile(stats, TAIL), quantile(stats, 1 - TAIL)


def held(blocks):
    """The blocks that hold items: names with a non-zero count."""
    return [b for b, (x, y) in blocks.items() if x or y]


def share_interval(blocks):
    """(low, high, n blocks) of the share a / (a + b) over the block draws; blocks = {block: (a, b)}. None with fewer
    than FEWEST blocks holding a or b. A share whose interval holds 0.5 does not set a apart from b."""
    names = sorted(held(blocks))
    if len(names) < FEWEST:
        return None
    a = [blocks[b][0] for b in names]
    t = [blocks[b][0] + blocks[b][1] for b in names]
    stats = []
    for w in weights(len(names)):
        n = sum(wi * ti for wi, ti in zip(w, t))
        stats.append(sum(wi * ai for wi, ai in zip(w, a)) / n if n else None)
    lo, hi = _interval(stats)
    return lo, hi, len(names)


def draws(counts, names):
    """[(count, total)] per draw of the items of `counts` ({block: (count, total)}) over the blocks `names`, drawn with
    replacement as many as there are; a block of `names` the counts lack enters with nothing. Computed once per set,
    so sets drawn over the same blocks are set against each other draw by draw."""
    k = [counts.get(b, (0, 0))[0] for b in names]
    n = [counts.get(b, (0, 0))[1] for b in names]
    return [(sum(wi * v for wi, v in zip(w, k)), sum(wi * v for wi, v in zip(w, n))) for w in weights(len(names))]


def difference_interval(x, y, names=None, dx=None, dy=None):
    """(low, high, n blocks) of share x minus share y; x, y = {block: (count, total)}. The blocks (`names`, default the
    blocks holding items of either) are drawn once for both: a drawn block brings the items of both sets on it, so sets
    on the same chromosomes vary together. `dx`, `dy`: their `draws` over `names`, when already computed. None with
    fewer than FEWEST blocks holding items of either set."""
    if len(set(held(x)) | set(held(y))) < FEWEST:
        return None
    names = sorted(names if names is not None else set(held(x)) | set(held(y)))
    dx = dx if dx is not None else draws(x, names)
    dy = dy if dy is not None else draws(y, names)
    found = _interval([(a / b - c / d) if b and d else None for (a, b), (c, d) in zip(dx, dy)])
    if found is None:
        return None
    return found[0], found[1], len(set(held(x)) | set(held(y)))
