"""Station polling metadata and six-point delay histories scoped to a train run."""
from .serializer import encode, decode


class StateRepo:
    def __init__(self, table):
        self.table = table

    def get(self, pk, sk):
        return decode(self.table.get_item(Key={'PK': pk, 'SK': sk}, ConsistentRead=True).get('Item')) or {}

    def put(self, pk, sk, data):
        self.table.put_item(Item=encode({**data, 'PK': pk, 'SK': sk}))

    def poll(self, station, now, error=None):
        pk = f'STN#{station}'
        old = self.get(pk, 'POLL')
        old['last_attempt_at'] = now
        if error:
            old.update(last_fail_at=now, last_error=str(error)[:300],
                       consecutive_failures=old.get('consecutive_failures', 0)+1)
        else:
            old.update(last_ok_at=now, consecutive_failures=0, last_error=None)
        self.put(pk, 'POLL', old)
        return old

    def observation(self, station, train, date):
        return self.get(f'STN#{station}', f'TRN#{train}#{date}')

    def record(self, station, train, date, observation, far=False):
        pk, sk = (f'TRN#{train}', f'RUN#{date}') if far else (f'STN#{station}', f'TRN#{train}#{date}')
        old = self.get(pk, sk)
        if observation.get('source_error') or observation.get('last_seen_at') is None:
            return old
        stamp = observation['last_seen_at']
        if stamp <= old.get('last_seen_at', -1):
            return old
        history = old.get('history', [])
        if observation.get('delay_min') is not None:
            history = (history + [[stamp, observation['delay_min']]])[-6:]
        new = {**old, **observation, 'history': history}
        self.put(pk, sk, new)
        return new
