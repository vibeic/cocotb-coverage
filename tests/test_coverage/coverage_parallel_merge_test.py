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
Parallel (tree-reduce) coverage database merge unittest.
"""

from cocotb_coverage import coverage

import os
import subprocess
import sys

import pytest

# every per-seed database covers exactly one bin of an 8-bin cover point, so
# the merged result depends on every single input file - dropping any one of
# them changes the merged coverage
BINS = 8

_GENERATE = """
import sys
from cocotb_coverage import coverage

seed = int(sys.argv[1])
out = sys.argv[2]

@coverage.CoverPoint("top.par.cp1", vname="i", bins=list(range(%d)))
@coverage.CoverPoint("top.par.cp2", vname="i", rel=lambda x, y: (x %% 2) == y,
                     bins=[0, 1])
def sample(i):
    pass

sample(seed)

if out.endswith(".xml"):
    coverage.coverage_db.export_to_xml(out)
else:
    coverage.coverage_db.export_to_yaml(out)
""" % BINS


def _generate_dbs(tmp_path, suffix, count):
    """Generate one coverage database per seed, each in its own process."""
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(sys.path)
    files = []
    for seed in range(count):
        out = str(tmp_path / ("seed%d%s" % (seed, suffix)))
        subprocess.run([sys.executable, "-c", _GENERATE, str(seed), out],
                       env=env, check=True)
        files.append(out)
    return files


def _noop(*args):
    pass


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
@pytest.mark.parametrize("count", [7, 8])
def test_parallel_merge_identical_to_serial(tmp_path, suffix, count):
    print("Running test_parallel_merge_identical_to_serial %s %d" %
          (suffix, count))

    files = _generate_dbs(tmp_path, suffix, count)

    serial = str(tmp_path / ("serial" + suffix))
    parallel = str(tmp_path / ("parallel" + suffix))

    coverage.merge_coverage(_noop, serial, *files)
    coverage.merge_coverage_parallel(_noop, parallel, *files, processes=4,
                                     chunk_size=2)

    with open(serial, 'rb') as f:
        serial_data = f.read()
    with open(parallel, 'rb') as f:
        parallel_data = f.read()

    assert parallel_data == serial_data

    # the gate above is only meaningful if the merged result really depends on
    # every input - merging one file less must produce a different database
    partial = str(tmp_path / ("partial" + suffix))
    coverage.merge_coverage(_noop, partial, *files[:-1])
    with open(partial, 'rb') as f:
        assert f.read() != serial_data


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_parallel_merge_exact_coverage(tmp_path, suffix):
    print("Running test_parallel_merge_exact_coverage %s" % suffix)

    files = _generate_dbs(tmp_path, suffix, BINS)
    merged = str(tmp_path / ("merged" + suffix))
    coverage.merge_coverage_parallel(_noop, merged, *files, processes=4,
                                     chunk_size=2)

    # each seed covered exactly one of the BINS bins of cp1, so the union of
    # all of them is exactly BINS covered bins out of BINS
    if suffix == ".xml":
        from xml.etree import ElementTree as et
        elems = {el.attrib['abs_name']: el
                 for el in et.parse(merged).getroot().iter()
                 if 'abs_name' in el.attrib}
        cp1 = elems['top.par.cp1']
        assert int(cp1.attrib['size']) == BINS
        assert int(cp1.attrib['coverage']) == BINS
        assert float(cp1.attrib['cover_percentage']) == 100.0
        hits = [int(el.attrib['hits']) for el in cp1
                if 'hits' in el.attrib]
        assert sorted(hits) == [1] * BINS
    else:
        import yaml
        with open(merged) as f:
            db = yaml.safe_load(f)
        assert db['top.par.cp1']['size'] == BINS
        assert db['top.par.cp1']['coverage'] == BINS
        assert db['top.par.cp1']['cover_percentage'] == 100.0
        assert sorted(db['top.par.cp1']['bins:_hits'].values()) == [1] * BINS
        # cp2 has 2 bins hit BINS/2 times each by the parity relation
        assert sorted(db['top.par.cp2']['bins:_hits'].values()) == \
            [BINS // 2, BINS // 2]


def test_parallel_merge_default_chunk_size(tmp_path):
    print("Running test_parallel_merge_default_chunk_size")

    files = _generate_dbs(tmp_path, ".xml", 9)
    serial = str(tmp_path / "serial.xml")
    parallel = str(tmp_path / "parallel.xml")

    coverage.merge_coverage(_noop, serial, *files)
    # default chunk size: one chunk per worker (9 files / 4 workers -> 3),
    # which leaves an uneven last chunk to be carried
    coverage.merge_coverage_parallel(_noop, parallel, *files, processes=4)

    with open(serial, 'rb') as f:
        serial_data = f.read()
    with open(parallel, 'rb') as f:
        assert f.read() == serial_data


def test_parallel_merge_falls_back_to_serial(tmp_path):
    print("Running test_parallel_merge_falls_back_to_serial")

    files = _generate_dbs(tmp_path, ".xml", 2)
    serial = str(tmp_path / "serial.xml")
    fallback = str(tmp_path / "fallback.xml")

    coverage.merge_coverage(_noop, serial, *files)
    # fewer files than the chunk size - no pool is spawned, but the result must
    # still be the merged database
    coverage.merge_coverage_parallel(_noop, fallback, *files, processes=4,
                                     chunk_size=4)

    with open(serial, 'rb') as f:
        serial_data = f.read()
    with open(fallback, 'rb') as f:
        assert f.read() == serial_data


def test_parallel_merge_bad_args(tmp_path):
    print("Running test_parallel_merge_bad_args")

    with pytest.raises(ValueError):
        coverage.merge_coverage_parallel(_noop, str(tmp_path / "out.xml"))

    files = _generate_dbs(tmp_path, ".xml", 2)
    with pytest.raises(ValueError):
        coverage.merge_coverage_parallel(_noop, str(tmp_path / "out.xml"),
                                         *files, chunk_size=1)
