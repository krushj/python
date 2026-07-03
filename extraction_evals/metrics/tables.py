"""Table accuracy via TEDS — Tree-Edit-Distance Similarity.

TEDS = 1 - APTED(tree(pred), tree(true)) / max(#nodes). It compares two HTML
tables as trees (tag + rowspan/colspan + cell text), so both structure and content
count. This is the OmniDocBench / PubTabNet metric, implemented on `apted` + `lxml`;
cell-content distance uses rapidfuzz instead of the original `distance` package.

Every extractor emits tables as HTML in result.metadata["tables"], so this metric
never knows which tool produced them.
"""
from __future__ import annotations

from collections import deque


# ---------------------------------------------------------------------------
# apted tree node + edit-cost config
# ---------------------------------------------------------------------------
def _build_teds_classes():
    from apted import APTED, Config
    from apted.helpers import Tree
    from rapidfuzz.distance import Levenshtein

    class TableTree(Tree):
        def __init__(self, tag, colspan=None, rowspan=None, content=None, *children):
            self.tag = tag
            self.colspan = colspan
            self.rowspan = rowspan
            self.content = content
            self.children = list(children)

        def bracket(self):
            if self.tag == "td":
                result = '"tag": %s, "colspan": %d, "rowspan": %d, "text": %s' % (
                    self.tag, self.colspan or 1, self.rowspan or 1, self.content,
                )
            else:
                result = '"tag": %s' % self.tag
            for child in self.children:
                result += child.bracket()
            return "{{{}}}".format(result)

    class CustomConfig(Config):
        @staticmethod
        def maximum(*sequences):
            return max(map(len, sequences)) or 1

        def normalized_distance(self, *sequences):
            return float(Levenshtein.distance(*sequences)) / self.maximum(*sequences)

        def rename(self, node1, node2):
            if (node1.tag != node2.tag or node1.colspan != node2.colspan
                    or node1.rowspan != node2.rowspan):
                return 1.0
            if node1.tag == "td" and (node1.content or node2.content):
                return self.normalized_distance(node1.content or [], node2.content or [])
            return 0.0

    return APTED, CustomConfig, TableTree


class _TEDS:
    def __init__(self, structure_only: bool = False):
        self.structure_only = structure_only
        self.APTED, self.CustomConfig, self.TableTree = _build_teds_classes()

    def _tokenize(self, node, tokens):
        tokens.append("<%s>" % node.tag)
        if node.text is not None:
            tokens += list(node.text)
        for n in node.getchildren():
            self._tokenize(n, tokens)
        if node.tag != "unk":
            tokens.append("</%s>" % node.tag)
        if node.tag != "td" and node.tail is not None:
            tokens += list(node.tail)

    def _load(self, node, parent=None):
        if node.tag == "td":
            if self.structure_only:
                cell = []
            else:
                toks: list = []
                self._tokenize(node, toks)
                cell = toks[1:-1].copy()
            new = self.TableTree(
                node.tag,
                int(node.attrib.get("colspan", "1")),
                int(node.attrib.get("rowspan", "1")),
                cell, *deque(),
            )
        else:
            new = self.TableTree(node.tag, None, None, None, *deque())
        if parent is not None:
            parent.children.append(new)
        if node.tag != "td":
            for n in node.getchildren():
                self._load(n, new)
        if parent is None:
            return new

    def evaluate(self, pred_html: str, true_html: str) -> float:
        from lxml import html as lxml_html

        if not pred_html or not true_html:
            return 0.0
        pred = _first_table(lxml_html, pred_html)
        true = _first_table(lxml_html, true_html)
        if pred is None or true is None:
            return 0.0
        n_nodes = max(len(pred.xpath(".//*")), len(true.xpath(".//*"))) + 1
        tp, tt = self._load(pred), self._load(true)
        dist = self.APTED(tp, tt, self.CustomConfig()).compute_edit_distance()
        return max(0.0, 1.0 - float(dist) / n_nodes)


def _first_table(lxml_html, markup: str):
    try:
        root = lxml_html.fromstring(markup)
    except Exception:  # noqa: BLE001
        return None
    if root.tag == "table":
        return root
    found = root.xpath("//table")
    return found[0] if found else None


_singleton: _TEDS | None = None


def teds(pred_html: str, true_html: str, *, structure_only: bool = False) -> float:
    """TEDS for a single table pair, in [0,1] (1 = identical)."""
    global _singleton
    if _singleton is None or _singleton.structure_only != structure_only:
        _singleton = _TEDS(structure_only=structure_only)
    return _singleton.evaluate(pred_html, true_html)


def teds_document(pred_tables, true_tables, *, structure_only: bool = False):
    """Document-level table score: align tables by reading order, average per-table
    TEDS, and penalise count mismatch (a missing or spurious table scores 0).
    Returns None when there is no reference table to score against."""
    if not true_tables:
        return None
    n = max(len(pred_tables), len(true_tables))
    scores = []
    for i in range(n):
        if i < len(pred_tables) and i < len(true_tables):
            scores.append(teds(pred_tables[i], true_tables[i], structure_only=structure_only))
        else:
            scores.append(0.0)  # count mismatch: unmatched table on either side
    return round(sum(scores) / len(scores), 4) if scores else None
