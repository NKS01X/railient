"""Executable contract for alert delivery. Person 3: run these same scenarios
against your DynamoDB-backed OutboxStore (swap InMemoryOutboxStore)."""
from backend.core.models import MonitorState
from backend.core.outbox import (InMemoryOutboxStore, claim_atomic, dead_letters, due, enqueue,
                                 make_outbox_item, run_worker_once)
from backend.core.state_machine import AlertStateMachine
from tests.helpers import M, T0, fake_eval, trip

SM = AlertStateMachine()


def _item(p=0.9, at=0, **kw):
    r = SM.step(trip(), MonitorState(trip_id="t1"), fake_eval(p, now_min=at, **kw), T0 + at * M)
    return make_outbox_item(r.alert)


def test_two_workers_race_only_one_claims():
    store = InMemoryOutboxStore()
    enqueue(store, _item())
    a_view = due(store.all_candidates(T0), T0)       # both workers read the same due item
    b_view = due(store.all_candidates(T0), T0)
    assert claim_atomic(store, a_view[0], T0) is not None
    assert claim_atomic(store, b_view[0], T0) is None


def test_expired_lease_reclaim_race_only_one_wins():
    store = InMemoryOutboxStore()
    enqueue(store, _item())
    claim_atomic(store, due(store.all_candidates(T0), T0)[0], T0)     # worker crashes after claiming
    later = T0 + 120
    v1, v2 = due(store.all_candidates(later), later), due(store.all_candidates(later), later)
    assert claim_atomic(store, v1[0], later) is not None and claim_atomic(store, v2[0], later) is None


def test_at_least_once_crash_after_send_resends_same_key():
    store = InMemoryOutboxStore()
    enqueue(store, _item())
    sent = []
    mine = claim_atomic(store, due(store.all_candidates(T0), T0)[0], T0)
    sent.append(mine.key)                               # sent, then crashed before mark_sent
    run_worker_once(store, lambda i: sent.append(i.key), T0 + 120)
    assert sent == ["t1#1", "t1#1"]                     # duplicate with the SAME key: consumer dedupes


def test_retry_then_dead_letter_and_alarm():
    # Critical alerts (MISSED) never expire: they retry until the dead letter + alarm.
    store = InMemoryOutboxStore()
    enqueue(store, _item(1.0, terminal="MISSED", leg2_confirmed=True))

    def boom(_):
        raise RuntimeError("SNS throttled")
    t, stats = T0, {}
    for _ in range(20):
        s = run_worker_once(store, boom, t)
        stats = {k: stats.get(k, 0) + v for k, v in s.items()}
        t += 700
    assert stats["dead_letter"] == 1 and len(dead_letters(list(store.items.values()))) == 1


def test_retraction_not_sent_if_cancel_never_delivered():
    store = InMemoryOutboxStore()
    tr = trip(arr_in_min=-10, buffer_min=40)
    r1 = SM.step(tr, MonitorState(trip_id=tr.trip_id), fake_eval(0.02, leg2_cancel="REPORTED", minutes_left=30), T0)
    r2 = SM.step(tr, r1.state, fake_eval(0.02, now_min=5, minutes_left=25), T0 + 5 * M)
    enqueue(store, make_outbox_item(r1.alert))
    enqueue(store, make_outbox_item(r2.alert))          # retraction supersedes the undelivered cancel
    sent = []
    run_worker_once(store, lambda i: sent.append(i.kind), T0 + 6 * M)
    assert sent == []


def test_retraction_sent_after_cancel_was_delivered():
    store = InMemoryOutboxStore()
    tr = trip(arr_in_min=-10, buffer_min=40)
    r1 = SM.step(tr, MonitorState(trip_id=tr.trip_id), fake_eval(0.02, leg2_cancel="REPORTED", minutes_left=30), T0)
    enqueue(store, make_outbox_item(r1.alert))
    sent = []
    run_worker_once(store, lambda i: sent.append(i.kind), T0)
    r2 = SM.step(tr, r1.state, fake_eval(0.02, now_min=5, minutes_left=25), T0 + 5 * M)
    enqueue(store, make_outbox_item(r2.alert))
    run_worker_once(store, lambda i: sent.append(i.kind), T0 + 5 * M)
    assert sent == ["CANCEL_REPORTED", "CANCEL_RETRACTED"]


def test_duplicate_enqueue_is_harmless():
    store = InMemoryOutboxStore()
    it = _item()
    assert enqueue(store, it) and not enqueue(store, it)


def test_failing_non_critical_alert_expires_instead_of_dead_lettering():
    store = InMemoryOutboxStore()
    enqueue(store, _item())                 # ordinary risk warning

    def boom(_):
        raise RuntimeError("SNS throttled")
    t = T0
    for _ in range(20):
        run_worker_once(store, boom, t)
        t += 700
    (only,) = store.items.values()
    assert only.status == "EXPIRED" and not dead_letters([only])


def test_simultaneous_claims_from_real_threads_exactly_one_wins():
    """Eight workers, released at the same instant, all try to claim the same alert."""
    import threading
    for trial in range(25):
        store = InMemoryOutboxStore()
        enqueue(store, _item())
        view = due(store.all_candidates(T0), T0)[0]
        gate, wins = threading.Barrier(8), []

        def worker():
            gate.wait()
            if claim_atomic(store, view, T0) is not None:
                wins.append(1)
        ts = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert len(wins) == 1, f"trial {trial}: {len(wins)} winners"


def test_two_workers_running_full_loop_concurrently_send_once():
    import threading
    store = InMemoryOutboxStore()
    enqueue(store, _item(1.0, terminal="MISSED", leg2_confirmed=True))
    sent, lock, gate = [], threading.Lock(), threading.Barrier(2)

    def send(i):
        with lock:
            sent.append(i.key)

    def worker():
        gate.wait()
        run_worker_once(store, send, T0)
    ts = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sent == ["t1#1"]
