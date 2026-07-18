'''Copyright (c) 2019-2023, MC ASIC Design Consulting
All rights reserved.

Author: Marek Cieplucha, https://github.com/mciepluc

Redistribution and use in source and binary forms, with or without modification,
are permitted provided that the following conditions are met (The BSD 2-Clause
License):

1. Redistributions of source code must retain the above copyright notice,
this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
this list of conditions and the following disclaimer in the documentation and/or
other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL POTENTIAL VENTURES LTD BE LIABLE FOR ANY
DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND
ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE. '''

"""
Cross-feature integration unittest.

These tests only make sense once the parallel merge (PLL1), the closure API
(V35) and the test ranking (V36) are present together, which is the case on
the integration branch alone. They pin the interactions that a clean but
unverified three-way merge would hide: two independently written definitions
of a *covered* bin agreeing with each other, and the ranking consuming a
database produced by the parallel merge.
"""

from cocotb_coverage import coverage

from xml.etree import ElementTree as et

import os
import subprocess
import sys

import pytest

# 6 runs, each covering exactly one bin of an 8-bin coverpoint, plus a
# coverpoint whose at_least of 2 is only reached after merging
RUNS = 6

_GENERATE = """
import sys
from cocotb_coverage import coverage

seed = int(sys.argv[1])
out = sys.argv[2]

@coverage.CoverPoint("top.itg.cp1", vname="i", bins=list(range(8)))
@coverage.CoverPoint("top.itg.cp2", vname="i", rel=lambda x, y: (x % 2) == y,
                     bins=[0, 1])
@coverage.CoverPoint("top.itg.cp3", vname="i", rel=lambda x, y: True,
                     bins=["only"], at_least=2)
def sample(i):
    pass

sample(seed)
coverage.coverage_db.export_to_xml(out)
"""


def _noop(*args):
    pass


@pytest.fixture
def runs(tmp_path):
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(sys.path)
    files = []
    for seed in range(RUNS):
        out = str(tmp_path / ("seed%d.xml" % seed))
        subprocess.run([sys.executable, "-c", _GENERATE, str(seed), out],
                       env=env, check=True)
        files.append(out)
    return files


def test_closure_and_ranker_agree_on_covered(tmp_path, runs):
    """V35 and V36 independently define a covered bin - they must agree."""
    print("Running test_closure_and_ranker_agree_on_covered")

    merged = str(tmp_path / "merged.xml")
    coverage.merge_coverage(_noop, merged, *runs)

    # coverage_closure sums weights over bins reaching at_least;
    # _covered_bins collects the abs_name of every bin reaching at_least.
    # With unit weights the two must produce the same number, on the same DB.
    report = coverage.coverage_closure(merged)
    covered = coverage._covered_bins(et.parse(merged).getroot())

    assert report['coverage'] == len(covered)
    assert report['coverage'] == 9   # 6 of cp1 + 2 of cp2 + cp3 (6 hits >= 2)
    assert report['size'] == 11


def test_ranking_is_per_run_closure_is_merged(tmp_path, runs):
    """Pin the deliberate difference between per-run and merged coverage."""
    print("Running test_ranking_is_per_run_closure_is_merged")

    merged = str(tmp_path / "merged.xml")
    coverage.merge_coverage(_noop, merged, *runs)

    ranking = coverage.rank_coverage(_noop, *runs)
    report = coverage.coverage_closure(merged)

    # rank_coverage's universe is the union of bins covered by a SINGLE run,
    # so cp3 - which needs 2 hits and gets only 1 per run - is not in it.
    # coverage_closure works on the merged totals, where cp3 IS covered.
    # The two numbers are therefore deliberately different and must not be
    # "fixed" to match: 8 achievable per-run bins vs 9 covered after merging.
    assert ranking[0]['total_bins'] == 8
    assert ranking[-1]['cumulative_bins'] == 8
    assert report['coverage'] == 9

    # every run contributes something, so none is redundant
    assert [r['redundant'] for r in ranking] == [False] * RUNS


def test_ranker_consumes_parallel_merged_db(tmp_path, runs):
    """PLL1 output must be interchangeable with the serial merge downstream."""
    print("Running test_ranker_consumes_parallel_merged_db")

    serial = str(tmp_path / "serial.xml")
    parallel = str(tmp_path / "parallel.xml")
    coverage.merge_coverage(_noop, serial, *runs)
    coverage.merge_coverage_parallel(_noop, parallel, *runs, processes=4,
                                     chunk_size=2)

    with open(serial, 'rb') as f:
        serial_data = f.read()
    with open(parallel, 'rb') as f:
        assert f.read() == serial_data

    # and every downstream consumer agrees on both
    assert coverage.coverage_closure(serial) == \
        coverage.coverage_closure(parallel)
    assert coverage._covered_bins(et.parse(serial).getroot()) == \
        coverage._covered_bins(et.parse(parallel).getroot())


def test_closure_honours_exclusions_the_ranker_cannot(tmp_path, runs):
    """Exclusions are a closure-level concept and must not disturb ranking."""
    print("Running test_closure_honours_exclusions_the_ranker_cannot")

    merged = str(tmp_path / "merged.xml")
    coverage.merge_coverage(_noop, merged, *runs)

    excluded = coverage.coverage_closure(
        merged, exclude={"top.itg.cp1": [6, 7]})
    assert excluded['cover_percentage'] == 100.0
    assert excluded['size'] == 9
    assert excluded['excluded'] == 2

    # ranking is computed from the per-run databases and is unaffected
    ranking = coverage.rank_coverage(_noop, *runs)
    assert ranking[-1]['cumulative_bins'] == 8
