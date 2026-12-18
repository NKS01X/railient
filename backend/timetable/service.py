"""Read-through timetable cache: corridor pre-loaded, everything else on demand.

    lookup order:  store (DynamoDB)  ->  NTES (on demand)  ->  clear error
                   never data.gov.in (2018 snapshot, old station codes)

Pure logic with two plug-in interfaces, so it is testable without AWS:
  * TimetableStore  - Person 3 implements it on DynamoDB
                      (TRAIN#<no>/META, NEG#<no>, BTW#<src>#<dst>).
  * ScheduleFetcher - Person 1 implements it with ntes-client
                      (schedule(), trains_between(), exceptions()),
                      ~10 s timeout, because POST /trips must answer well
                      inside API Gateway's 29 s.

Rules implemented here:
  * fresh cache hit -> return it (schedule TTL 7 days: timetables change every
    few weeks, not daily);
  * stale hit + NTES down -> return the stale copy, flagged (better than nothing
    for a train we HAD verified);
  * miss + NTES down -> LookupUnavailable("couldn't verify this train, try
    again") - never store guesses;
  * unknown train -> remembered for 30 min (negative cache) so a typo isn't sent
    to NTES ten times;
  * writes are version-stamped: an older copy never overwrites a newer one, and
    nothing is wiped (a refresh can't break trips mid-flight; trips also keep
    their own copy of the times);
  * on-demand trains get ONE TRAIN item (full stop list), never PAIR items;
    off-corridor alternatives use trains_between(), cached for a day;
  * lazy lookups sit behind a feature flag (lazy_enabled).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Protocol

from .schedule import TrainSchedule


class TrainNotFound(LookupError):
    """NTES says this train number doesn't exist / is discontinued."""


class FetchFailed(RuntimeError):
    """Network error, timeout or unexpected NTES answer."""


class LookupUnavailable(RuntimeError):
    """User-facing: we could not verify the train right now."""


class NotInCorridor(LookupError):
    """Lazy lookups are disabled and the train isn't pre-loaded."""


class TimetableStore(Protocol):
    def get_train(self, number: str) -> Optional[TrainSchedule]: ...
    def put_train(self, sched: TrainSchedule) -> bool: ...          # False if an equal/newer version exists
    def get_negative(self, number: str) -> Optional[int]: ...       # epoch until which "not found" holds
    def put_negative(self, number: str, until: int) -> None: ...
    def get_between(self, src: str, dst: str) -> Optional[tuple]: ...  # (fetched_at, [train_no, ...])
    def put_between(self, src: str, dst: str, fetched_at: int, trains: list) -> None: ...


class ScheduleFetcher(Protocol):
    def fetch_schedule(self, number: str) -> TrainSchedule: ...     # raises TrainNotFound / FetchFailed
    def trains_between(self, src: str, dst: str) -> list: ...       # raises FetchFailed


@dataclass
class CacheConfig:
    schedule_ttl_s: int = 7 * 86400
    negative_ttl_s: int = 30 * 60
    between_ttl_s: int = 86400
    lazy_enabled: bool = True


@dataclass
class LookupResult:
    schedule: TrainSchedule
    origin: str            # "cache" | "ntes" | "stale_cache"
    stale: bool = False


class InMemoryStore:
    """Reference implementation (tests, local dev). Mirrors the DynamoDB rules."""

    def __init__(self):
        self.trains: dict = {}
        self.neg: dict = {}
        self.btw: dict = {}

    def get_train(self, number):
        return self.trains.get(number)

    def put_train(self, sched):
        cur = self.trains.get(sched.number)
        if cur is not None and cur.version >= sched.version:
            return False   # DynamoDB: ConditionExpression "attribute_not_exists(version) OR version < :v"
        self.trains[sched.number] = sched
        return True

    def get_negative(self, number):
        return self.neg.get(number)

    def put_negative(self, number, until):
        self.neg[number] = until

    def get_between(self, src, dst):
        return self.btw.get((src, dst))

    def put_between(self, src, dst, fetched_at, trains):
        self.btw[(src, dst)] = (fetched_at, list(trains))


class TimetableService:
    def __init__(self, store: TimetableStore, fetcher: Optional[ScheduleFetcher],
                 cfg: CacheConfig | None = None):
        self.store, self.fetcher, self.cfg = store, fetcher, cfg or CacheConfig()

    def get_train(self, number: str, now: int) -> LookupResult:
        number = str(number).strip()
        if not number.isdigit() or len(number) != 5:
            raise TrainNotFound(f"'{number}' is not a 5-digit train number")
        cached = self.store.get_train(number)
        if cached is not None and now - cached.fetched_at <= self.cfg.schedule_ttl_s:
            return LookupResult(cached, "cache")
        neg = self.store.get_negative(number)
        if cached is None and neg is not None and neg > now:
            raise TrainNotFound(f"Train {number} was not found (checked recently)")
        if not self.cfg.lazy_enabled or self.fetcher is None:
            if cached is not None:
                return LookupResult(cached, "stale_cache", stale=True)
            raise NotInCorridor(f"Train {number} isn't in the pre-loaded corridor")
        try:
            fresh = self.fetcher.fetch_schedule(number)
        except TrainNotFound:
            self.store.put_negative(number, now + self.cfg.negative_ttl_s)
            raise
        except FetchFailed:
            if cached is not None:
                return LookupResult(cached, "stale_cache", stale=True)
            raise LookupUnavailable(f"Couldn't verify train {number} right now; please try again")
        problems = fresh.validate()
        if problems:
            # Bad data must not enter the cache; behave like an unavailable source.
            if cached is not None:
                return LookupResult(cached, "stale_cache", stale=True)
            raise LookupUnavailable(f"Train {number}'s schedule looked inconsistent; please try again")
        fresh.fetched_at = fresh.fetched_at or now
        fresh.version = fresh.version or fresh.fetched_at
        fresh.source = fresh.source if cached is None else cached.source  # corridor trains stay corridor
        self.store.put_train(fresh)
        return LookupResult(fresh, "ntes")

    def trains_between(self, src: str, dst: str, now: int) -> list:
        hit = self.store.get_between(src, dst)
        if hit is not None and now - hit[0] <= self.cfg.between_ttl_s:
            return list(hit[1])
        if self.fetcher is None or not self.cfg.lazy_enabled:
            return list(hit[1]) if hit else []
        try:
            trains = [str(t) for t in self.fetcher.trains_between(src, dst)]
        except FetchFailed:
            return list(hit[1]) if hit else []
        self.store.put_between(src, dst, now, trains)
        return trains


# ====================================================================== refresh + polling plans
@dataclass
class RefreshPlan:
    schedules: list = field(default_factory=list)    # weekly: re-fetch full schedule
    exceptions: list = field(default_factory=list)   # nightly: exceptions() for these trains


def plan_refresh(store_trains: dict, corridor_trains: set, active_trains: set, now: int,
                 schedule_ttl_s: int = 7 * 86400) -> RefreshPlan:
    """Nightly job: exceptions for every corridor train + every train in an
    active trip; full schedules only for those older than the TTL. Lazily
    cached trains nobody uses any more are left to expire (DynamoDB TTL)."""
    plan = RefreshPlan()
    wanted = sorted(set(corridor_trains) | set(active_trains))
    for no in wanted:
        plan.exceptions.append(no)
        s = store_trains.get(no)
        if s is None or now - s.fetched_at > schedule_ttl_s:
            plan.schedules.append(no)
    return plan


def choose_poll_stations(active_interchanges: dict, corridor: set, max_off_corridor: int) -> tuple:
    """Which interchange boards to poll this sweep.

    active_interchanges: {station_code: number_of_active_trips}
    Corridor stations are always polled. Off-corridor stations are polled up to
    max_off_corridor, busiest first. Returns (to_poll, over_cap): trip_api should
    refuse NEW off-corridor trips while over_cap is non-empty.
    """
    on = sorted(c for c in active_interchanges if c in corridor)
    off = sorted((c for c in active_interchanges if c not in corridor),
                 key=lambda c: (-active_interchanges[c], c))
    return on + off[:max_off_corridor], off[max_off_corridor:]
