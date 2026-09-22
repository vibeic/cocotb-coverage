# Copyright (c) 2016-2023, MC ASIC Design Consulting
# All rights reserved.
#
# Author: Marek Cieplucha, https://github.com/mciepluc
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met
# (The BSD 2-Clause License):
#
# 1. Redistributions of source code must retain the above copyright notice,
# this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
# this list of conditions and the following disclaimer in the documentation
# and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL POTENTIAL VENTURES LTD BE LIABLE FOR ANY
# DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
# (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
# LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND
# ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
# (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
# SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

"""
Functional Coverage features.

Classes:

* :class:`CoverageDB` - singleton containing coverage database.
* :class:`CoverItem` - base class for coverage, corresponds to a covergroup,
  created automatically.
* :class:`CoverPoint` - a cover point with bins.
* :class:`CoverCross` - a cover cross of cover points.
* :class:`CoverTransition` - a cover point matching ordered value sequences.
* :class:`CoverCheck` - a cover point which checks only a pass/fail condition.

Exceptions:

* :class:`IllegalBinHitError` - raised when an illegal bin has been sampled.

Functions:

* :func:`~.coverage_section` - allows for convenient definition of multiple
  coverage items and combines them into a single decorator.
* :func:`~.merge_coverage` - merges coverage files in XML or YAML format.
* :func:`~.merge_coverage_parallel` - merges coverage files using a
  multiprocessing tree-reduce.
* :func:`~.load_coverage` - reads an exported coverage database back.
* :func:`~.coverage_closure` - measures the closure of an exported or merged
  coverage database and lists the bins which are still uncovered.
* :func:`~.rank_coverage` - ranks coverage runs by their unique contribution.
"""

from functools import wraps
from collections import OrderedDict, deque
import inspect
import operator
import itertools
import warnings
import copy
import threading


class IllegalBinHitError(Exception):
    """Raised when a value matching an illegal bin has been sampled.

    Illegal bins are declared with the ``il_bins`` argument of
    :class:`CoverPoint` or :class:`CoverCross`. They never contribute to the
    coverage size - hitting one is a verification error, not coverage.

    Attributes:
        item_name (str): name of the coverage primitive which was sampled.
        bin: the illegal bin which has been matched.
        value: the sampled value which matched the illegal bin.
    """

    def __init__(self, item_name, bin, value):
        self.item_name = item_name
        self.bin = bin
        self.value = value
        super(IllegalBinHitError, self).__init__(
            "Illegal bin %s of '%s' hit by the sampled value %s" %
            (str(bin), item_name, str(value))
        )

class CoverageDB(dict):
    """ Class (singleton) containing coverage database.

    This is the coverage prefix tree (trie) containing all coverage objects
    with name string as a key (using dot as a stage separator). Coverage
    primitives may be accessed by string identificator. Example coverage trie
    is shown below:

    .. image:: coverstruct.png
        :scale: 60 %
        :align: center

    Examples:

    >>> CoverageDB()["top"] #access whole coverage under ``top``
    >>> CoverageDB()["top.b"] #access whole covergroup
    >>> CoverageDB()["top.b.cp1"] #access specific coverpoint
    """
    _instance = None
    _lock = threading.Lock()

    def __new__(class_, *args, **kwargs):
        if not isinstance(class_._instance, class_):
            with class_._lock:
                if not isinstance(class_._instance, class_):
                    class_._instance = dict.__new__(class_, *args, **kwargs)
        return class_._instance

    def report_coverage(self, logger, bins=False, node=""):
        """Print sorted coverage with optional bins details.

        Args:
            logger (func): a logging function (e.g. logger.info or print).
            bins (bool, optional): print bins details.
            node (str, optional): starting node of the coverage trie.
        """
        sorted_cov = sorted(self, key=str.lower)
        for ii in filter(lambda _ : _.startswith(node), sorted_cov):
            logger("   " * ii.count('.') + "%s : %s, coverage=%d, size=%d " %
                   (ii, self[ii], self[ii].coverage, self[ii].size)
                   )
            if (type(self[ii]) is not CoverItem) & (bins):
                for jj in self[ii].detailed_coverage:
                    logger("   " * ii.count('.') + "   BIN %s : %s" %
                           (jj, self[ii].detailed_coverage[jj])
                           )

    def export_to_yaml(self, filename='coverage.yml'):
        """Export coverage_db to YAML document.

        Args:
            filename (str): output document name with .yml suffix
        """
        import yaml

        export_data = {}
        for name_elem_full in sorted(self, key=str.lower):

            attrib_dict = {}
            attrib_dict['type'] = str(type(self[name_elem_full]))
            attrib_dict['size'] = self[name_elem_full].size
            attrib_dict['coverage'] = self[name_elem_full].coverage
            attrib_dict['cover_percentage'] = round(self[name_elem_full].cover_percentage, 2)

            if (type(self[name_elem_full]) is not CoverItem):
                attrib_dict['weight'] = self[name_elem_full].weight
                attrib_dict['at_least'] = self[name_elem_full].at_least

                bins = []
                hits = []

                for key, value in self[name_elem_full].detailed_coverage.items():
                    if hasattr(key, '__iter__'): #convert iterables to string
                        key = str(key)
                    bins.append(key)
                    hits.append(value)

                attrib_dict['bins:_hits'] = dict(zip(bins, hits))

            export_data[name_elem_full] = attrib_dict

        with open(filename, 'w') as outfile:
            yaml.dump(export_data, outfile, default_flow_style=False)

    def export_to_xml(self, filename='coverage.xml'):
        """Export coverage_db to xml document.

        Args:
            filename (str): output document name with .xml suffix
        """
        from xml.etree import ElementTree as et
        xml_db_dict = {}

        def create_top():
            attrib_dict = {'abs_name': 'top'}
            if 'top' in self:
                attrib_dict['size'] = str(self['top'].size)
                attrib_dict['coverage'] = str(self['top'].coverage)
                attrib_dict['cover_percentage'] = str(round(
                    self['top'].cover_percentage, 2))
            xml_db_dict['top'] = et.Element('top', attrib=attrib_dict)

        def create_element(name_elem, parent, name_elem_full):
            attrib_dict = {}
            prefix = '' if 'top' in self else 'top.'

            # Common attributes
            attrib_dict['size'] = str(self[name_elem_full].size)
            attrib_dict['coverage'] = str(self[name_elem_full].coverage)
            attrib_dict['cover_percentage'] = str(round(
                self[name_elem_full].cover_percentage, 2))
            attrib_dict['abs_name'] = prefix+name_elem_full
            if (type(self[name_elem_full]) is not CoverItem):
                attrib_dict['type'] = str(type(self[name_elem_full]))
                attrib_dict['weight'] = str(self[name_elem_full].weight)
                attrib_dict['at_least'] = str(
                    self[name_elem_full].at_least)

            # Create element: xml_db_dict[a.b.c] = et(a.b (parent), c(element))
            xml_db_dict[name_elem_full] = et.SubElement(xml_db_dict[parent],
                                                        name_elem,
                                                        attrib=attrib_dict)

            # Create bins for CoverCross and CoverPoint
            if type(self[name_elem_full]) is not CoverItem:
                bin_count = 0
                # Database in format: key == bin, value == no_of_hits
                for key, value in self[name_elem_full].detailed_coverage.items():
                    attrib_dict.clear()
                    attrib_dict['bin'] = str(key)
                    attrib_dict['hits'] = str(value)
                    attrib_dict['abs_name'] = (prefix+name_elem_full
                                               +'.bin'+str(bin_count))
                    xml_db_dict[name_elem_full+'.bin'+str(bin_count)] = (
                        et.SubElement(xml_db_dict[name_elem_full],
                                      'bin'+str(bin_count),
                                      attrib=attrib_dict))
                    bin_count += 1

        # ======================== Function body ==============================
        create_top()
        for name_elem_full in self:
            if name_elem_full == 'top':
                pass
            else:
                name_list = name_elem_full.split('.')
                name_elem = name_list[-1]
                name_parent = '.'.join(name_list[:-1])
                if name_parent == '':
                    name_parent = 'top'
                create_element(name_elem, name_parent, name_elem_full)

        # update total coverage if there was no 'top' in coverage_db
        if xml_db_dict['top'].attrib == {'abs_name': 'top'}:
            top_size = 0
            top_coverage = 0
            for child in xml_db_dict['top']:
                top_size += int(child.attrib['size'])
                top_coverage += int(child.attrib['coverage'])
                top_cover_percentage = round(top_coverage*100/top_size, 2)
            xml_db_dict['top'].set('size', str(top_size))
            xml_db_dict['top'].set('coverage', str(top_coverage))
            xml_db_dict['top'].set(
                'cover_percentage', str(top_cover_percentage))

        root = et.ElementTree(xml_db_dict['top']).getroot()
        _indent(root)
        et.ElementTree(xml_db_dict['top']).write(filename)

# global variable collecting coverage in a prefix tree (trie)
coverage_db = CoverageDB()
""" Instance of the :class:`CoverageDB`."""

class CoverItem(object):
    """Class used to describe coverage groups.

    ``CoverItem`` objects are created automatically. This is a base class for
    all coverage primitives (:class:`CoverPoint`, :class:`CoverCross` or
    :class:`CoverCheck`). It may be used as a base class for other,
    user-defined coverage types.
    """

    def __init__(self, name):
        self._name = name
        self._size = 0
        self._coverage = 0
        self._parent = None
        self._children = []
        self._new_hits = []
        self._weight = 0
        self._at_least = 0

        self._threshold_callbacks = {}
        self._bins_callbacks = {}

        # check if parent exists
        if "." in name:
            parent_name = ".".join(name.split(".")[:-1])
            if not parent_name in coverage_db:
                CoverItem(name=parent_name)

            self._parent = coverage_db[parent_name]
            self._parent._children.append(self)

        coverage_db[name] = self

    def _update_coverage(self, coverage):
        """Update the parent coverage level as requested by derived classes.
        """
        current_coverage = self._coverage
        self._coverage += coverage
        if self._parent is not None:
            self._parent._update_coverage(coverage)

        # notify callbacks
        for ii in self._threshold_callbacks:
            if (ii > 100 * current_coverage / self.size
                    and ii <= self.cover_percentage):
                self._threshold_callbacks[ii]()

    def _update_size(self, size):
        """Update the parent size as requested by derived classes.
        """
        self._size += size
        if self._parent is not None:
            self._parent._update_size(size)

    def add_threshold_callback(self, callback, threshold):
        """Add a threshold callback to the :class:`CoverItem` or any its
        derived class.

        A callback is called (once) when the threshold is crossed, so that
        coverage level of this particular cover group (or other object) exceeds
        defined % value.

        Args:
            callback (func): a callback function.
            threshold (int): a callback call threshold (% coverage).

        Examples:

        >>> def notify_threshold():
        >>>     print("reached 50% coverage!")
        >>>
        >>> # add callback to the cover group
        >>> coverage_db["top.covergroup1"].add_threshold_callback(
        >>>   notify_threshold, 50
        >>> )
        >>> # add callback to the cover point
        >>> coverage_db["top.covergroup1.coverpoint4"].add_threshold_callback(
        >>>   notify_threshold, 50
        >>> )
        """
        self._threshold_callbacks[threshold] = callback

    def add_bins_callback(self, callback, bins):
        """Add a bins callback to the derived class of the :class:`CoverItem`.

        A callback is called (once) when a specific bin is covered.

        Args:
            callback (func): a callback function.
            bins: a particular bin (type depends on bins type).

        Examples:

        >>> def notify_bins():
        >>>     print("covered bin 'special case'")
        >>>
        >>> coverage_db["top.covergroup1.coverpoint5"].add_bins_callback(
        >>>   notify_bins, 'special case'
        >>> )
        """
        self._bins_callbacks[bins] = callback

    @property
    def size(self):
        """Return size of the coverage primitive.

        Size of the cover group (or other coverage primitive) is returned. This
        is a total number of bins associated with assigned weights.

        Returns:
            int: size of the coverage primitive.
        """
        return self._size

    @property
    def coverage(self):
        """Return size of the covered bins in the coverage primitive.

        Number of the covered bins in cover group (or other coverage primitive)
        is returned. This is a number of covered bins associated with assigned
        weights.

        Returns:
            int: size of the covered bins.
        """
        return self._coverage

    @property
    def cover_percentage(self):
        """Return coverage level of the coverage primitive.

        Percent of the covered bins in cover group (or other coverage
        primitive) is returned. This is basically a :meth:`coverage()` divided
        by :meth:`size()` in %.

        Returns:
            float: percent of the coverage.
        """
        return 100 * self.coverage / self.size

    @property
    def detailed_coverage(self):
        """Return detailed coverage - full list of bins associated with number
        of hits. If labels are assigned to bins, labels are returned instead
        of bins values.

        A dictionary (bins) -> (number of hits) is returned.

        Returns:
            dict: dictionary associating number of hits with a particular bins.
        """
        coverage = {}
        for child in self._children:
            coverage[child._name] = child.detailed_coverage
        return coverage

    @property
    def new_hits(self):
        """Return bins hit at last sampling event. Works only for objects
        deriving from :class:`CoverItem`.

        Returns:
            list: list of the new bins (which have not been already covered)
            sampled at last sampling event.
        """
        return self._new_hits

    @property
    def weight(self):
        """Return weight of the coverage primitive. Works only for objects
        deriving from :class:`CoverItem`.

        Returns:
            int: weight of the coverage primitive.
        """
        return self._weight

    @property
    def at_least(self):
        """Return ``at_least`` attribute of the coverage primitive. Works only
        for objects deriving from :class:`CoverItem`.

        Returns:
            int: ``at_least`` attribute of the coverage primitive.
        """
        return self._at_least

    @property
    def illegal_hits(self):
        """Return illegal bins associated with the number of times they have
        been hit.

        For a :class:`CoverItem` (cover group) the illegal hits of all children
        are aggregated. An empty dictionary means no illegal bin has ever been
        sampled, which is the only acceptable result of a passing test.

        Returns:
            dict: dictionary associating number of hits with a particular
            illegal bins.
        """
        hits = {}
        for child in self._children:
            for bin, cnt in child.illegal_hits.items():
                hits[bin] = hits.get(bin, 0) + cnt
        return hits


def _hashable(bin):
    """Return a dictionary-key usable representation of a bin.

    Bins may be arbitrary objects, including unhashable ones (e.g. lists). Such
    bins are represented by their string form when used as a key.

    Args:
        bin: a bin object.

    Returns:
        the bin itself if it is hashable, its ``str()`` otherwise.
    """
    try:
        hash(bin)
    except TypeError:
        return str(bin)
    return bin


def _x_bin_matches(pattern, x_bin):
    """Check whether a cross-bin matches a cross-bin pattern.

    A ``None`` element of the pattern is a wildcard matching any value at that
    position.

    Args:
        pattern: a cross-bin pattern (tuple), possibly containing ``None``.
        x_bin: a cross-bin (tuple) to be matched.

    Returns:
        bool: ``True`` if the cross-bin matches the pattern.
    """
    for ii in range(0, len(x_bin)):
        if pattern[ii] is not None:
            if pattern[ii] != x_bin[ii]:
                return False
    return True


class CoverPoint(CoverItem):
    """Class used to create coverage points as decorators.

    This decorator samples members of the decorated function (its signature).
    Sampling matches predefined bins according to the rule:
    ``rel(xf(args), bin) == True``

    Args:
        name (str): a ``CoverPoint`` path and name, defining its position in a
            coverage trie.
        vname (str, optional): a name of the variable to be covered (use this
            only when covering a *single* variable in the decorated function
            signature).
        xf (func, optional): a transformation function which transforms
            arguments of the decorated function. If ``vname`` and ``xf`` are
            not defined, matched is a single input argument (if only one
            exists) or a tuple (if multiple exist). Note that the ``self``
            argument is *always* removed from the argument list.
        bins (list): a list of bins objects to be matched. Note that for
            non-trivial types, a ``rel`` must always be defined (or the
            equality operator must be overloaded).
        bins_labels (list, optional): a list of labels (str) associated with
            defined bins. Both lists lengths must match.
        rel (func, optional): a relation function which defines the bins
            matching relation (by default, the equality operator ``==``).
        weight (int, optional): a ``CoverPoint`` weight (by default ``1``).
        at_least (int, optional): the number of hits per bins to be considered
            as covered (by default ``1``).
        inj (bool, optional): "injection" feature, defines that only one
            bin can be matched at single sampling (default ``True``).
        ign_bins (list, optional): a list of bins to be ignored. Ignored bins
            are removed from the ``bins`` list, so they are counted neither in
            the ``CoverPoint`` size nor in its coverage, and they are never
            sampled. Bins are matched by equality (not by ``rel``).
        il_bins (list, optional): a list of illegal bins. An illegal bin is
            *not* a part of the coverage model (it does not contribute to the
            size), it is an error condition: whenever a sampled value matches
            an illegal bin (using ``rel``), the hit is recorded in
            :meth:`illegal_hits` and, unless ``raise_on_illegal`` is disabled,
            an :class:`IllegalBinHitError` is raised.
        raise_on_illegal (bool, optional): defines the illegal bin policy - if
            ``True`` (default), an :class:`IllegalBinHitError` is raised as
            soon as an illegal bin is hit; if ``False``, the hit is only
            recorded in :meth:`illegal_hits` so that the test may fail later.

    Example:

    >>> @coverage.CoverPoint( # cover (arg/2) < 1 ... 4 (4 bins)
    ...     name = "top.parent.coverpoint1",
    ...     xf = lambda x : x/2,
    ...     rel = lambda x, y : x < y,
    ...     bins = list(range(5))
    ... )
    >>> @coverage.CoverPoint( # cover (arg) == 1 ... 4 (4 bins)
    ...     name = "top.parent.coverpoint2",
    ...     vname = "arg",
    ...     bins = list(range(5))
    ... )
    >>> def decorated_func1(self, arg):
    ...     ...

    >>> @coverage.CoverPoint( # cover (arg1, arg2) == (1, 1) or (0, 0) (2 bins)
    ...     name = "top.parent.coverpoint3",
    ...     bins = [(1, 1), (0, 0)]
    ... )
    >>> def decorated_func1(self, arg1, arg2):
    ...     ...

    >>> @coverage.CoverPoint( # cover (arg) == 0, 1, 3 (3 bins, 2 is ignored)
    ...     name = "top.parent.coverpoint4",
    ...     bins = list(range(4)),
    ...     ign_bins = [2],
    ...     il_bins = [7] # sampling 7 raises an IllegalBinHitError
    ... )
    >>> def decorated_func2(self, arg):
    ...     ...
    """

    # conditional Object creation, only if name not already registered
    def __new__(cls, name, vname=None, xf=None, rel=None, bins=[],
                bins_labels=None, weight=1, at_least=1, inj=False,
                ign_bins=[], il_bins=[], raise_on_illegal=True):
        if name in coverage_db:
            return coverage_db[name]
        else:
            return super(CoverPoint, cls).__new__(cls)

    def __init__(self, name, vname=None, xf=None, rel=None, bins=[],
                 bins_labels=None, weight=1, at_least=1, inj=True,
                 ign_bins=[], il_bins=[], raise_on_illegal=True):
        if not name in coverage_db:
            # drop the ignored bins - they must contribute neither to the size
            # nor to the coverage; keep the labels list consistent with them.
            # Done before the object is registered in the coverage_db, so that
            # a rejected definition does not pollute the trie.
            if len(ign_bins) != 0:
                if (bins_labels is not None) and (len(bins_labels) != len(bins)):
                    raise Exception("Length of bins and bins_labels must be \
                                     equal")
                kept = [ii for ii in range(len(bins))
                        if not any(bins[ii] == ign for ign in ign_bins)]
                if len(kept) == 0:
                    raise Exception("All CoverPoint bins have been ignored \
                                     (ign_bins)")
                if bins_labels is not None:
                    bins_labels = [bins_labels[ii] for ii in kept]
                bins = [bins[ii] for ii in kept]

            CoverItem.__init__(self, name)
            if self._parent is None:
                raise Exception("CoverPoint must have a parent \
                                 (parent.CoverPoint)")

            if (bins_labels is not None) and (len(bins_labels) != len(bins)):
                raise Exception("Length of bins and bins_labels must be \
                                 equal")

            self._bins_labels = bins_labels
            self._ign_bins = list(ign_bins)
            self._il_bins = list(il_bins)
            self._raise_on_illegal = raise_on_illegal
            self._illegal_hits = OrderedDict.fromkeys(
                [_hashable(ii) for ii in il_bins], 0)

            self._transformation = xf
            self._vname = vname

            # equality operator is the default bins matching relation
            self._relation = rel if rel is not None else operator.eq
            self._weight = weight
            self._at_least = at_least
            self._injection = inj

            if (len(bins) != 0):
                self._size = self._weight * len(bins)
                self._hits = OrderedDict.fromkeys(bins, 0)
            else:  # if no bins specified, add one bin equal True
                self._size = self._weight
                self._hits = OrderedDict.fromkeys([True], 0)

            #make a map assigning label to the bin
            if self._bins_labels is not None:
                self._labels_bins = dict(zip(bins, bins_labels))

            # determines whether decorated a bound method
            self._decorates_method = None
            # determines whether transformation function is a bound method
            self._trans_is_method = None
            self._parent._update_size(self._size)

            self._new_hits = []  # list of bins hit per single function call

    def __call__(self, f):
        @wraps(f)
        def _wrapped_function(*cb_args, **cb_kwargs):

            if len(cb_kwargs) > 0:
                raise Exception("Use of keyword args in sampling function call is not supported.")

            # if transformation function not defined, simply return arguments
            if self._transformation is None:
                if self._vname is None:
                    def dummy_f(*cb_args):  # return a tuple or single object
                        if len(cb_args) > 1:
                            return cb_args
                        else:
                            return cb_args[0]
                # if vname defined, match it to the decroated function args
                else:
                    arg_names = list(inspect.signature(f).parameters)
                    idx = arg_names.index(self._vname)

                    def dummy_f(*cb_args):
                        return cb_args[idx]

                self._transformation = dummy_f

            # for the first time only check if decorates method in the class
            if self._decorates_method is None:
                self._decorates_method = False
                for x in inspect.getmembers(cb_args[0]):
                    if '__func__' in dir(x[1]):
                        # compare decorated function name with class functions
                        self._decorates_method = \
                            f.__name__ == x[1].__func__.__name__
                        if self._decorates_method:
                            break

            # for the first time only check if a transformation function is a
            # method
            if self._trans_is_method is None:
                self._trans_is_method = "self" in inspect.signature(
                    self._transformation).parameters

            current_coverage = self.coverage
            self._new_hits = []

            # if function is bound then remove "self" from the arguments list
            if self._decorates_method ^ self._trans_is_method:
                result = self._transformation(*cb_args[1:])
            else:
                result = self._transformation(*cb_args)

            # an illegal bin match is an error, not coverage - check it first
            # so that a raising policy cannot be masked by regular sampling
            illegal_hit = None
            for il_bin in self._il_bins:
                if self._relation(result, il_bin):
                    self._illegal_hits[_hashable(il_bin)] += 1
                    if illegal_hit is None:
                        illegal_hit = il_bin
            if (illegal_hit is not None) and self._raise_on_illegal:
                raise IllegalBinHitError(self._name, illegal_hit, result)

            # compare function result using relation function with matching
            # bins
            for bin in self._hits:
                if self._relation(result, bin):
                    self._hits[bin] += 1
                    if self._bins_labels is not None:
                        self._new_hits.append(self._labels_bins[bin])
                    else:
                        self._new_hits.append(bin)
                    # check bins callbacks
                    if bin in self._bins_callbacks:
                        self._bins_callbacks[bin]()
                    # if injective function, continue through all bins
                    if self._injection:
                        break

            # notify parent about new coverage level
            self._parent._update_coverage(self.coverage - current_coverage)

            # check threshold callbacks
            for ii in self._threshold_callbacks:
                if (ii > 100 * current_coverage / self.size
                        and ii <= 100 * self.coverage / self.size):
                    self._threshold_callbacks[ii]()

            return f(*cb_args, **cb_kwargs)
        return _wrapped_function

    @property
    def coverage(self):
        coverage = self._size
        for ii in self._hits:
            if self._hits[ii] < self._at_least:
                coverage -= self._weight
        return coverage

    @property
    def detailed_coverage(self):
        if self._bins_labels is not None:
            return dict(zip(self._bins_labels, list(self._hits.values())))
        return self._hits

    @property
    def illegal_hits(self):
        return dict(self._illegal_hits)


class CoverCross(CoverItem):
    """Class used to create coverage crosses as decorators.

    This decorator samples members of the decorated function (its signature).
    It matches tuples cross-bins which are Cartesian products of bins defined
    in :class:`CoverPoints <CoverPoint>` (items).

    Args:
        name (str): a ``CoverCross`` path and name, defining its position in a
            coverage trie.
        items (list): a list of :class:`CoverPoints <CoverPoint>` by names,
            to create a Cartesian product of cross-bins.
        ign_bins (list, optional): a list of bins to be ignored.
        weight (int, optional): a ``CoverCross`` weight (by default ``1``).
        at_least (int, optional): the number of hits per bin to be considered
            as covered (by default ``1``).
        il_bins (list, optional): a list of illegal cross-bins. As with
            ``ign_bins``, a ``None`` element is a wildcard matching any value
            at that position. Illegal cross-bins are removed from the coverage
            model (they contribute neither to the size nor to the coverage);
            sampling one records a hit in :meth:`illegal_hits` and, unless
            ``raise_on_illegal`` is disabled, raises an
            :class:`IllegalBinHitError`.
        raise_on_illegal (bool, optional): defines the illegal bin policy - if
            ``True`` (default), an :class:`IllegalBinHitError` is raised as
            soon as an illegal cross-bin is hit; if ``False``, the hit is only
            recorded in :meth:`illegal_hits`.

    Example:

    >>> @coverage.CoverPoint(
    ...     name = "top.parent.coverpoint1",
    ...     xf = lambda x, y: x,
    ...     bins = list(range(5)) # 4 bins in total
    ... )
    >>> @coverage.CoverPoint(
    ...     name = "top.parent.coverpoint2",
    ...     xf = lambda x, y: y,
    ...     bins = list(range(5)) # 4 bins in total
    ... )
    >>> @coverage.CoverCross(
    ...     name = "top.parent.covercross",
    ...     items = ["top.parent.coverpoint1", "top.parent.coverpoint2"],
    ...     ign_bins = [(1, 1), (4, 4)], # 4x4 - 2 = 14 bins in total
    ... )
    >>> def decorated_func(self, arg_a, arg_b):
    >>> # bin from the bins list [(1, 2), (1, 3)...(4, 3)] will be matched
    >>> # when a tuple (x=arg_a, y=arg_b) was sampled at this function call.
    ...     ...
    """

    # conditional Object creation, only if name not already registered
    def __new__(cls, name, items=[], ign_bins=[], weight=1, at_least=1,
                il_bins=[], raise_on_illegal=True):
        if name in coverage_db:
            return coverage_db[name]
        else:
            return super(CoverCross, cls).__new__(cls)

    def __init__(self, name, items=[], ign_bins=[], weight=1, at_least=1,
                 il_bins=[], raise_on_illegal=True):
        if not name in coverage_db:
            CoverItem.__init__(self, name)
            if self._parent is None:
                raise Exception("CoverCross must have a parent \
                                 (parent.CoverCross)")

            self._weight = weight
            self._at_least = at_least
            # equality operator is the defult ignore bins matching relation
            self._items = items
            self._il_bins = list(il_bins)
            self._raise_on_illegal = raise_on_illegal
            self._illegal_hits = OrderedDict.fromkeys(
                [_hashable(ii) for ii in il_bins], 0)

            bins_lists = []
            for cp_names in self._items:
                bins_lists.append(
                    coverage_db[cp_names].detailed_coverage.keys())

            # a map of cross-bins, key is a tuple of bins Cartesian product
            self._hits = dict.fromkeys(itertools.product(*bins_lists), 0)

            # remove ignore bins and illegal bins from the _hits map - neither
            # of them is a part of the coverage model
            for x_bin in list(self._hits.keys()):
                for excl_bin in itertools.chain(ign_bins, self._il_bins):
                    if _x_bin_matches(excl_bin, x_bin) and (x_bin in self._hits):
                        del self._hits[x_bin]

            self._size = self._weight * len(self._hits)
            self._parent._update_size(self._size)

    def __call__(self, f):
        @wraps(f)
        def _wrapped_function(*cb_args, **cb_kwargs):

            if len(cb_kwargs) > 0:
                raise Exception("Use of keyword args in sampling function call is not supported.")

            current_coverage = self.coverage
            self._new_hits = []

            hit_lists = []
            for cp_name in self._items:
                hit_lists.append(coverage_db[cp_name]._new_hits)

            # a list of hit cross-bins, key is a tuple of bins Cartesian
            # product
            illegal_hit = None
            for x_bin_hit in list(itertools.product(*hit_lists)):
                for il_bin in self._il_bins:
                    if _x_bin_matches(il_bin, x_bin_hit):
                        self._illegal_hits[_hashable(il_bin)] += 1
                        if illegal_hit is None:
                            illegal_hit = (il_bin, x_bin_hit)
                if x_bin_hit in self._hits:
                    self._hits[x_bin_hit] += 1
                    self._new_hits.append(x_bin_hit)
                    # check bins callbacks
                    if x_bin_hit in self._bins_callbacks:
                        self._bins_callbacks[x_bin_hit]()

            if (illegal_hit is not None) and self._raise_on_illegal:
                raise IllegalBinHitError(
                    self._name, illegal_hit[0], illegal_hit[1])

            # notify parent about new coverage level
            self._parent._update_coverage(self.coverage - current_coverage)

            # check threshold callbacks
            for ii in self._threshold_callbacks:
                if (ii > 100 * current_coverage / self.size
                        and ii <= 100 * self.coverage / self.size):
                    self._threshold_callbacks[ii]()

            return f(*cb_args, **cb_kwargs)
        return _wrapped_function

    @property
    def coverage(self):
        coverage = self._size
        for ii in self._hits:
            if self._hits[ii] < self._at_least:
                coverage -= self._weight
        return coverage

    @property
    def detailed_coverage(self):
        return self._hits

    @property
    def illegal_hits(self):
        return dict(self._illegal_hits)


class CoverTransition(CoverItem):
    """Class used to create transition (sequence) cover points as decorators.

    While a :class:`CoverPoint` matches a value sampled at a *single* sampling
    event, a ``CoverTransition`` matches an ordered sequence of values sampled
    at *successive* sampling events - the equivalent of a SystemVerilog
    transition bin (``bins t = (0 => 1 => 2);``). It is the natural way of
    covering FSM state transitions.

    Each bin is a sequence (tuple or list) of the same length ``N``. The last
    ``N`` sampled values are kept in a sliding window and matched element-wise
    against every bin according to the rule ``rel(sampled[i], bin[i]) == True``
    for all ``i``. Sampling starts contributing once ``N`` values have been
    collected, and the window slides by one value per sampling event, so
    overlapping sequences are matched.

    Args:
        name (str): a ``CoverTransition`` path and name, defining its position
            in a coverage trie.
        vname (str, optional): a name of the variable to be covered (use this
            only when covering a *single* variable in the decorated function
            signature).
        xf (func, optional): a transformation function which transforms
            arguments of the decorated function into the sampled value. If
            ``vname`` and ``xf`` are not defined, sampled is a single input
            argument (if only one exists) or a tuple (if multiple exist). Note
            that the ``self`` argument is *always* removed from the argument
            list.
        bins (list): a list of sequences (each of the same length >= 2) to be
            matched.
        bins_labels (list, optional): a list of labels (str) associated with
            defined bins. Both lists lengths must match.
        rel (func, optional): a relation function which defines the element
            matching relation (by default, the equality operator ``==``).
        weight (int, optional): a ``CoverTransition`` weight (by default
            ``1``).
        at_least (int, optional): the number of hits per bins to be considered
            as covered (by default ``1``).
        inj (bool, optional): "injection" feature, defines that only one
            bin can be matched at single sampling (default ``True``).

    Example:

    >>> @coverage.CoverTransition( # cover the FSM reset-request-ack sequence
    ...     name = "top.parent.transition1",
    ...     vname = "state",
    ...     bins = [("IDLE", "REQ", "ACK"), ("IDLE", "REQ", "IDLE")]
    ... )
    >>> def sample_state(self, state):
    ...     ...
    >>> # after sample_state("IDLE"), sample_state("REQ"), sample_state("ACK")
    >>> # the bin ("IDLE", "REQ", "ACK") is hit once
    """

    # conditional Object creation, only if name not already registered
    def __new__(cls, name, vname=None, xf=None, rel=None, bins=[],
                bins_labels=None, weight=1, at_least=1, inj=True):
        if name in coverage_db:
            return coverage_db[name]
        else:
            return super(CoverTransition, cls).__new__(cls)

    def __init__(self, name, vname=None, xf=None, rel=None, bins=[],
                 bins_labels=None, weight=1, at_least=1, inj=True):
        if not name in coverage_db:
            # validate the transition bins before the object is registered in
            # the coverage_db, so that a rejected definition does not pollute
            # the trie
            if len(bins) == 0:
                raise Exception("CoverTransition must define at least one \
                                 transition bin")

            if (bins_labels is not None) and (len(bins_labels) != len(bins)):
                raise Exception("Length of bins and bins_labels must be \
                                 equal")

            length = len(bins[0])
            if length < 2:
                raise Exception("CoverTransition bins must be sequences of at \
                                 least 2 elements")
            for bin in bins:
                if len(bin) != length:
                    raise Exception("All CoverTransition bins must be \
                                     sequences of equal length")

            CoverItem.__init__(self, name)
            if self._parent is None:
                raise Exception("CoverTransition must have a parent \
                                 (parent.CoverTransition)")

            self._length = length
            self._bins_labels = bins_labels
            self._transformation = xf
            self._vname = vname

            # equality operator is the default element matching relation
            self._relation = rel if rel is not None else operator.eq
            self._weight = weight
            self._at_least = at_least
            self._injection = inj

            # bins are stored as tuples, so that lists may be used as well
            bins = [tuple(bin) for bin in bins]
            self._hits = OrderedDict.fromkeys(bins, 0)

            # sliding window of the last self._length sampled values
            self._history = deque(maxlen=self._length)

            #make a map assigning label to the bin
            if self._bins_labels is not None:
                self._labels_bins = dict(zip(bins, bins_labels))

            # determines whether decorated a bound method
            self._decorates_method = None
            # determines whether transformation function is a bound method
            self._trans_is_method = None
            self._size = self._weight * len(self._hits)
            self._parent._update_size(self._size)

            self._new_hits = []  # list of bins hit per single function call

    def reset_history(self):
        """Drop the sampled values history.

        Call this whenever the sampled values stop being consecutive (e.g.
        between two independent packets or after a DUT reset), so that a
        transition is not falsely matched across the discontinuity.
        """
        self._history.clear()

    def __call__(self, f):
        @wraps(f)
        def _wrapped_function(*cb_args, **cb_kwargs):

            if len(cb_kwargs) > 0:
                raise Exception("Use of keyword args in sampling function call is not supported.")

            # if transformation function not defined, simply return arguments
            if self._transformation is None:
                if self._vname is None:
                    def dummy_f(*cb_args):  # return a tuple or single object
                        if len(cb_args) > 1:
                            return cb_args
                        else:
                            return cb_args[0]
                # if vname defined, match it to the decroated function args
                else:
                    arg_names = list(inspect.signature(f).parameters)
                    idx = arg_names.index(self._vname)

                    def dummy_f(*cb_args):
                        return cb_args[idx]

                self._transformation = dummy_f

            # for the first time only check if decorates method in the class
            if self._decorates_method is None:
                self._decorates_method = False
                for x in inspect.getmembers(cb_args[0]):
                    if '__func__' in dir(x[1]):
                        # compare decorated function name with class functions
                        self._decorates_method = \
                            f.__name__ == x[1].__func__.__name__
                        if self._decorates_method:
                            break

            # for the first time only check if a transformation function is a
            # method
            if self._trans_is_method is None:
                self._trans_is_method = "self" in inspect.signature(
                    self._transformation).parameters

            current_coverage = self.coverage
            self._new_hits = []

            # if function is bound then remove "self" from the arguments list
            if self._decorates_method ^ self._trans_is_method:
                result = self._transformation(*cb_args[1:])
            else:
                result = self._transformation(*cb_args)

            self._history.append(result)

            # match the sampled sequence only once the window is full
            if len(self._history) == self._length:
                sampled = tuple(self._history)
                for bin in self._hits:
                    if all(self._relation(sampled[ii], bin[ii])
                           for ii in range(self._length)):
                        self._hits[bin] += 1
                        if self._bins_labels is not None:
                            self._new_hits.append(self._labels_bins[bin])
                        else:
                            self._new_hits.append(bin)
                        # check bins callbacks
                        if bin in self._bins_callbacks:
                            self._bins_callbacks[bin]()
                        # if injective function, continue through all bins
                        if self._injection:
                            break

            # notify parent about new coverage level
            self._parent._update_coverage(self.coverage - current_coverage)

            # check threshold callbacks
            for ii in self._threshold_callbacks:
                if (ii > 100 * current_coverage / self.size
                        and ii <= 100 * self.coverage / self.size):
                    self._threshold_callbacks[ii]()

            return f(*cb_args, **cb_kwargs)
        return _wrapped_function

    @property
    def coverage(self):
        coverage = self._size
        for ii in self._hits:
            if self._hits[ii] < self._at_least:
                coverage -= self._weight
        return coverage

    @property
    def detailed_coverage(self):
        if self._bins_labels is not None:
            return dict(zip(self._bins_labels, list(self._hits.values())))
        return self._hits


class CoverCheck(CoverItem):
    """Class used to create coverage checks as decorators.

    It is a simplified :class:`CoverPoint` with defined 2 bins:
    *PASS* and *FAIL* and ``f_pass()`` and ``f_fail()`` functions.

    Args:
        name (str): a ``CoverCheck`` path and name, defining its position in a
            coverage trie.
        f_fail: a failure condition function - if it returns ``True``, the
            coverage level is set to ``0`` permanently.
        f_pass: a pass condition function - if it returns ``True``, the
            coverage level is set to ``weight`` after ``at_least`` hits.
        weight (int, optional): a ``CoverCheck`` weight (by default ``1``).
        at_least (int, optional): the number of hits of the ``f_pass`` function
            to consider a particular ``CoverCheck`` as covered.

    Example:

    >>> @coverage.CoverCheck(
    ...     name = "top.parent.check",
    ...     f_fail = lambda x : x == 0,
    ...     f_pass = lambda x : x < 5)
    >>> def decorated_fun(self, arg):
    >>> # CoverCheck is 100% covered when (arg < 5) and never (arg == 0) was
    >>> # sampled. CoverCheck is set to 0 unconditionally when at least once
    >>> # (arg == 0) was sampled.
    ...     ...
    """

    # conditional Object creation, only if name not already registered
    def __new__(cls, name, f_fail, f_pass=None, weight=1, at_least=1):
        if name in coverage_db:
            return coverage_db[name]
        else:
            return super(CoverCheck, cls).__new__(CoverCheck)

    def __init__(self, name, f_fail, f_pass=None, weight=1, at_least=1):
        if not name in coverage_db:
            CoverItem.__init__(self, name)
            if self._parent is None:
                raise Exception("CoverCheck must have a parent \
                                 (parent.CoverCheck)")
            self._weight = weight
            self._at_least = at_least
            self._f_pass = f_pass
            self._f_fail = f_fail
            self._size = weight
            self._hits = dict.fromkeys(["PASS", "FAIL"], 0)

            # determines whether decorated a bound method
            self._decorates_method = None
            # determines whether pass function is a bound method
            self._f_pass_is_method = None
            # determines whether fail function is a bound method
            self._f_fail_is_method = None
            self._parent._update_size(self._size)

    def __call__(self, f):
        @wraps(f)
        def _wrapped_function(*cb_args, **cb_kwargs):

            if len(cb_kwargs) > 0:
                raise Exception("Use of keyword args in sampling function call is not supported.")

            # if pass function not defined always return True
            if self._f_pass is None:
                def dummy_f(*cb_args):
                    return True
                self._f_pass = dummy_f

            # for the first time only check if decorates method in the class
            if self._decorates_method is None:
                self._decorates_method = False
                for x in inspect.getmembers(cb_args[0]):
                    if '__func__' in dir(x[1]):
                        # compare decorated function name with class functions
                        self._decorates_method = f.__name__ == x[
                            1].__func__.__name__
                        if self._decorates_method:
                            break

            # for the first time only check if a pass/fail function is a method
            if self._f_pass_is_method is None and self._f_pass:
                self._f_pass_is_method = "self" in inspect.signature(
                    self._f_pass).parameters
            if self._f_fail_is_method is None:
                self._f_fail_is_method = "self" in inspect.signature(
                    self._f_fail).parameters

            current_coverage = self.coverage

            # may be False (failed), True (passed) or None (undetermined)
            passed = None

            # if function is bound then remove "self" from the arguments list
            if self._decorates_method ^ self._f_pass_is_method:
                passed = True if self._f_pass(*cb_args[1:]) else None
            else:
                passed = True if self._f_pass(*cb_args) else None

            if self._decorates_method ^ self._f_fail_is_method:
                passed = False if self._f_fail(*cb_args[1:]) else passed
            else:
                passed = False if self._f_fail(*cb_args) else passed

            if passed:
                self._hits["PASS"] += 1
            elif passed is not None:
                self._hits["FAIL"] += 1

            if passed is not None:

                # notify parent about new coverage level
                self._parent._update_coverage(self.coverage - current_coverage)

                # check threshold callbacks
                for ii in self._threshold_callbacks:
                    if (ii > 100 * current_coverage / self.size
                            and ii <= 100 * self.coverage / self.size):
                        self._threshold_callbacks[ii]()

                # check bins callbacks
                if "PASS" in self._bins_callbacks and passed:
                    self._bins_callbacks["PASS"]()
                elif "FAIL" in self._bins_callbacks and not passed:
                    self._bins_callbacks["FAIL"]()

            return f(*cb_args, **cb_kwargs)
        return _wrapped_function

    @property
    def coverage(self):
        coverage = 0
        if self._hits["FAIL"] == 0 and self._hits["PASS"] >= self._at_least:
            coverage = self._weight
        return coverage

    @property
    def detailed_coverage(self):
        return self._hits


def coverage_section(*coverItems):
    """Combine multiple coverage items into a single decorator.

    Args:
        *coverItems ((multiple) :class:`CoverItem`): coverage primitives to be
            combined.

    Example:

    >>> my_coverage = coverage.coverage_section(
    ...     coverage.CoverPoint("x", ...),
    ...     coverage.CoverPoint("y", ...),
    ...     coverage.CoverCross("z", ...),
    ...     ...
    ... )
    >>>
    >>> @my_coverage
    >>> def decorated_fun(self, arg):
    ...     ...
    """
    def _nested(*decorators):
        def _decorator(f):
            for dec in reversed(*decorators):
                f = dec(f)
            return f
        return _decorator

    return _nested(coverItems)

# XML pretty print format - ElementTree lib extension
def _indent(elem, level=0):
    i = "\n" + level*"  "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + "  "
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
        for elem in elem:
            _indent(elem, level+1)
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
    else:
        if level and (not elem.tail or not elem.tail.strip()):
            elem.tail = i

def merge_coverage(logger, merged_file_name, *files):
    """ Function used for merging coverage metrics in XML and YAML format.

    Args:
        logger (func): a logger function
        merged_file_name (str): output filename
        *files ((multiple) str): comma separated filenames to merge coverage from

    Example:
    
    >>> import logging
    >>> logger = logging.getLogger(__name__).info
    >>> merge_coverage(logger, 'merged.xml', 'one.xml', 'other.xml') # merge one and other
    """
    from xml.etree import ElementTree as et
    import yaml

    l = len(files)
    if l == 0:
        raise ValueError('Coverage merger got no files to merge')

    def try_to_parse(parser_func, f, on_error):
        try:
            parser_func(f)
            return True
        except on_error:
            return False

    def is_xml(f):
        return try_to_parse(et.parse, f, et.ParseError)

    def is_yaml(f):
        return try_to_parse(yaml.safe_load, f, yaml.YAMLError)

    if is_xml(files[0]):
        filetype = 'xml'
        dbs = [et.parse(f).getroot() for f in files]
        logger(f'XML fileformat detected')

    elif is_yaml(files[0]):
        filetype = 'yaml'
        def load_yaml(filename, logger):
            with open(filename, 'r') as stream:
                try:
                    yaml_parsed = yaml.safe_load(stream)
                except yaml.YAMLError as exc:
                    logger(exc)
            return yaml_parsed
        dbs = [load_yaml(f, logger) for f in files]
        logger(f'YAML fileformat detected')

    else:
        raise ValueError('Coverage merger: unrecognized file format, provide yaml or xml')

    merged_db = dbs[0]

    def is_covercheck(attributes, bin_names):
        if 'type' in attributes:
            return attributes['type'] == str(CoverCheck)
        # Older XML exports have no type. A CoverCheck has two status bins
        # but only one weight of total size; a two-bin CoverPoint has two.
        return (int(attributes['size']) == int(attributes['weight'])
                and set(bin_names) == {'PASS', 'FAIL'})

    def merge():
        for db in dbs[1:]:
            merge_element(db)
        logger(f'Merged {l} {"file" if l==1 else "files"}')
        if filetype == 'xml':
            _indent(merged_db)
            et.ElementTree(merged_db).write(merged_file_name)
        else:
            with open(merged_file_name, 'w') as outfile:
                yaml.dump(merged_db, outfile, default_flow_style=False)
        logger(f'Saving coverage database as {merged_file_name}')

    def merge_element(db):
        if filetype == 'xml':
            pre_merge_db_dict = {elem.attrib['abs_name']: elem for elem in merged_db.iter()}
            name_to_elem = {el.attrib['abs_name']: el for el in merged_db.iter()}
            # Elements to be added, sort descending
            new_elements = [elem for elem in db.iter()
                            if elem.attrib['abs_name'] not in name_to_elem.keys()]
            new_elements.sort(key=lambda _: _.attrib['abs_name'].count('.'))
            # Bins that will be updated
            items_to_update = [elem for elem in db.iter() if 'bin' in elem.attrib
                               and elem not in new_elements]
        else:
            pre_merge_db_keys = list(merged_db.keys())
            new_elements = [elem_key for elem_key in db if elem_key not in merged_db]
            # Elements with bins that will be updated
            items_to_update = [elem_key for elem_key in db
                             if 'bins:_hits' in list(db[elem_key].keys())
                             and elem_key not in new_elements]

        def get_parent_name(abs_name):
            return '.'.join(abs_name.split('.')[:-1])

        if filetype == 'xml':
            def update_parent(name, bin_update=False, new_element_update=False,
                              coverage_upd=0, size_upd=0,):
                parent_name = get_parent_name(name)
                if parent_name == '':
                    return
                else:
                    if new_element_update:
                        coverage_upd = int(
                            name_to_elem[name].attrib['coverage'])
                        size_upd = int(
                            name_to_elem[name].attrib['size'])
                    elif bin_update:
                        coverage_upd = int(
                            name_to_elem[parent_name].attrib['weight'])
                        size_upd = 0

                    # Update current parent
                    name_to_elem[parent_name].attrib['coverage'] = str(int(
                        name_to_elem[parent_name].attrib['coverage'])
                        + coverage_upd)
                    name_to_elem[parent_name].attrib['size'] = str(int(
                        name_to_elem[parent_name].attrib['size'])+size_upd)
                    name_to_elem[parent_name].attrib['cover_percentage'] = str(
                        round((int(name_to_elem[parent_name].attrib['coverage'])
                        *100/int(name_to_elem[parent_name].attrib['size'])), 2))
                    # Recursively update parents
                    update_parent(parent_name, False, False, coverage_upd,
                                  size_upd)
        else:
            def update_parent(name, coverage_upd, size_upd=0):
                parent = get_parent_name(name)
                if parent == '':
                    return
                else:
                    coverage = merged_db[parent]['coverage']
                    size = merged_db[parent]['size']
                    merged_db[parent]['coverage'] = coverage + coverage_upd
                    if size_upd != 0:
                        merged_db[parent]['size'] = size + size_upd
                    merged_db[parent]['cover_percentage'] = round(merged_db[parent]['coverage']*100/merged_db[parent]['size'], 2)
                    # Update up to the root
                    update_parent(parent, coverage_upd, size_upd)

        def update_covercheck(name, attributes, bins):
            old_coverage = int(attributes['coverage'])
            new_coverage = 0
            if bins['FAIL'] == 0 and bins['PASS'] >= int(attributes['at_least']):
                new_coverage = int(attributes['weight'])
            percentage = round(new_coverage * 100 / int(attributes['size']), 2)
            attributes['coverage'] = (str(new_coverage) if filetype == 'xml'
                                      else new_coverage)
            attributes['cover_percentage'] = (str(percentage) if filetype == 'xml'
                                              else percentage)
            update_parent(name, coverage_upd=new_coverage - old_coverage)

        for elem in new_elements:
            # Update parents only once per new cg/cp
            if filetype == 'xml':
                abs_name = elem.attrib['abs_name']
                parent_name = get_parent_name(abs_name)
                name_to_elem[abs_name] = et.SubElement(
                    name_to_elem[parent_name], elem.tag, attrib=elem.attrib)
                if parent_name in pre_merge_db_dict:
                    update_parent(name=abs_name, bin_update=False,
                                  new_element_update=True)
            else:
                parent_name = get_parent_name(elem)
                if elem not in merged_db.keys():
                    merged_db[elem] = db[elem]
                if parent_name in pre_merge_db_keys:
                    update_parent(elem, db[elem]['coverage'], db[elem]['size'])

        # Update cps with bins / bins from the new db
        for elem in items_to_update:
            if filetype == 'xml':
                hits = int(elem.attrib['hits'])
                if hits > 0:
                    abs_name = elem.attrib['abs_name']
                    hits_orig = int(name_to_elem[abs_name].attrib['hits'])
                    # Update the bin value
                    name_to_elem[abs_name].attrib['hits'] = str(hits+hits_orig)
                    # Check if upstream needs updating
                    parent_name = get_parent_name(abs_name)
                    parent = name_to_elem[parent_name]
                    if is_covercheck(parent.attrib,
                                     (child.get('bin') for child in parent)):
                        bins = {child.attrib['bin']: int(child.attrib['hits'])
                                for child in parent}
                        update_covercheck(parent_name, parent.attrib, bins)
                        continue
                    parent_hits_threshold = int(
                        name_to_elem[parent_name].attrib['at_least'])
                    if (hits_orig < parent_hits_threshold
                        and hits_orig+hits >= parent_hits_threshold):
                        update_parent(name=abs_name, bin_update=True,
                                      new_element_update=False)
            else:
                new_hits_cnt = 0
                weight = merged_db[elem]['weight']
                at_least = merged_db[elem]['at_least']
                for bin_name, hits in db[elem]['bins:_hits'].items():
                    hits_orig = merged_db[elem]['bins:_hits'][bin_name]
                    if (hits_orig < at_least and hits_orig+hits >= at_least):
                        new_hits_cnt += 1
                    merged_db[elem]['bins:_hits'][bin_name] += hits
                if is_covercheck(merged_db[elem], merged_db[elem]['bins:_hits']):
                    update_covercheck(elem, merged_db[elem], merged_db[elem]['bins:_hits'])
                elif new_hits_cnt > 0:
                    coverage_upd = weight*new_hits_cnt
                    merged_db[elem]['coverage'] = merged_db[elem]['coverage']+coverage_upd
                    merged_db[elem]['cover_percentage'] = round(
                        merged_db[elem]['coverage']*100/merged_db[elem]['size'], 2)
                    update_parent(elem, coverage_upd) # update cover recursively

    merge()


def _merge_chunk(args):
    """Merge one chunk of coverage files into a single output file.

    This is the ``map`` step of :func:`~.merge_coverage_parallel`. It is a
    module-level function (and not a closure) so that it can be pickled and
    dispatched to a worker process.

    Args:
        args (tuple): a ``(output_filename, files)`` tuple.

    Returns:
        str: the output filename.
    """
    out, files = args
    merge_coverage(lambda *_: None, out, *files)
    return out


def _coverage_signature(filename):
    """Return the *graft key set* of one coverage database.

    This is the ``map`` step of the precondition check of
    :func:`~.merge_coverage_parallel`, and is a module-level function for the
    same reason as :func:`~._merge_chunk`: so that it can be pickled.

    :func:`~.merge_coverage` folds every database into the *first* one, and a
    key which is missing from that accumulator is grafted onto it. A
    tree-reduce re-bases every chunk on the chunk's own first file, so grafting
    is only equivalent to the serial fold when there is nothing to graft - that
    is, when every input carries exactly the same keys. Then the merge is a
    pure per-bin addition of hits (associative and commutative), and every item
    attribute - ``weight``, ``at_least``, the bin labels - is taken from the
    accumulator, which is the first file either way.

    The keys returned here are therefore the keys :func:`~.merge_coverage`
    itself compares, read from the document with no lossy projection in
    between:

    * XML: the ``abs_name`` attribute of *every* element, which is what
      ``new_elements`` is computed from. For a bin that attribute is
      ``<item>.bin<N>`` with ``N`` a positional counter written by
      :meth:`CoverageDB.export_to_xml`, so what distinguishes two cover items
      is how *many* ``<binN>`` children they have - **not** the ``bin``
      attribute, which is only a label and is ``str(key)``, so two distinct
      bins of one item can carry the very same one (``bins=[0, '0']``).
      Reading the labels back through :func:`~.load_coverage` - which keys its
      ``bins`` dict by that label - would collapse such a pair and report two
      differently sized databases as identical.
    * YAML: the top-level element names, which is what ``new_elements`` is
      computed from, and per element the keys of its ``bins:_hits`` mapping,
      which is what the hit update indexes the accumulator with.

    No dictionary or set is built over the keys, so a repeated key stays
    visible in the signature and two documents can only compare equal if they
    carry the same keys the same number of times.

    Args:
        filename (str): a coverage database in XML or YAML format.

    Returns:
        tuple: an order-independent, comparable key set of the database, or
        ``None`` if it cannot be read - in which case the caller must not
        attempt the tree-reduce. The error is not raised here: the serial merge
        the caller falls back to is the reference behaviour, errors included.
    """
    from xml.etree import ElementTree as et
    import yaml

    try:
        try:
            root = et.parse(filename).getroot()
        except et.ParseError:
            root = None

        if root is not None:
            # merge_coverage grafts an element whose abs_name the accumulator
            # does not carry, so the abs_names *are* the precondition
            names = []
            for elem in root.iter():
                if 'abs_name' not in elem.attrib:
                    # merge_coverage indexes every element by abs_name, so a
                    # document without one is a matter between that document
                    # and the serial merge - not something to reduce over
                    return None
                names.append(elem.attrib['abs_name'])
            return ('xml', tuple(sorted(names)))

        with open(filename, 'r') as stream:
            db = yaml.safe_load(stream)
        if not isinstance(db, dict):
            return None

        items = []
        for name, attrib in db.items():
            if not isinstance(attrib, dict):
                return None
            bins = ()
            if 'bins:_hits' in attrib:
                if not isinstance(attrib['bins:_hits'], dict):
                    return None
                # repr and not str: the YAML mapping keeps a bin key's type, so
                # 0 and '0' are two keys here, and must stay two in the
                # signature
                bins = tuple(sorted(repr(_bin)
                                    for _bin in attrib['bins:_hits']))
            items.append((repr(name), bins))
        return ('yaml', tuple(sorted(items)))
    except Exception:
        return None


def merge_coverage_parallel(logger, merged_file_name, *files, processes=None,
                            chunk_size=None, work_dir=None):
    """Merge coverage metrics in XML or YAML format using a tree-reduce.

    Functionally identical to :func:`~.merge_coverage`, but the merge is
    performed as a map-reduce over a pool of worker processes instead of a
    single serial left fold. The files are split into chunks which are merged
    concurrently, and the partial results are merged again round by round until
    a single database remains, which is written to ``merged_file_name``.

    The result is *identical* to the serial merge: the coverage level of a bin
    is a function of the total number of hits it received, which does not
    depend on the order or the grouping in which the databases were combined.

    That equivalence holds as long as the tree-reduce never has to graft a
    missing key onto a partial result, because the serial fold grafts onto the
    *first* database while the tree-reduce would graft onto the first database
    *of each chunk*. The inputs are therefore checked against the keys the
    merge itself compares (see :func:`~._coverage_signature`) before any chunk
    is merged. Databases which do not all carry the same keys - a regression
    whose runs exercised different cover points, or the same cover point
    declared with a different number of bins - and databases whose keys cannot
    be read at all are merged by the serial :func:`~.merge_coverage` instead,
    which is also what makes an unreadable or malformed input fail exactly the
    way it fails there. Only the speed-up is conditional; the result never is.

    This is worth using for large regression rollups (many seeds, one
    testbench), where the serial merge becomes a tail-latency bottleneck. For a
    handful of files the process startup cost dominates, so the function falls
    back to the serial :func:`~.merge_coverage`.

    Args:
        logger (func): a logger function.
        merged_file_name (str): output filename.
        *files ((multiple) str): filenames to merge coverage from.
        processes (int, optional): the number of worker processes (by default
            ``os.cpu_count()``).
        chunk_size (int, optional): the number of databases merged by a single
            worker task. By default one chunk per worker process, which keeps
            every worker busy in the first round while writing the fewest
            possible intermediate databases - each extra round costs an
            additional parse and serialization of every partial result, which
            is the dominant overhead of the tree-reduce.
        work_dir (str, optional): directory for the intermediate partial
            merges (by default a temporary directory, removed afterwards).

    Example:

    >>> # merge 64 per-seed coverage databases on 8 cores
    >>> merge_coverage_parallel(print, 'merged.xml', *seed_files, processes=8)
    """
    import os
    import shutil
    import tempfile
    from concurrent.futures import ProcessPoolExecutor

    files = list(files)
    if len(files) == 0:
        raise ValueError('Coverage merger got no files to merge')

    if (chunk_size is not None) and (chunk_size < 2):
        raise ValueError('Coverage merger chunk_size must be at least 2')

    if processes is None:
        processes = os.cpu_count() or 1

    if chunk_size is None:
        # one chunk per worker - a single parallel round plus a final reduce
        chunk_size = max(2, -(-len(files) // max(processes, 1)))

    # a serial merge is cheaper than spawning a process pool for a single task
    if processes < 2 or len(files) <= chunk_size:
        return merge_coverage(logger, merged_file_name, *files)

    suffix = os.path.splitext(merged_file_name)[1]
    own_work_dir = work_dir is None
    created_work_dir = None

    round_no = 0
    try:
        with ProcessPoolExecutor(max_workers=processes) as executor:
            # the tree-reduce is only equivalent to the serial left fold when
            # every database carries the same keys - reading the key sets costs
            # one parse per file, so it is mapped over the pool too
            signatures = list(executor.map(_coverage_signature, files))
            reducible = (None not in signatures
                         and all(sig == signatures[0] for sig in signatures))

            if reducible:
                # no intermediate database is written unless the reduce runs
                if own_work_dir:
                    work_dir = created_work_dir = tempfile.mkdtemp(
                        prefix='cocotb_coverage_merge_')
                else:
                    os.makedirs(work_dir, exist_ok=True)

                while len(files) > 1:
                    chunks = [files[ii:ii + chunk_size]
                              for ii in range(0, len(files), chunk_size)]
                    tasks = []
                    # a chunk of one is already merged - carry it to the next
                    # round
                    carried = [chunk[0] for chunk in chunks
                               if len(chunk) == 1]
                    for idx, chunk in enumerate(chunks):
                        if len(chunk) > 1:
                            out = os.path.join(
                                work_dir, 'merge_r%d_c%d%s' % (round_no, idx,
                                                               suffix))
                            tasks.append((out, chunk))
                    logger('Merge round %d: %d parallel partial merges' %
                           (round_no, len(tasks)))
                    files = list(executor.map(_merge_chunk, tasks)) + carried
                    round_no += 1

        if not reducible:
            # a chunk would have to graft a key onto a base which does not
            # carry it, and the serial fold grafts onto a different base - the
            # only way to stay a drop-in replacement is to be the serial merge
            logger('Merge: the databases do not share a single key set - '
                   'merging them serially')
            return merge_coverage(logger, merged_file_name, *files)

        # the reduce produced a single database - publish it under the
        # requested name
        shutil.copyfile(files[0], merged_file_name)
        logger('Saving coverage database as %s' % merged_file_name)
    finally:
        if created_work_dir is not None:
            shutil.rmtree(created_work_dir, ignore_errors=True)


def load_coverage(filename):
    """Load a coverage database from an XML or YAML document.

    Reads back a database written by :meth:`CoverageDB.export_to_xml`,
    :meth:`CoverageDB.export_to_yaml`, :func:`~.merge_coverage` or
    :func:`~.merge_coverage_parallel`, and returns it in a format-independent
    form. This is the inverse of the exporters: the live
    :data:`coverage_db` only ever describes the coverage of the *current*
    process, so measuring closure over a whole regression requires reading the
    merged database back.

    Only the leaf items (those carrying bins) are returned - the cover groups
    above them are pure aggregates and are recomputed by
    :func:`~.coverage_closure`.

    Args:
        filename (str): a coverage database in XML or YAML format.

    Returns:
        dict: a dictionary mapping the absolute item name to a dictionary with
        the ``weight`` and ``at_least`` attributes of the item and its
        ``bins`` (a dictionary of bin -> number of hits).

    Example:

    >>> db = load_coverage('merged.xml')
    >>> db['top.covergroup1.coverpoint1']['bins']
    {'0': 3, '1': 0}
    """
    from xml.etree import ElementTree as et
    import yaml

    items = {}

    try:
        root = et.parse(filename).getroot()
    except et.ParseError:
        root = None

    if root is not None:
        for elem in root.iter():
            if 'at_least' not in elem.attrib:
                continue
            bins = {}
            for child in elem:
                if 'bin' in child.attrib:
                    bins[child.attrib['bin']] = int(child.attrib['hits'])
            items[elem.attrib['abs_name']] = {
                'weight': int(elem.attrib['weight']),
                'at_least': int(elem.attrib['at_least']),
                'bins': bins,
            }
        return items

    with open(filename, 'r') as stream:
        db = yaml.safe_load(stream)

    if not isinstance(db, dict):
        raise ValueError(
            'Coverage loader: unrecognized file format, provide yaml or xml')

    for name, attrib in db.items():
        if not isinstance(attrib, dict) or 'bins:_hits' not in attrib:
            continue
        items[name] = {
            'weight': attrib['weight'],
            'at_least': attrib['at_least'],
            'bins': dict(attrib['bins:_hits']),
        }
    return items


def coverage_closure(filename, node='', exclude=None):
    """Measure the coverage closure of an exported or merged coverage database.

    Answers the question a regression actually asks - *are we done?* - over the
    merged database rather than over a single run: which fraction of the
    coverage model has been closed, and precisely which bins are still open.

    A bin counts as covered when it has been hit at least ``at_least`` times,
    which is the same rule the live :class:`CoverPoint` applies, so the numbers
    reported here match the ones the simulation reported - except that the hits
    of all merged runs are summed.

    Excluded bins are removed from *both* the size and the coverage, exactly
    like the ``ign_bins`` of a :class:`CoverPoint`. Exclusions are applied at
    closure time (and not at sampling time) because the usual reason to exclude
    a bin - a formal proof that it is unreachable - is only available once the
    regression has already run. Bins are matched by their string form, so the
    same exclusion list works for an XML and a YAML database.

    Note that the closure is recomputed uniformly from the exported bins. The
    latching failure semantics of a :class:`CoverCheck` is not modelled: its
    *PASS* and *FAIL* bins are reported like the bins of any other item.

    Args:
        filename (str): a coverage database in XML or YAML format.
        node (str, optional): restrict the report to the items under this node
            of the coverage trie (by default, the whole database).
        exclude (dict, optional): a dictionary mapping an item name to the
            list of its bins to be excluded from the closure.

    Returns:
        dict: a report containing the total ``size``, ``coverage`` and
        ``cover_percentage``, the number of ``excluded`` bins, a
        ``uncovered_bins`` dictionary mapping an item name to the list of its
        bins which are still open (items fully covered are not listed), and an
        ``items`` dictionary holding the same figures per item.

    Example:

    >>> report = coverage_closure('merged.xml',
    ...                           exclude={'top.cg.cp1': ['7']})
    >>> report['cover_percentage']
    100.0
    >>> report['uncovered_bins']
    {}
    """
    items = load_coverage(filename)
    exclude = exclude if exclude is not None else {}

    total_size = 0
    total_coverage = 0
    total_excluded = 0
    uncovered_bins = {}
    per_item = {}

    for name in sorted(items):
        if not name.startswith(node):
            continue

        item = items[name]
        excluded = set(str(ii) for ii in exclude.get(name, []))

        size = 0
        covered = 0
        uncovered = []
        for bin, hits in item['bins'].items():
            if str(bin) in excluded:
                total_excluded += 1
                continue
            size += item['weight']
            if hits >= item['at_least']:
                covered += item['weight']
            else:
                uncovered.append(bin)

        per_item[name] = {
            'size': size,
            'coverage': covered,
            'cover_percentage': (100 * covered / size) if size else 0.0,
            'uncovered_bins': uncovered,
        }
        if uncovered:
            uncovered_bins[name] = uncovered

        total_size += size
        total_coverage += covered

    return {
        'size': total_size,
        'coverage': total_coverage,
        'cover_percentage': (100 * total_coverage / total_size
                             if total_size else 0.0),
        'excluded': total_excluded,
        'uncovered_bins': uncovered_bins,
        'items': per_item,
    }


def _covered_bins(db_root):
    """Return the set of covered-bin ``abs_name``\\ s in one XML coverage DB.

    A bin is *covered* when its ``hits`` reaches the ``at_least`` threshold of
    its parent coverpoint -- the exact rule the coverage model itself uses
    (see :attr:`CoverPoint.coverage`). The parent threshold is looked up via
    the bin's ``abs_name`` so the definition is independent of tag naming.
    """
    name_to_elem = {el.attrib['abs_name']: el for el in db_root.iter()
                    if 'abs_name' in el.attrib}
    covered = set()
    for el in db_root.iter():
        attrib = el.attrib
        if 'hits' not in attrib or 'bin' not in attrib:
            continue  # not a bin leaf
        abs_name = attrib['abs_name']
        parent_name = '.'.join(abs_name.split('.')[:-1])
        parent = name_to_elem.get(parent_name)
        at_least = int(parent.attrib.get('at_least', 1)) if parent is not None else 1
        if int(attrib['hits']) >= at_least:
            covered.add(abs_name)
    return covered


def rank_coverage(logger, *files):
    """Rank/grade a set of coverage runs by their unique contribution.

    Given several per-run coverage databases (as written by
    :meth:`CoverageDB.export_to_xml`), this greedily orders the runs so each
    step adds the most *new* covered bins to the accumulated pool -- the same
    marginal-contribution grading commercial tools call *test ranking*. Runs
    that add no new coverage are reported as redundant (marginal ``0``), which
    lets a regression prune duplicate seeds. The cumulative ``coverage_pct``
    column is the closure *trend* as runs are added in ranked order.

    Ties (equal marginal contribution) break on the filename so the ranking is
    deterministic and reproducible.

    Args:
        logger (func): a logger function (e.g. ``print`` or ``log.info``).
        *files ((multiple) str): coverage database filenames (XML) to rank.

    Returns:
        list of dict: one entry per run, in ranked order, each with keys
        ``rank``, ``file``, ``marginal_bins``, ``cumulative_bins``,
        ``total_bins``, ``coverage_pct`` and ``redundant``.

    Example:

    >>> rank_coverage(print, 'seed1.xml', 'seed2.xml', 'seed3.xml')
    """
    from xml.etree import ElementTree as et

    if len(files) == 0:
        raise ValueError('Coverage ranker got no files to rank')

    per_file = {}
    for f in files:
        try:
            root = et.parse(f).getroot()
        except et.ParseError as exc:
            raise ValueError(
                f'Coverage ranker: {f} is not a valid XML coverage DB'
            ) from exc
        per_file[f] = _covered_bins(root)

    universe = set().union(*per_file.values()) if per_file else set()
    total = len(universe)

    remaining = dict(per_file)
    accumulated = set()
    ranking = []
    rank = 0
    while remaining:
        # pick the run adding the most new bins; tie-break on filename
        best_file = min(
            remaining,
            key=lambda f: (-len(remaining[f] - accumulated), f),
        )
        marginal = remaining[best_file] - accumulated
        accumulated |= marginal
        rank += 1
        ranking.append({
            'rank': rank,
            'file': best_file,
            'marginal_bins': len(marginal),
            'cumulative_bins': len(accumulated),
            'total_bins': total,
            'coverage_pct': round(len(accumulated) * 100 / total, 2) if total else 0.0,
            'redundant': len(marginal) == 0,
        })
        del remaining[best_file]

    logger('Coverage test ranking (greedy marginal contribution):')
    logger(f'{"rank":>4}  {"marginal":>8}  {"cumulative":>10}  {"cover%":>7}  file')
    for r in ranking:
        tag = ' (redundant)' if r['redundant'] else ''
        logger(f'{r["rank"]:>4}  {r["marginal_bins"]:>8}  '
               f'{r["cumulative_bins"]:>3}/{r["total_bins"]:<6}  '
               f'{r["coverage_pct"]:>6}%  {r["file"]}{tag}')
    return ranking

# deprecated

def reportCoverage(logger, bins=False):
    """.. deprecated:: 1.0"""
    warnings.warn(
        "Function reportCoverage() is deprecated, use "
        + "coverage_db.report_coverage() instead"
    )
    coverage_db.report_coverage(logger, bins)


def coverageSection(*coverItems):
    """.. deprecated:: 1.0"""
    warnings.warn(
        "Function coverageSection() is deprecated, use coverage_section() instead"
    )
    return coverage_section(*coverItems)
