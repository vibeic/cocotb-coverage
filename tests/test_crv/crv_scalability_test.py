# Scalability test for the crv constraint solver.
#
# crv._resolve() used to materialise the ENTIRE hard-constraint solution set
# (problem.getSolutions() -> a Python list, then a Cartesian product), which is
# O(|solutions|) memory and OOMs on wide domains. When no distribution weighting
# applies, that reduces to a uniform pick over the solution set, so the solver
# output can be streamed and reservoir-sampled in O(1) memory with an identical
# (uniform) distribution.
#
# The memory gate is unfakeable: tracemalloc peak on a wide-domain problem. The
# materialising implementation provably exceeds the bound (tens of MB); the
# reservoir implementation stays flat (well under it). Correctness is pinned
# separately: every drawn solution must satisfy the hard constraint, and the
# sampler must still spread across the solution space.

import tracemalloc

from cocotb_coverage import crv


class _WideRelational(crv.Randomized):
    """Two constrained random vars with a relational HARD constraint and NO
    distribution -> exercises the implicit-constraint solver path."""

    def __init__(self, n):
        crv.Randomized.__init__(self)
        self.x = 0
        self.y = 0
        self.add_rand("x", list(range(n)))
        self.add_rand("y", list(range(n)))
        # args must be in alphabetical order per crv's convention
        self.add_constraint(lambda x, y: x < y)


def _randomize_peak_bytes(obj):
    tracemalloc.start()
    tracemalloc.reset_peak()
    obj.randomize()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak


def test_reservoir_pick_satisfies_constraint():
    obj = _WideRelational(40)
    for _ in range(200):
        obj.randomize()
        assert 0 <= obj.x < 40
        assert 0 <= obj.y < 40
        assert obj.x < obj.y  # hard constraint must always hold


def test_reservoir_is_memory_bounded():
    # 400x400 with x<y -> ~79,800 solutions. The materialising path builds a
    # list of that many dicts (twice, via the dsolutions copy) = tens of MB.
    # The reservoir path holds a single solution -> O(1).
    obj = _WideRelational(400)
    peak = _randomize_peak_bytes(obj)
    assert peak < 2_000_000, (
        f"randomize() peak {peak} bytes is not O(1)-bounded "
        f"(solution set was materialised)"
    )


def test_reservoir_covers_the_space():
    # Uniform sampling must reach many distinct solutions, not a fixed one.
    obj = _WideRelational(40)
    seen = set()
    for _ in range(300):
        obj.randomize()
        seen.add((obj.x, obj.y))
    assert len(seen) > 50
