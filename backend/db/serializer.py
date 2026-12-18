"""Convert Python values at the DynamoDB boundary, not in domain logic."""
from decimal import Decimal
from math import isfinite


def encode(value):
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError('non-finite number')
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in value]
    return value


def decode(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value
