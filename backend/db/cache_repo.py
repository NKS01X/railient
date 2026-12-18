"""Explicit TTL checks with stale-on-error fallback for on-demand metadata."""
import time
from .serializer import encode, decode


class CacheUnavailable(Exception):
    pass


class CacheRepo:
    def __init__(self, table, clock=time.time):
        self.table, self.clock = table, clock

    def read_through(self, pk, sk, ttl, fetch):
        key = {'PK': pk, 'SK': sk}
        old = decode(self.table.get_item(Key=key).get('Item'))
        now = int(self.clock())
        if old and old.get('expires_at', 0) > now:
            return old['value'], 'hit'
        try:
            value = fetch()
            if value is None:
                raise CacheUnavailable('upstream returned no result')
        except Exception as exc:
            if old and 'value' in old:
                return old['value'], 'stale_fallback'
            raise CacheUnavailable('metadata unavailable') from exc
        self.table.put_item(Item=encode({**key, 'value': value, 'expires_at': now + ttl}))
        return value, 'miss_live'
