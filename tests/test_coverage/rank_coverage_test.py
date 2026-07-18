# Test for coverage-DB test ranking / grading (rank_coverage).
#
# The expected ranking is hand-computed here, independently of the
# implementation, so the assertion is an unfakeable gate: the greedy
# marginal-contribution ordering is a deterministic function of the covered-bin
# sets, and the code must reproduce it exactly.

import os

import pytest

from cocotb_coverage import coverage


def _write_db(filename, covered):
    """Write a minimal XML coverage DB.

    ``covered`` maps bin name -> bool. A bin is *covered* iff its ``hits``
    reaches the coverpoint ``at_least`` (=1 here), so hits=1 => covered,
    hits=0 => not covered. Every DB carries the full bin universe so the
    ``abs_name``\\ s line up across files.
    """
    bins_xml = "".join(
        '<{b} abs_name="top.cg.cp.{b}" bin="{i}" hits="{h}" />'.format(
            b=b, i=i, h=(1 if covered[b] else 0)
        )
        for i, b in enumerate(sorted(covered))
    )
    xml = (
        '<top abs_name="top">'
        '<cg abs_name="top.cg">'
        '<cp abs_name="top.cg.cp" at_least="1" weight="1">'
        + bins_xml +
        '</cp></cg></top>'
    )
    with open(filename, "w") as fh:
        fh.write(xml)


ALL_BINS = ["b1", "b2", "b3", "b4", "b5", "b6"]


def _cov(present):
    return {b: (b in present) for b in ALL_BINS}


def test_rank_coverage_greedy_order_and_trend():
    print("Running test_rank_coverage_greedy_order_and_trend")
    # Covered-bin sets chosen so the greedy answer is non-trivial:
    #   rank_a: {b1,b2,b3}   rank_b: {b3,b4}
    #   rank_c: {b1,b2,b3}   rank_d: {b5,b6}
    # Universe = {b1..b6} (6 bins).
    _write_db("rank_a.xml", _cov({"b1", "b2", "b3"}))
    _write_db("rank_b.xml", _cov({"b3", "b4"}))
    _write_db("rank_c.xml", _cov({"b1", "b2", "b3"}))
    _write_db("rank_d.xml", _cov({"b5", "b6"}))

    ranking = coverage.rank_coverage(
        print, "rank_a.xml", "rank_b.xml", "rank_c.xml", "rank_d.xml"
    )

    # ---- Hand-computed greedy set-cover (tie-break on filename) ----
    # R1: marginals a=3 b=2 c=3 d=2 -> tie a,c -> pick a. acc={b1,b2,b3} (3, 50%)
    # R2: b=+{b4}=1 c=+0 d=+{b5,b6}=2 -> pick d. acc=5 (83.33%)
    # R3: b=+{b4}=1 c=+0 -> pick b. acc=6 (100%)
    # R4: c=+0 -> redundant. acc=6 (100%)
    expected = [
        # file,        marginal, cumulative, pct,    redundant
        ("rank_a.xml", 3, 3, 50.0, False),
        ("rank_d.xml", 2, 5, 83.33, False),
        ("rank_b.xml", 1, 6, 100.0, False),
        ("rank_c.xml", 0, 6, 100.0, True),
    ]

    got = [
        (r["file"], r["marginal_bins"], r["cumulative_bins"],
         r["coverage_pct"], r["redundant"])
        for r in ranking
    ]
    assert got == expected, f"ranking mismatch:\n got={got}\n exp={expected}"

    # ranks are 1..N in order
    assert [r["rank"] for r in ranking] == [1, 2, 3, 4]
    # total universe is reported consistently
    assert all(r["total_bins"] == 6 for r in ranking)
    # exactly one redundant run (rank_c duplicates rank_a's coverage)
    assert sum(r["redundant"] for r in ranking) == 1

    for f in ("rank_a.xml", "rank_b.xml", "rank_c.xml", "rank_d.xml"):
        os.remove(f)


def test_rank_coverage_single_run_is_full():
    print("Running test_rank_coverage_single_run_is_full")
    _write_db("rank_solo.xml", _cov({"b1", "b2"}))
    ranking = coverage.rank_coverage(print, "rank_solo.xml")
    assert len(ranking) == 1
    r = ranking[0]
    assert r["marginal_bins"] == 2
    assert r["cumulative_bins"] == 2
    assert r["total_bins"] == 2
    assert r["coverage_pct"] == 100.0
    assert r["redundant"] is False
    os.remove("rank_solo.xml")


def test_rank_coverage_no_files_raises():
    print("Running test_rank_coverage_no_files_raises")
    with pytest.raises(ValueError):
        coverage.rank_coverage(print)
