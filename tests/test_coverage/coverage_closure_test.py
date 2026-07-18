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
Coverage closure over an exported / merged coverage database unittest.
"""

from cocotb_coverage import coverage

import os
import subprocess
import sys

import pytest

# cp1 has 8 bins but the seeds below only ever cover bins 0..5, so bins 6 and 7
# are known to stay open; cp3 needs 2 hits per bin but only ever gets 1
BINS = 8
COVERED_SEEDS = 6

_GENERATE = """
import sys
from cocotb_coverage import coverage

seed = int(sys.argv[1])
out = sys.argv[2]

@coverage.CoverPoint("top.clo.cp1", vname="i", bins=list(range(%d)))
@coverage.CoverPoint("top.clo.cp2", vname="i", rel=lambda x, y: (x %% 2) == y,
                     bins=[0, 1])
@coverage.CoverPoint("top.clo.cp3", vname="i", rel=lambda x, y: True,
                     bins=["only"], at_least=2)
def sample(i):
    pass

sample(seed)

if out.endswith(".xml"):
    coverage.coverage_db.export_to_xml(out)
else:
    coverage.coverage_db.export_to_yaml(out)
""" % BINS


def _merged_db(tmp_path, suffix):
    """Merge one database per seed, leaving a known set of bins uncovered."""
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(sys.path)
    files = []
    for seed in range(COVERED_SEEDS):
        out = str(tmp_path / ("seed%d%s" % (seed, suffix)))
        subprocess.run([sys.executable, "-c", _GENERATE, str(seed), out],
                       env=env, check=True)
        files.append(out)
    merged = str(tmp_path / ("merged" + suffix))
    coverage.merge_coverage(lambda *_: None, merged, *files)
    return merged


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_load_coverage_round_trip(tmp_path, suffix):
    print("Running test_load_coverage_round_trip %s" % suffix)

    merged = _merged_db(tmp_path, suffix)
    db = coverage.load_coverage(merged)

    # only the leaf items carrying bins are returned
    assert sorted(db) == ["top.clo.cp1", "top.clo.cp2", "top.clo.cp3"]
    assert len(db["top.clo.cp1"]["bins"]) == BINS
    assert db["top.clo.cp1"]["at_least"] == 1
    assert db["top.clo.cp3"]["at_least"] == 2
    # each of the 6 seeds hit exactly one distinct bin of cp1, and cp3 was
    # sampled once per seed
    assert sum(db["top.clo.cp1"]["bins"].values()) == COVERED_SEEDS
    assert sum(db["top.clo.cp3"]["bins"].values()) == COVERED_SEEDS


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_coverage_closure_exact(tmp_path, suffix):
    print("Running test_coverage_closure_exact %s" % suffix)

    merged = _merged_db(tmp_path, suffix)
    report = coverage.coverage_closure(merged)

    # cp1: 6 of 8 bins covered; cp2: both parity bins covered;
    # cp3: 1 bin, 6 hits >= at_least 2 -> covered
    # total size 8 + 2 + 1 = 11, covered 6 + 2 + 1 = 9
    assert report['size'] == 11
    assert report['coverage'] == 9
    assert round(report['cover_percentage'], 4) == round(900 / 11, 4)
    assert report['excluded'] == 0

    assert list(report['uncovered_bins']) == ["top.clo.cp1"]
    assert sorted(str(b) for b in report['uncovered_bins']["top.clo.cp1"]) == \
        ["6", "7"]

    assert report['items']["top.clo.cp1"]['size'] == 8
    assert report['items']["top.clo.cp1"]['coverage'] == 6
    assert report['items']["top.clo.cp1"]['cover_percentage'] == 75.0
    assert report['items']["top.clo.cp2"]['cover_percentage'] == 100.0


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_coverage_closure_exclusions(tmp_path, suffix):
    print("Running test_coverage_closure_exclusions %s" % suffix)

    merged = _merged_db(tmp_path, suffix)

    # excluding the two open bins (e.g. formally proven unreachable) closes the
    # database - the excluded bins leave BOTH the size and the coverage
    report = coverage.coverage_closure(merged,
                                       exclude={"top.clo.cp1": [6, 7]})
    assert report['size'] == 9
    assert report['coverage'] == 9
    assert report['cover_percentage'] == 100.0
    assert report['excluded'] == 2
    assert report['uncovered_bins'] == {}

    # excluding an already covered bin lowers the size but not the percentage
    report = coverage.coverage_closure(
        merged, exclude={"top.clo.cp1": [0, 6, 7]})
    assert report['size'] == 8
    assert report['coverage'] == 8
    assert report['cover_percentage'] == 100.0
    assert report['excluded'] == 3

    # an exclusion for an item that does not exist changes nothing
    report = coverage.coverage_closure(merged, exclude={"top.clo.nope": [0]})
    assert report['size'] == 11
    assert report['excluded'] == 0


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_coverage_closure_at_least_honoured(tmp_path, suffix):
    print("Running test_coverage_closure_at_least_honoured %s" % suffix)

    # a single run hits cp3 only once, which is below its at_least of 2
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(sys.path)
    single = str(tmp_path / ("single" + suffix))
    subprocess.run([sys.executable, "-c", _GENERATE, "0", single],
                   env=env, check=True)

    report = coverage.coverage_closure(single)
    assert report['items']["top.clo.cp3"]['coverage'] == 0
    assert [str(b) for b in report['uncovered_bins']["top.clo.cp3"]] == ["only"]
    # cp1: 1 of 8 bins, cp2: 1 of 2 bins, cp3: 0 of 1 -> 2 of 11
    assert report['coverage'] == 2
    assert report['size'] == 11


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_coverage_closure_node_filter(tmp_path, suffix):
    print("Running test_coverage_closure_node_filter %s" % suffix)

    merged = _merged_db(tmp_path, suffix)

    report = coverage.coverage_closure(merged, node="top.clo.cp2")
    assert list(report['items']) == ["top.clo.cp2"]
    assert report['size'] == 2
    assert report['coverage'] == 2
    assert report['cover_percentage'] == 100.0


def test_coverage_closure_bad_file(tmp_path):
    print("Running test_coverage_closure_bad_file")

    bad = tmp_path / "bad.txt"
    bad.write_text("this is neither xml nor a yaml mapping\n")
    with pytest.raises(ValueError):
        coverage.load_coverage(str(bad))
