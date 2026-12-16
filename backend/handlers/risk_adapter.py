"""Person 2 integration boundary. Never invent a risk probability when absent."""
from importlib import import_module


class RiskNotReady(NotImplementedError):
    pass


def evaluate(trip, observations, metadata, now):
    """Expected Person 2 adapter returns a JSON dict (see docs/integration.md)."""
    try:
        module = import_module('backend.core.risk_engine')
    except ModuleNotFoundError as exc:
        if exc.name != 'backend.core.risk_engine':
            raise
        raise RiskNotReady('Person 2 risk engine is not installed') from exc
    adapter = getattr(module, 'evaluate_trip', None)
    if not callable(adapter):
        raise RiskNotReady('Person 2 evaluate_trip adapter is not wired')
    result = adapter(trip=trip, observations=observations, poll_metadata=metadata, now_epoch=now)
    if not isinstance(result, dict) or result.get('state') not in {
        'SAFE', 'WATCH', 'AT_RISK', 'STALE', 'MISSED', 'CANCELLED'}:
        raise ValueError('risk adapter returned invalid state')
    return result
