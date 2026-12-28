"""PII masking of query results (G30). Owned by Agent A.

Every output column of a query is traced back to the dataset columns it is
computed from: through aliases, expressions, CTEs, derived tables, scalar
subqueries, set-operation branches (by position) and ``SELECT *``. The trace uses
sqlglot's ``qualify`` (star expansion, column qualification) and scope tree.

Rules:

* If any source column has a PII hint other than ``none`` (including
  ``unchecked``: the profile did not cover it), every cell of that output column
  becomes ``[pii:<hint>]`` and the column is listed in ``masked_columns``.
* A column that cannot be traced is masked as ``[pii:unchecked]`` (fail closed).
  If the whole query cannot be traced, every output column is masked.
* A column reference used only as the direct argument of ``COUNT(...)`` /
  ``COUNT(DISTINCT ...)`` does not count as a source: a count reveals no value.
  Every other use counts, including ``MIN``/``MAX``, string functions, CASE
  branches and window clauses (over-masking is accepted).
* Columns referenced only in WHERE / GROUP BY / JOIN / ORDER BY of the outer
  query are not sources (they filter or order rows but are not output). Inside a
  scalar subquery in the select list, every column counts.

Hints come from the Profiler profile, mapped to the cleaned column names by
position, as ``preview_table`` does. If the profile cannot be computed, every
column is ``unchecked``.
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.expressions.core import Expr
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope

from .sql_guard import SQLGLOT_DIALECT, ascii_lower
from .sql_types import Dialect

Source = tuple[str, str]  # (table, column), both ASCII-lowercased
UNCHECKED = "unchecked"
_NONE = "none"
_ALIAS_PREFIX = "__autobi_t"


# --------------------------------------------------------------------------- #
# Hints
# --------------------------------------------------------------------------- #


def hints_from_profile(profile: Any, tables: list[dict]) -> dict[Source, str]:
    """``{(table, cleaned column): hint}`` for every column of ``tables``.

    ``tables`` is dataset detail ``schema.tables``. Profile columns are matched by
    position because stored names can differ from the cleaned ones; a column the
    profile does not cover is ``unchecked``.
    """
    by_name = {t.name: t for t in (getattr(profile, "tables", None) or [])}
    hints: dict[Source, str] = {}
    for table in tables:
        prof = by_name.get(table["name"])
        prof_cols = list(prof.columns) if prof is not None else []
        for i, col in enumerate(table["columns"]):
            hint = UNCHECKED
            if i < len(prof_cols):
                hint = str(prof_cols[i].pii_hint.value)
            key = (ascii_lower(table["name"]), ascii_lower(col["name"]))
            if hints.get(key, _NONE) == _NONE:  # case-colliding names: PII wins
                hints[key] = hint
    return hints


def dataset_hints(dataset_id: str, tables: list[dict], settings=None) -> dict[Source, str]:
    """Hints from the cached (or freshly computed) profile; fails closed."""
    from .profiler import Profiler

    try:
        profile = Profiler(dataset_id, settings).profile()
    except Exception:
        return {
            (ascii_lower(t["name"]), ascii_lower(c["name"])): UNCHECKED
            for t in tables
            for c in t["columns"]
        }
    return hints_from_profile(profile, tables)


# --------------------------------------------------------------------------- #
# Lineage
# --------------------------------------------------------------------------- #


def trace_sources(
    tree: Expr, dialect: Dialect, tables: list[dict]
) -> list[set[Source] | None] | None:
    """Source columns of each output column of ``tree`` (a guarded query).

    An entry is ``None`` when that column cannot be traced; the whole result is
    ``None`` when the query cannot be analysed at all.
    """
    try:
        return _trace(tree, Dialect(dialect), tables)
    except Exception:
        return None


def _trace(tree: Expr, dialect: Dialect, tables: list[dict]) -> list[set[Source] | None] | None:
    tree = tree.copy()
    real = {ascii_lower(t["name"]): i for i, t in enumerate(tables)}
    for cte in tree.find_all(exp.CTE):
        alias = ascii_lower(cte.alias_or_name)
        if alias in real or alias.startswith(_ALIAS_PREFIX):
            return None  # a CTE shadowing a table name: refuse to guess
    # Dataset table names may be hostile text; give them safe names for analysis.
    alias_to_table: dict[str, str] = {}
    for table in tree.find_all(exp.Table):
        index = real.get(ascii_lower(table.name))
        if index is None:
            continue
        safe = f"{_ALIAS_PREFIX}{index}"
        alias_to_table[safe] = ascii_lower(tables[index]["name"])
        if not table.alias:
            table.set("alias", exp.TableAlias(this=exp.to_identifier(table.name, quoted=True)))
        table.set("this", exp.to_identifier(safe, quoted=True))
    schema: dict[str, object] = {
        f"{_ALIAS_PREFIX}{i}": {ascii_lower(c["name"]): "TEXT" for c in t["columns"]}
        for i, t in enumerate(tables)
    }
    qualified = qualify(
        tree,
        schema=schema,
        dialect=SQLGLOT_DIALECT[dialect],
        validate_qualify_columns=False,
        quote_identifiers=False,
    )
    root = build_scope(qualified)
    if root is None:
        return None
    tracer = _Tracer(alias_to_table)
    width = len(_left_select(root.expression).selects)
    return [tracer.output(root, i) for i in range(width)]


def _left_select(node: Expr) -> exp.Select:
    while isinstance(node, exp.SetOperation):
        node = node.this
    if isinstance(node, exp.Subquery):
        return _left_select(node.this)
    assert isinstance(node, exp.Select)
    return node


class _Tracer:
    def __init__(self, alias_to_table: dict[str, str]) -> None:
        self.alias_to_table = alias_to_table
        self.memo: dict[tuple[int, int], set[Source] | None] = {}
        self.active: set[tuple[int, int]] = set()

    def output(self, scope: Scope, index: int) -> set[Source] | None:
        key = (id(scope), index)
        if key in self.memo:
            return self.memo[key]
        if key in self.active:  # recursive CTE: cannot trace
            return None
        self.active.add(key)
        try:
            result = self._output(scope, index)
        finally:
            self.active.discard(key)
        self.memo[key] = result
        return result

    def _output(self, scope: Scope, index: int) -> set[Source] | None:
        if isinstance(scope.expression, exp.SetOperation):
            out: set[Source] = set()
            for branch in scope.set_operation_scopes:
                part = self.output(branch, index)
                if part is None:
                    return None
                out |= part
            return out if scope.set_operation_scopes else None
        select = scope.expression
        if not isinstance(select, exp.Select) or index >= len(select.selects):
            return None
        projection = select.selects[index]
        if projection.find(exp.Star) is not None and not _only_count_star(projection):
            return None
        return self._expression(scope, projection)

    def by_name(self, scope: Scope, name: str) -> set[Source] | None:
        names = [ascii_lower(s.alias_or_name) for s in _left_select(scope.expression).selects]
        key = ascii_lower(name)
        if names.count(key) != 1:
            return None
        return self.output(scope, names.index(key))

    def _expression(self, scope: Scope, node: Expr) -> set[Source] | None:
        out: set[Source] = set()
        for col in node.find_all(exp.Column):
            if _counted_only(col):
                continue
            owner = _scope_for(scope, col)
            if owner is None:
                return None
            part = self._column(owner, col)
            if part is None:
                return None
            out |= part
        return out

    def _column(self, scope: Scope, col: exp.Column) -> set[Source] | None:
        table = col.table
        if not table:
            return None
        current: Scope | None = scope
        while current is not None:
            source = current.sources.get(table)
            if source is not None:
                break
            current = current.parent
        else:
            return None
        if isinstance(source, exp.Table):
            real = self.alias_to_table.get(source.name)
            if real is None:
                return None
            return {(real, ascii_lower(col.name))}
        if isinstance(source, Scope):
            return self.by_name(source, col.name)
        return None


def _only_count_star(node: Expr) -> bool:
    return all(isinstance(s.parent, exp.Count) for s in node.find_all(exp.Star))


def _counted_only(col: exp.Column) -> bool:
    parent = col.parent
    while isinstance(parent, exp.Distinct):
        parent = parent.parent
    return isinstance(parent, exp.Count)


def _scope_for(scope: Scope, col: exp.Column) -> Scope | None:
    """The scope whose SELECT directly contains ``col`` (scalar subqueries too)."""
    select = col.find_ancestor(exp.Select)
    if select is None:
        return None
    if select is scope.expression:
        return scope
    for child in scope.traverse():
        if child.expression is select:
            return child
    return None


# --------------------------------------------------------------------------- #
# Masking
# --------------------------------------------------------------------------- #


def mask_rows(
    names: list[str],
    rows: list[list[Any]],
    *,
    sources: list[set[Source] | None] | None,
    hints: dict[Source, str],
) -> tuple[list[list[Any]], list[str]]:
    """Mask every cell of each output column whose sources include PII."""
    traced: list[set[Source] | None] = [None for _ in names]
    if sources is not None and len(sources) == len(names):
        traced = sources
    labels: list[str | None] = []
    for src in traced:
        if src is None:
            labels.append(UNCHECKED)
            continue
        found = sorted({hints.get(s, UNCHECKED) for s in src} - {_NONE})
        labels.append(found[0] if found else None)
    masked = [n for n, label in zip(names, labels, strict=True) if label is not None]
    if not masked:
        return rows, []
    out = [
        [v if label is None else f"[pii:{label}]" for v, label in zip(row, labels, strict=True)]
        for row in rows
    ]
    return out, masked
