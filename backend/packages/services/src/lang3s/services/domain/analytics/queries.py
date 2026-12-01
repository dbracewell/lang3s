"""Pure Ibis query builders for analytics. They return expressions and do no I/O."""

from collections.abc import Sequence

import ibis
import ibis.expr.types as ir


def counts(table: ir.Table, group_by: Sequence[str], limit: int) -> ir.Table:
    """Count rows of ``table`` per ``group_by`` group.

    The result has the group columns then ``count``, sorted by ``count`` descending, then by the group columns
    ascending in the given order with nulls last, and holds at most ``limit`` rows.
    """
    columns = list(group_by)
    grouped = table.group_by(columns).aggregate(count=table.count())
    return grouped.order_by([ibis.desc("count"), *(ibis.asc(column, nulls_first=False) for column in columns)]).limit(
        limit
    )
