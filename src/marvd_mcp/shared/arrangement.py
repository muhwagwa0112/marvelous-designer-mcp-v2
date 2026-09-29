"""Observed MD2026 arrangement catalog; offsets are retained as native values."""

import math
import re

FIELDS = frozenset(
    {
        'ArrangementIndex',
        'ArrangementName',
        'ArrangementOffsetX',
        'ArrangementOffsetY',
        'ArrangementOffsetZ',
        'ArrangementOrientation',
        'ArrangementType',
    }
)


def arrangement_catalog(raw):
    if type(raw) is not list or len(raw) > 4096:
        raise ValueError('ARRANGEMENT_CATALOG_INVALID')
    result, names = {}, set()
    for row in raw:
        if (
            type(row) is not dict
            or set(row) != FIELDS
            or any(type(v) is not str for v in row.values())
        ):
            raise ValueError('ARRANGEMENT_CATALOG_SCHEMA_CHANGED')
        value = row['ArrangementIndex']
        if re.fullmatch(r'0|[1-9][0-9]*', value) is None or int(value) > 16383:
            raise ValueError('ARRANGEMENT_INDEX_INVALID')
        index, name = int(value), row['ArrangementName']
        if index in result or not name or name in names:
            raise ValueError('ARRANGEMENT_IDENTITY_AMBIGUOUS')
        if row['ArrangementType'] not in {'Flat', 'Curved'}:
            raise ValueError('ARRANGEMENT_TYPE_UNQUALIFIED')
        for field in (
            'ArrangementOffsetX',
            'ArrangementOffsetY',
            'ArrangementOffsetZ',
            'ArrangementOrientation',
        ):
            number = float(row[field])
            if not math.isfinite(number) or abs(number) > 1e9:
                raise ValueError('ARRANGEMENT_VALUE_INVALID')
        result[index] = dict(row)
        names.add(name)
    return result


def select_arrangement(raw, *, index, name):
    if type(index) is not int or type(name) is not str:
        raise ValueError('ARRANGEMENT_SELECTION_INVALID')
    selected = arrangement_catalog(raw).get(index)
    if selected is None or selected['ArrangementName'] != name:
        raise ValueError('ARRANGEMENT_POINT_STALE')
    return selected
