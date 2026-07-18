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
Transition (sequence) coverage unittest.
"""

from cocotb_coverage import coverage

import pytest


# transition coverage matches ordered sequences over successive samplings
def test_cover_transition_exact_counts():
    print("Running test_cover_transition_exact_counts")

    @coverage.CoverTransition(
        "top.tr.fsm", vname="state",
        bins=[("IDLE", "REQ", "ACK"), ("IDLE", "REQ", "IDLE")]
    )
    def sample(state):
        pass

    assert coverage.coverage_db["top.tr.fsm"].size == 2
    assert coverage.coverage_db["top.tr.fsm"].coverage == 0

    stimulus = ["IDLE", "REQ", "ACK", "IDLE", "REQ", "IDLE", "IDLE", "REQ",
                "ACK"]
    for state in stimulus:
        sample(state)

    # sliding windows of length 3 over the 9 samples:
    #  (IDLE,REQ,ACK)  <- hit
    #  (REQ,ACK,IDLE)
    #  (ACK,IDLE,REQ)
    #  (IDLE,REQ,IDLE) <- hit
    #  (REQ,IDLE,IDLE)
    #  (IDLE,IDLE,REQ)
    #  (IDLE,REQ,ACK)  <- hit
    detailed = coverage.coverage_db["top.tr.fsm"].detailed_coverage
    assert detailed[("IDLE", "REQ", "ACK")] == 2
    assert detailed[("IDLE", "REQ", "IDLE")] == 1
    assert coverage.coverage_db["top.tr.fsm"].coverage == 2
    assert coverage.coverage_db["top.tr.fsm"].cover_percentage == 100


# a transition is not matched across a history discontinuity
def test_cover_transition_reset_history():
    print("Running test_cover_transition_reset_history")

    @coverage.CoverTransition("top.tr.rst", vname="state",
                              bins=[(0, 1), (1, 0)])
    def sample(state):
        pass

    sample(0)
    coverage.coverage_db["top.tr.rst"].reset_history()
    sample(1)  # (0, 1) must NOT be matched - the history was dropped
    assert coverage.coverage_db["top.tr.rst"].coverage == 0
    assert coverage.coverage_db["top.tr.rst"].detailed_coverage[(0, 1)] == 0

    sample(0)  # (1, 0) is a valid consecutive pair
    assert coverage.coverage_db["top.tr.rst"].detailed_coverage[(1, 0)] == 1


# transition bins support labels, relations, at_least and new_hits
def test_cover_transition_labels_and_relation():
    print("Running test_cover_transition_labels_and_relation")

    @coverage.CoverTransition(
        "top.tr.lab", vname="v", bins=[(0, 10), (10, 0)],
        bins_labels=["rise", "fall"], rel=lambda x, y: abs(x - y) <= 1,
        at_least=2
    )
    def sample(v):
        pass

    for v in [0, 10, 0, 10, 0]:
        sample(v)

    # windows: (0,10) (10,0) (0,10) (10,0) -> 2 hits each, at_least=2 met
    assert coverage.coverage_db["top.tr.lab"].detailed_coverage == {
        "rise": 2, "fall": 2}
    assert coverage.coverage_db["top.tr.lab"].coverage == 2
    assert coverage.coverage_db["top.tr.lab"].new_hits == ["fall"]


# malformed transition bins are rejected
def test_cover_transition_bad_bins():
    print("Running test_cover_transition_bad_bins")

    with pytest.raises(Exception):
        coverage.CoverTransition("top.tr.bad1", bins=[])
    with pytest.raises(Exception):
        coverage.CoverTransition("top.tr.bad2", bins=[(1,)])
    with pytest.raises(Exception):
        coverage.CoverTransition("top.tr.bad3", bins=[(1, 2), (1, 2, 3)])
