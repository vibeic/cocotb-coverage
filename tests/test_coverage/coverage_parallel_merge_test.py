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


# a run whose cover point declares a different set of bins - a shorter or
# differently parameterized test in the same regression - produces a database
# with a different bin key set
_GENERATE_BINS = """
import sys
from cocotb_coverage import coverage

seed = int(sys.argv[1])
out = sys.argv[2]
bins = eval(sys.argv[3])

@coverage.CoverPoint("top.par.cp1", vname="i", bins=bins)
def sample(i):
    pass

sample(bins[seed % len(bins)])

if out.endswith(".xml"):
    coverage.coverage_db.export_to_xml(out)
else:
    coverage.coverage_db.export_to_yaml(out)
"""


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


def _generate_dbs_binspecs(tmp_path, suffix, bin_specs):
    """Generate one database per seed, seed N declaring bins eval(specs[N])."""
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(sys.path)
    files = []
    for seed, spec in enumerate(bin_specs):
        out = str(tmp_path / ("seed%d%s" % (seed, suffix)))
        subprocess.run([sys.executable, "-c", _GENERATE_BINS, str(seed), out,
                        spec], env=env, check=True)
        files.append(out)
    return files


def _generate_dbs_bins(tmp_path, suffix, bins_per_seed):
    """Generate one database per seed, seed N declaring bins_per_seed[N] bins."""
    return _generate_dbs_binspecs(
        tmp_path, suffix, ['list(range(%d))' % n for n in bins_per_seed])


def _bins_as_merged(filename, suffix, item='top.par.cp1'):
    """The bin keys of one cover item AS THE MERGE SEES THEM.

    Not as :func:`load_coverage` reports them: an XML bin is grafted (or not)
    by its ``abs_name``, which is the positional ``<binN>``, while the ``bin``
    attribute load_coverage keys on is only a label and can repeat.
    """
    if suffix == ".xml":
        from xml.etree import ElementTree as et
        return [elem.attrib['abs_name']
                for elem in et.parse(filename).getroot().iter()
                if elem.attrib['abs_name'].startswith(item + '.bin')]
    import yaml
    with open(filename, 'r') as stream:
        return list(yaml.safe_load(stream)[item]['bins:_hits'])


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


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_parallel_merge_heterogeneous_bins(tmp_path, suffix):
    """A drop-in replacement must handle every input the serial merge does.

    merge_coverage folds every database into the FIRST one, so a run which
    declared fewer bins is simply absorbed. The tree-reduce re-bases each chunk
    on the chunk's own first file, so here the chunk (seed2, seed3) would fold
    an 8-bin database into a 2-bin base - which merge_coverage cannot do.
    """
    print("Running test_parallel_merge_heterogeneous_bins %s" % suffix)

    # seed2 exercised only 2 of the 8 bins the other runs declare
    files = _generate_dbs_bins(tmp_path, suffix, [8, 8, 2, 8, 8, 8])

    # the inputs really do disagree - otherwise this test proves nothing
    assert {len(_bins_as_merged(f, suffix)) for f in files} == {2, 8}

    serial = str(tmp_path / ("serial" + suffix))
    parallel = str(tmp_path / ("parallel" + suffix))

    # the serial merge handles these files ...
    coverage.merge_coverage(_noop, serial, *files)
    # ... so the parallel one must too, with the very same result
    coverage.merge_coverage_parallel(_noop, parallel, *files, processes=4,
                                     chunk_size=2)

    with open(serial, 'rb') as f:
        serial_data = f.read()
    with open(parallel, 'rb') as f:
        assert f.read() == serial_data

    # and the merged database really is the union of the runs - every hit of
    # every input, including the ones from the odd-sized database
    expected = {}
    for f in files:
        for _bin, hits in \
                coverage.load_coverage(f)['top.par.cp1']['bins'].items():
            expected[str(_bin)] = expected.get(str(_bin), 0) + hits
    merged = coverage.load_coverage(parallel)['top.par.cp1']['bins']
    assert {str(k): v for k, v in merged.items()} == expected
    assert sum(expected.values()) == len(files)


@pytest.mark.parametrize("suffix", [".xml", ".yml"])
def test_parallel_merge_colliding_bin_labels(tmp_path, suffix):
    """Bins are grafted by position, not by the label the exporter writes.

    export_to_xml names a bin element <item>.bin<N> with N a positional
    counter, and writes the bin itself into a separate 'bin' attribute as
    str(key) - so two distinct bins of one cover point can carry the very same
    label. 0 and '0' below do. A precondition check built on those labels -
    which is what load_coverage returns - cannot tell a five-bin database from
    a four-bin one here, and would let the tree-reduce graft a fifth <binN>
    onto a four-bin chunk base. That graft is the KeyError this whole check
    exists to avoid, so the check has to be about the positions.
    """
    print("Running test_parallel_merge_colliding_bin_labels %s" % suffix)

    files = _generate_dbs_binspecs(
        tmp_path, suffix,
        ["[0,1,2,3]" if seed == 2 else "[0,1,2,3,'0']" for seed in range(6)])

    # the databases really do carry a different number of bins ...
    assert {len(_bins_as_merged(f, suffix)) for f in files} == {4, 5}
    # ... and on XML the labels do NOT show it, which is the trap
    if suffix == ".xml":
        assert len({tuple(sorted(coverage.load_coverage(f)['top.par.cp1']
                                 ['bins'])) for f in files}) == 1

    serial = str(tmp_path / ("serial" + suffix))
    parallel = str(tmp_path / ("parallel" + suffix))

    # the serial merge handles these files ...
    coverage.merge_coverage(_noop, serial, *files)
    # ... so the parallel one must too, with the very same result
    coverage.merge_coverage_parallel(_noop, parallel, *files, processes=4,
                                     chunk_size=2)

    with open(serial, 'rb') as f:
        serial_data = f.read()
    with open(parallel, 'rb') as f:
        assert f.read() == serial_data


def test_parallel_merge_same_shape_different_labels(tmp_path):
    """The check must not give up the reduce for inputs the merge accepts.

    merge_coverage matches XML bins positionally, so runs declaring the same
    number of bins under different labels are merged bin0-to-bin0 and the
    labels are simply carried over from the first file. Nothing is grafted, so
    the tree-reduce is still equivalent and must still be taken - a check which
    compared the labels would serialize this needlessly.
    """
    print("Running test_parallel_merge_same_shape_different_labels")

    files = _generate_dbs_binspecs(
        tmp_path, ".xml",
        ["[0,1,2,3]" if seed % 2 == 0 else "['a','b','c','d']"
         for seed in range(6)])

    # same number of bins, two different sets of labels
    assert {len(_bins_as_merged(f, ".xml")) for f in files} == {4}
    assert len({tuple(sorted(coverage.load_coverage(f)['top.par.cp1']['bins']))
                for f in files}) == 2

    messages = []
    serial = str(tmp_path / "serial.xml")
    parallel = str(tmp_path / "parallel.xml")

    coverage.merge_coverage(_noop, serial, *files)
    coverage.merge_coverage_parallel(messages.append, parallel, *files,
                                     processes=4, chunk_size=2)

    assert any(m.startswith("Merge round") for m in messages), messages
    with open(serial, 'rb') as f:
        serial_data = f.read()
    with open(parallel, 'rb') as f:
        assert f.read() == serial_data


def test_parallel_merge_still_reduces_in_parallel(tmp_path):
    """The fallback must not swallow the case the tree-reduce exists for.

    Guards the fix for the tests above from being 'always merge serially'. Only
    the homogeneous rollup is pinned here: the fallback is how the heterogeneous
    inputs are handled TODAY, not a requirement on them - what is required of
    those is the result, which the tests above assert directly.
    """
    print("Running test_parallel_merge_still_reduces_in_parallel")

    messages = []
    files = _generate_dbs(tmp_path, ".xml", 6)
    coverage.merge_coverage_parallel(messages.append,
                                     str(tmp_path / "parallel.xml"), *files,
                                     processes=4, chunk_size=2)
    assert any(m.startswith("Merge round") for m in messages), messages


def test_parallel_merge_bad_args(tmp_path):
    print("Running test_parallel_merge_bad_args")

    with pytest.raises(ValueError):
        coverage.merge_coverage_parallel(_noop, str(tmp_path / "out.xml"))

    files = _generate_dbs(tmp_path, ".xml", 2)
    with pytest.raises(ValueError):
        coverage.merge_coverage_parallel(_noop, str(tmp_path / "out.xml"),
                                         *files, chunk_size=1)
