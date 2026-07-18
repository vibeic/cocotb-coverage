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
Ignore bins and illegal bins unittest.
"""

from cocotb_coverage import coverage

import pytest


# ignored bins must be excluded from both the size and the coverage
def test_coverpoint_ignore_bins():
    print("Running test_coverpoint_ignore_bins")

    @coverage.CoverPoint("top.ign.c1", vname="i", bins=list(range(10)),
                         ign_bins=[3, 7])
    def sample(i):
        pass

    # 10 declared bins, 2 ignored -> size 8, not 10
    assert coverage.coverage_db["top.ign.c1"].size == 8
    assert len(coverage.coverage_db["top.ign.c1"].detailed_coverage) == 8
    assert 3 not in coverage.coverage_db["top.ign.c1"].detailed_coverage
    assert 7 not in coverage.coverage_db["top.ign.c1"].detailed_coverage

    # sampling an ignored value must not be recorded anywhere
    sample(3)
    assert coverage.coverage_db["top.ign.c1"].coverage == 0
    assert sum(coverage.coverage_db["top.ign.c1"].detailed_coverage.values()) == 0

    # never sampling the ignored values still reaches 100%
    for i in [0, 1, 2, 4, 5, 6, 8, 9]:
        sample(i)
    assert coverage.coverage_db["top.ign.c1"].coverage == 8
    assert coverage.coverage_db["top.ign.c1"].cover_percentage == 100


# ignored bins keep the bins_labels list consistent
def test_coverpoint_ignore_bins_labels():
    print("Running test_coverpoint_ignore_bins_labels")

    @coverage.CoverPoint("top.ign.c2", vname="i", bins=[0, 1, 2],
                         bins_labels=["zero", "one", "two"], ign_bins=[1])
    def sample(i):
        pass

    assert coverage.coverage_db["top.ign.c2"].size == 2
    sample(0)
    detailed = coverage.coverage_db["top.ign.c2"].detailed_coverage
    assert detailed == {"zero": 1, "two": 0}


# ignoring every bin is a modelling error
def test_coverpoint_all_bins_ignored():
    print("Running test_coverpoint_all_bins_ignored")

    with pytest.raises(Exception):
        coverage.CoverPoint("top.ign.c3", bins=[0, 1], ign_bins=[0, 1])


# an illegal bin hit is an error, not coverage
def test_coverpoint_illegal_bins_raise():
    print("Running test_coverpoint_illegal_bins_raise")

    @coverage.CoverPoint("top.il.c1", vname="i", bins=list(range(4)),
                         il_bins=[7, 8])
    def sample(i):
        pass

    # illegal bins do not contribute to the coverage model
    assert coverage.coverage_db["top.il.c1"].size == 4
    assert len(coverage.coverage_db["top.il.c1"].detailed_coverage) == 4
    assert coverage.coverage_db["top.il.c1"].illegal_hits == {7: 0, 8: 0}

    for i in range(4):
        sample(i)
    assert coverage.coverage_db["top.il.c1"].cover_percentage == 100
    assert coverage.coverage_db["top.il.c1"].illegal_hits == {7: 0, 8: 0}

    with pytest.raises(coverage.IllegalBinHitError) as excinfo:
        sample(7)
    assert excinfo.value.bin == 7
    assert excinfo.value.value == 7
    assert excinfo.value.item_name == "top.il.c1"
    assert coverage.coverage_db["top.il.c1"].illegal_hits == {7: 1, 8: 0}

    # the coverage level is untouched by the illegal hit
    assert coverage.coverage_db["top.il.c1"].coverage == 4


# the non-raising illegal bin policy only records the hits
def test_coverpoint_illegal_bins_record_only():
    print("Running test_coverpoint_illegal_bins_record_only")

    @coverage.CoverPoint("top.il.c2", vname="i", bins=[0, 1],
                         il_bins=[5], raise_on_illegal=False)
    def sample(i):
        pass

    for i in [0, 1, 5, 5, 5, 0]:
        sample(i)

    assert coverage.coverage_db["top.il.c2"].illegal_hits == {5: 3}
    assert coverage.coverage_db["top.il.c2"].size == 2
    assert coverage.coverage_db["top.il.c2"].coverage == 2
    # the cover group aggregates the illegal hits of its children
    assert coverage.coverage_db["top.il"].illegal_hits[5] == 3


# illegal bins honour the bins matching relation
def test_coverpoint_illegal_bins_relation():
    print("Running test_coverpoint_illegal_bins_relation")

    @coverage.CoverPoint("top.il.c3", vname="i", bins=[0, 1],
                         rel=lambda x, y: x > y, il_bins=[100],
                         raise_on_illegal=False)
    def sample(i):
        pass

    sample(101)  # 101 > 100 -> illegal
    sample(50)   # 50 > 100 is False -> legal
    assert coverage.coverage_db["top.il.c3"].illegal_hits == {100: 1}


# illegal cross-bins are removed from the model and flagged when hit
def test_covercross_illegal_bins():
    print("Running test_covercross_illegal_bins")

    @coverage.CoverPoint("top.ilx.c1", xf=lambda x, y: x, bins=[0, 1, 2])
    @coverage.CoverPoint("top.ilx.c2", xf=lambda x, y: y, bins=[0, 1, 2])
    @coverage.CoverCross("top.ilx.cross", items=["top.ilx.c1", "top.ilx.c2"],
                         il_bins=[(2, None)])
    def sample(x, y):
        pass

    # 3x3 cross-bins, the whole (2, *) row is illegal -> 6 legal cross-bins
    assert coverage.coverage_db["top.ilx.cross"].size == 6
    assert (2, 0) not in coverage.coverage_db["top.ilx.cross"].detailed_coverage

    for x in range(2):
        for y in range(3):
            sample(x, y)
    assert coverage.coverage_db["top.ilx.cross"].cover_percentage == 100

    with pytest.raises(coverage.IllegalBinHitError):
        sample(2, 1)
    assert coverage.coverage_db["top.ilx.cross"].illegal_hits[(2, None)] == 1
    assert coverage.coverage_db["top.ilx.cross"].coverage == 6
