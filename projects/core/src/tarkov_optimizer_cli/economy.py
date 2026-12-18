"""Pure, immutable acquisition-cost domain objects and route resolution.

This module deliberately has no persistence or transport dependencies.  Its
inputs are already-normalized Economy records for exactly one game mode.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from itertools import product
from typing import Literal, cast

MAX_RUB = 9_223_372_036_854_775_807
MAX_REQUEST_QUANTITY = 10_000
MAX_BATCH_QUANTITY = 2_147_483_647
DEFAULT_BARTER_DEPTH = 1
BARTER_DEPTHS = range(4)
HARD_MAX_DEPTH = BARTER_DEPTHS.stop - 1
MAX_MIXED_FRONTIER = 512
MAX_ROUTE_CANDIDATES_PER_NODE = 12
MAX_RESOLUTION_NODES = 128
MAX_RESOLUTION_TRANSITIONS = 4_096
MAX_JOINT_STATES = 4_096

type GameMode = Literal["pve", "pvp", "pvps"]
type SourcePolicy = Literal["mixed", "flea", "trader"]
type AvailabilityMode = Literal["player", "ignore_unlocks"]
type RouteKind = Literal["flea", "trader_cash", "barter", "mixed", "unavailable"]

_GAME_MODES = frozenset(("pve", "pvp", "pvps"))
_SOURCE_POLICIES = frozenset(("mixed", "flea", "trader"))
_AVAILABILITY_MODES = frozenset(("player", "ignore_unlocks"))
_ROUTE_KIND_PRIORITY: dict[RouteKind, int] = {
    "trader_cash": 0,
    "flea": 1,
    "barter": 2,
    "mixed": 3,
    "unavailable": 4,
}


def validate_rub(value: object, *, field_name: str = "amount_rub") -> int:
    """Return an exact int64 RUB value, rejecting bool and lossy numbers."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_RUB:
        raise ValueError(f"{field_name} must be an integer from 0 through {MAX_RUB}")
    return value


def validate_request_quantity(value: object) -> int:
    """Validate a public acquisition request quantity."""
    return _validate_positive_int(value, "quantity", MAX_REQUEST_QUANTITY)


def ceil_batches(requested_quantity: object, output_quantity: object) -> int:
    """Return indivisible barter batches required to cover an output request."""
    requested = validate_request_quantity(requested_quantity)
    output = _validate_positive_int(output_quantity, "output_quantity", MAX_BATCH_QUANTITY)
    return (requested + output - 1) // output


@dataclass(frozen=True, slots=True)
class PlayerProfile:
    """Immutable, mode-scoped player availability facts.

    ``None`` and missing trader entries intentionally mean the loosest
    constraint, matching the signed M2 contract.
    """

    mode: GameMode
    level: int | None = None
    trader_levels: tuple[tuple[str, int], ...] = ()
    incomplete_task_ids: frozenset[str] = field(default_factory=frozenset)
    allow_flea: bool | None = None
    edition: str | None = None

    def __post_init__(self) -> None:
        _validate_mode(self.mode)
        if self.level is not None:
            _validate_nonnegative_int(self.level, "profile.level", MAX_BATCH_QUANTITY)
        levels = tuple(sorted(self.trader_levels))
        seen: set[str] = set()
        for trader_id, level in levels:
            _validate_id(trader_id, "profile.trader_id")
            _validate_nonnegative_int(level, "profile.trader_level", MAX_BATCH_QUANTITY)
            if trader_id in seen:
                raise ValueError(f"duplicate trader level for {trader_id!r}")
            seen.add(trader_id)
        tasks = frozenset(self.incomplete_task_ids)
        for task_id in tasks:
            _validate_id(task_id, "profile.incomplete_task_id")
        if self.allow_flea is not None and not isinstance(self.allow_flea, bool):
            raise ValueError("profile.allow_flea must be bool or None")
        if self.edition is not None:
            _validate_id(self.edition, "profile.edition")
        object.__setattr__(self, "trader_levels", levels)
        object.__setattr__(self, "incomplete_task_ids", tasks)

    def trader_level(self, trader_id: str) -> int | None:
        return dict(self.trader_levels).get(trader_id)


@dataclass(frozen=True, slots=True)
class FleaQuote:
    mode: GameMode
    item_id: str
    route_id: str
    unit_price_rub: int | None
    missing_reason: str | None = None
    min_player_level: int | None = None
    no_flea: bool = False
    last_low_price_rub: int | None = None
    avg_24h_price_rub: int | None = None
    offer_count: int | None = None

    def __post_init__(self) -> None:
        _validate_mode(self.mode)
        _validate_id(self.item_id, "flea.item_id")
        _validate_id(self.route_id, "flea.route_id")
        _validate_optional_quote(self.unit_price_rub, self.missing_reason, "flea.unit_price_rub")
        if self.min_player_level is not None:
            _validate_nonnegative_int(self.min_player_level, "flea.min_player_level", MAX_BATCH_QUANTITY)
        if not isinstance(self.no_flea, bool):
            raise ValueError("flea.no_flea must be bool")
        if self.last_low_price_rub is not None:
            _validate_positive_int(self.last_low_price_rub, "flea.last_low_price_rub", MAX_RUB)
        if self.avg_24h_price_rub is not None:
            _validate_positive_int(self.avg_24h_price_rub, "flea.avg_24h_price_rub", MAX_RUB)
        if self.offer_count is not None:
            _validate_nonnegative_int(self.offer_count, "flea.offer_count", MAX_BATCH_QUANTITY)


@dataclass(frozen=True, slots=True)
class TraderCashOffer:
    mode: GameMode
    item_id: str
    route_id: str
    trader_id: str
    unit_price_rub: int | None
    missing_reason: str | None = None
    required_trader_level: int | None = None
    task_unlock_id: str | None = None
    allowed_editions: tuple[str, ...] = ()
    buy_limit: int | None = None

    def __post_init__(self) -> None:
        _validate_mode(self.mode)
        _validate_id(self.item_id, "trader.item_id")
        _validate_id(self.route_id, "trader.route_id")
        _validate_id(self.trader_id, "trader.trader_id")
        _validate_optional_quote(self.unit_price_rub, self.missing_reason, "trader.unit_price_rub")
        if self.required_trader_level is not None:
            _validate_nonnegative_int(
                self.required_trader_level,
                "trader.required_trader_level",
                MAX_BATCH_QUANTITY,
            )
        if self.task_unlock_id is not None:
            _validate_id(self.task_unlock_id, "trader.task_unlock_id")
        editions = tuple(sorted(self.allowed_editions))
        for edition in editions:
            _validate_id(edition, "trader.allowed_edition")
        if len(editions) != len(set(editions)):
            raise ValueError("trader.allowed_editions must not contain duplicates")
        if self.buy_limit is not None:
            _validate_nonnegative_int(self.buy_limit, "trader.buy_limit", MAX_BATCH_QUANTITY)
        object.__setattr__(self, "allowed_editions", editions)


@dataclass(frozen=True, slots=True)
class BarterRequirement:
    item_id: str
    quantity: int

    def __post_init__(self) -> None:
        _validate_id(self.item_id, "barter_requirement.item_id")
        _validate_positive_int(self.quantity, "barter_requirement.quantity", MAX_BATCH_QUANTITY)


@dataclass(frozen=True, slots=True)
class BarterOffer:
    mode: GameMode
    output_item_id: str
    route_id: str
    trader_id: str
    output_quantity: int
    requirements: tuple[BarterRequirement, ...]
    required_trader_level: int | None = None
    task_unlock_id: str | None = None
    allowed_editions: tuple[str, ...] = ()
    buy_limit: int | None = None

    def __post_init__(self) -> None:
        _validate_mode(self.mode)
        _validate_id(self.output_item_id, "barter.output_item_id")
        _validate_id(self.route_id, "barter.route_id")
        _validate_id(self.trader_id, "barter.trader_id")
        _validate_positive_int(self.output_quantity, "barter.output_quantity", MAX_BATCH_QUANTITY)
        requirements = tuple(self.requirements)
        if not requirements:
            raise ValueError("barter.requirements must not be empty")
        editions = tuple(sorted(self.allowed_editions))
        for edition in editions:
            _validate_id(edition, "barter.allowed_edition")
        if len(editions) != len(set(editions)):
            raise ValueError("barter.allowed_editions must not contain duplicates")
        if self.required_trader_level is not None:
            _validate_nonnegative_int(
                self.required_trader_level,
                "barter.required_trader_level",
                MAX_BATCH_QUANTITY,
            )
        if self.task_unlock_id is not None:
            _validate_id(self.task_unlock_id, "barter.task_unlock_id")
        if self.buy_limit is not None:
            _validate_nonnegative_int(self.buy_limit, "barter.buy_limit", MAX_BATCH_QUANTITY)
        object.__setattr__(self, "requirements", requirements)
        object.__setattr__(self, "allowed_editions", editions)


@dataclass(frozen=True, slots=True)
class RouteCandidate:
    """A frozen route projection; missing cost is represented only by ``None``."""

    kind: RouteKind
    route_id: str
    output_item_id: str
    requested_count: int
    output_count: int
    transaction_count: int
    produced_count: int
    surplus_count: int
    cost_rub: int | None
    complete: bool
    available: bool
    missing_reasons: tuple[str, ...] = ()
    capacity_usage: tuple[tuple[str, int], ...] = ()
    inputs: tuple[RouteCandidate, ...] = ()
    cycle_path: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in _ROUTE_KIND_PRIORITY:
            raise ValueError(f"unknown route kind: {self.kind!r}")
        _validate_id(self.route_id, "candidate.route_id")
        _validate_id(self.output_item_id, "candidate.output_item_id")
        _validate_positive_int(self.requested_count, "candidate.requested_count", MAX_BATCH_QUANTITY)
        _validate_positive_int(self.output_count, "candidate.output_count", MAX_BATCH_QUANTITY)
        _validate_positive_int(self.transaction_count, "candidate.transaction_count", MAX_BATCH_QUANTITY)
        _validate_positive_int(self.produced_count, "candidate.produced_count", MAX_BATCH_QUANTITY)
        _validate_nonnegative_int(self.surplus_count, "candidate.surplus_count", MAX_BATCH_QUANTITY)
        if self.cost_rub is not None:
            validate_rub(self.cost_rub, field_name="candidate.cost_rub")
        if not isinstance(self.complete, bool) or not isinstance(self.available, bool):
            raise ValueError("candidate.complete and candidate.available must be bool")
        reasons = tuple(sorted(set(self.missing_reasons)))
        for reason in reasons:
            _validate_id(reason, "candidate.missing_reason")
        usage = tuple(sorted(self.capacity_usage))
        seen: set[str] = set()
        for capacity_id, amount in usage:
            _validate_id(capacity_id, "candidate.capacity_id")
            _validate_nonnegative_int(amount, "candidate.capacity_usage", MAX_BATCH_QUANTITY)
            if capacity_id in seen:
                raise ValueError(f"duplicate capacity usage for {capacity_id!r}")
            seen.add(capacity_id)
        inputs = tuple(self.inputs)
        cycle_path = tuple(self.cycle_path)
        for item_id in cycle_path:
            _validate_id(item_id, "candidate.cycle_path")
        if self.complete != (self.cost_rub is not None):
            raise ValueError("complete routes require cost_rub; incomplete routes require cost_rub=None")
        object.__setattr__(self, "missing_reasons", reasons)
        object.__setattr__(self, "capacity_usage", usage)
        object.__setattr__(self, "inputs", inputs)
        object.__setattr__(self, "cycle_path", cycle_path)

    @property
    def route_type(self) -> Literal["flea", "trader", "barter", "mixed", "unavailable"]:
        return "trader" if self.kind == "trader_cash" else self.kind

    @property
    def eligible_for_minimum(self) -> bool:
        return self.complete and self.available

    @property
    def stable_key(self) -> tuple[object, ...]:
        return (
            self.route_id,
            tuple(child.stable_key for child in self.inputs),
        )


@dataclass(frozen=True, slots=True)
class RouteSelection:
    best: RouteCandidate
    alternatives: tuple[RouteCandidate, ...]
    diagnostics: tuple[RouteCandidate, ...]
    optimality: Literal["proven", "not_proven"] = "proven"


@dataclass(frozen=True, slots=True)
class JointRouteSelection:
    """One capacity-feasible route choice for every requested item."""

    routes: tuple[RouteCandidate, ...]
    cost_rub: int | None
    capacity_usage: tuple[tuple[str, int], ...]
    missing_items: tuple[tuple[str, tuple[str, ...]], ...]
    optimality: Literal["proven", "not_proven"] = "proven"

    @property
    def complete(self) -> bool:
        return self.cost_rub is not None and not self.missing_items


@dataclass(frozen=True, slots=True)
class _JointState:
    cost_rub: int
    capacity_usage: tuple[tuple[str, int], ...]
    routes: tuple[RouteCandidate, ...]


@dataclass(frozen=True, slots=True)
class EconomyGraph:
    """An immutable, mode-isolated acquisition graph."""

    mode: GameMode
    flea_quotes: tuple[FleaQuote, ...] = ()
    trader_cash_offers: tuple[TraderCashOffer, ...] = ()
    barters: tuple[BarterOffer, ...] = ()
    disabled_item_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _validate_mode(self.mode)
        flea = tuple(sorted(self.flea_quotes, key=lambda quote: quote.route_id))
        traders = tuple(sorted(self.trader_cash_offers, key=lambda offer: offer.route_id))
        barters = tuple(sorted(self.barters, key=lambda offer: offer.route_id))
        records: tuple[FleaQuote | TraderCashOffer | BarterOffer, ...] = flea + traders + barters
        for record in records:
            if record.mode != self.mode:
                raise ValueError(f"cross-mode record {record.route_id!r} cannot enter {self.mode!r} graph")
        route_ids = [record.route_id for record in records]
        if len(route_ids) != len(set(route_ids)):
            raise ValueError("route_id must be unique within an Economy graph")
        disabled = frozenset(self.disabled_item_ids)
        for item_id in disabled:
            _validate_id(item_id, "disabled_item_id")
        object.__setattr__(self, "flea_quotes", flea)
        object.__setattr__(self, "trader_cash_offers", traders)
        object.__setattr__(self, "barters", barters)
        object.__setattr__(self, "disabled_item_ids", disabled)


@dataclass(frozen=True, slots=True)
class _Resolved:
    frontier: tuple[RouteCandidate, ...]
    diagnostics: tuple[RouteCandidate, ...]


@dataclass(frozen=True, slots=True)
class _MixedSource:
    record: FleaQuote | TraderCashOffer | BarterOffer
    max_output: int
    lot_size: int
    unit_cost_numerator: int
    unit_cost_denominator: int


@dataclass(frozen=True, slots=True)
class _MixedState:
    produced: int
    cost_rub: int
    capacity_usage: tuple[tuple[str, int], ...]
    inputs: tuple[RouteCandidate, ...]


@dataclass(slots=True)
class _ResolutionBudget:
    nodes: int = 0
    transitions: int = 0
    truncated: bool = False


def direct_unit_prices(graph: EconomyGraph) -> dict[str, int]:
    """Raw per-piece purchase quotes, independent of barter costs and pricing modes."""
    prices: dict[str, int] = {}
    for quote in graph.flea_quotes:
        low = quote.last_low_price_rub
        if low is not None and not quote.no_flea:
            prices[quote.item_id] = min(prices.get(quote.item_id, low), low)
    for offer in graph.trader_cash_offers:
        cash = offer.unit_price_rub
        if cash is not None:
            prices[offer.item_id] = min(prices.get(offer.item_id, cash), cash)
    return prices


def resolve_acquisition(
    graph: EconomyGraph,
    item_id: str,
    quantity: object,
    *,
    source_policy: SourcePolicy = "mixed",
    availability_mode: AvailabilityMode = "player",
    player_profile: PlayerProfile | None = None,
    max_depth: int = DEFAULT_BARTER_DEPTH,
    max_alternatives: int = 8,
) -> RouteSelection:
    """Resolve recursive routes without mutating the graph or player profile."""
    _validate_id(item_id, "item_id")
    requested = validate_request_quantity(quantity)
    if source_policy not in _SOURCE_POLICIES:
        raise ValueError(f"unknown source_policy: {source_policy!r}")
    if availability_mode not in _AVAILABILITY_MODES:
        raise ValueError(f"unknown availability_mode: {availability_mode!r}")
    _validate_nonnegative_int(max_depth, "max_depth", HARD_MAX_DEPTH)
    _validate_positive_int(max_alternatives, "max_alternatives", MAX_BATCH_QUANTITY)
    if player_profile is not None and player_profile.mode != graph.mode:
        raise ValueError("player profile mode must match Economy graph mode")

    limits = _capacity_limits(graph)
    budget = _ResolutionBudget()
    memo: dict[tuple[object, ...], _Resolved] = {}
    resolved = _resolve(
        graph,
        item_id,
        requested,
        source_policy=source_policy,
        availability_mode=availability_mode,
        profile=player_profile,
        max_depth=max_depth,
        current_depth=0,
        stack=(),
        limits=limits,
        budget=budget,
        memo=memo,
    )
    all_candidates = resolved.frontier + resolved.diagnostics
    selection = select_routes(
        all_candidates,
        item_id=item_id,
        quantity=requested,
        max_alternatives=max_alternatives,
    )
    if not budget.truncated:
        return selection
    best = selection.best
    if not best.eligible_for_minimum:
        best = replace(best, missing_reasons=(*best.missing_reasons, "search_limit_reached"))
    return replace(selection, best=best, optimality="not_proven")


def resolve_joint_acquisition(
    graph: EconomyGraph,
    requirements: tuple[tuple[str, int], ...],
    *,
    source_policy: SourcePolicy = "mixed",
    availability_mode: AvailabilityMode = "player",
    player_profile: PlayerProfile | None = None,
    max_depth: int = DEFAULT_BARTER_DEPTH,
) -> JointRouteSelection:
    """Resolve a whole request while sharing every static route capacity.

    Per-item route frontiers remain independent immutable evidence, but the
    selected routes are combined in one Pareto dynamic program.  A truncated
    item frontier or joint state frontier can yield evidence, never a false
    ``optimality=proven`` claim.
    """
    canonical = tuple(sorted(requirements))
    if not canonical:
        return JointRouteSelection((), 0, (), ())
    if len({item_id for item_id, _quantity in canonical}) != len(canonical):
        raise ValueError("joint requirements must have unique item IDs")
    for item_id, quantity in canonical:
        _validate_id(item_id, "joint.item_id")
        validate_request_quantity(quantity)

    limits = _capacity_limits(graph)
    selections: list[tuple[str, tuple[RouteCandidate, ...]]] = []
    missing: list[tuple[str, tuple[str, ...]]] = []
    optimality: Literal["proven", "not_proven"] = "proven"
    for item_id, quantity in canonical:
        selection = resolve_acquisition(
            graph,
            item_id,
            quantity,
            source_policy=source_policy,
            availability_mode=availability_mode,
            player_profile=player_profile,
            max_depth=max_depth,
            max_alternatives=MAX_ROUTE_CANDIDATES_PER_NODE,
        )
        if selection.optimality == "not_proven":
            optimality = "not_proven"
        routes = tuple(
            candidate
            for candidate in (selection.best, *selection.alternatives)
            if candidate.eligible_for_minimum and candidate.cost_rub is not None
        )
        if not routes:
            missing.append((item_id, selection.best.missing_reasons or ("route_unavailable",)))
        else:
            selections.append((item_id, routes))
    if missing:
        return JointRouteSelection((), None, (), tuple(missing), optimality)

    states: tuple[_JointState, ...] = (_JointState(0, (), ()),)
    for item_id, routes in selections:
        expanded: list[_JointState] = []
        for state in states:
            for route in routes:
                usage = dict(state.capacity_usage)
                for capacity_id, amount in route.capacity_usage:
                    usage[capacity_id] = _checked_count_sum(usage.get(capacity_id, 0), amount)
                if _over_capacity(usage, limits):
                    continue
                expanded.append(
                    _JointState(
                        _checked_sum((state.cost_rub, cast(int, route.cost_rub))),
                        tuple(sorted(usage.items())),
                        (*state.routes, route),
                    )
                )
        states = _prune_joint_states(tuple(expanded))
        if not states:
            return JointRouteSelection(
                (),
                None,
                (),
                ((item_id, ("shared_limit_exceeded",)),),
                optimality,
            )
        if len(states) > MAX_JOINT_STATES:
            states = states[:MAX_JOINT_STATES]
            optimality = "not_proven"
    best = min(states, key=_joint_state_sort_key)
    return JointRouteSelection(best.routes, best.cost_rub, best.capacity_usage, (), optimality)


def _prune_joint_states(states: tuple[_JointState, ...]) -> tuple[_JointState, ...]:
    kept: list[_JointState] = []
    for state in sorted(states, key=_joint_state_sort_key):
        if any(_joint_state_dominates(existing, state) for existing in kept):
            continue
        kept = [existing for existing in kept if not _joint_state_dominates(state, existing)]
        kept.append(state)
    return tuple(sorted(kept, key=_joint_state_sort_key))


def _joint_state_dominates(left: _JointState, right: _JointState) -> bool:
    left_usage = dict(left.capacity_usage)
    right_usage = dict(right.capacity_usage)
    capacity_ids = left_usage.keys() | right_usage.keys()
    not_worse = left.cost_rub <= right.cost_rub and all(
        left_usage.get(capacity_id, 0) <= right_usage.get(capacity_id, 0) for capacity_id in capacity_ids
    )
    strictly_better = left.cost_rub < right.cost_rub or any(
        left_usage.get(capacity_id, 0) < right_usage.get(capacity_id, 0) for capacity_id in capacity_ids
    )
    return not_worse and strictly_better


def _joint_state_sort_key(state: _JointState) -> tuple[object, ...]:
    return (
        state.cost_rub,
        state.capacity_usage,
        tuple(route.stable_key for route in state.routes),
    )


def select_routes(
    candidates: tuple[RouteCandidate, ...],
    *,
    item_id: str | None = None,
    quantity: int | None = None,
    max_alternatives: int = 8,
) -> RouteSelection:
    """Select deterministically from complete and available route candidates."""
    _validate_positive_int(max_alternatives, "max_alternatives", MAX_BATCH_QUANTITY)
    ordered = tuple(sorted(candidates, key=_route_sort_key))
    eligible = tuple(candidate for candidate in ordered if candidate.eligible_for_minimum)
    diagnostics = tuple(candidate for candidate in ordered if not candidate.eligible_for_minimum)
    if eligible:
        best = eligible[0]
        alternatives = eligible[1 : max_alternatives + 1]
    else:
        if item_id is None or quantity is None:
            if not ordered:
                raise ValueError("item_id and quantity are required when candidates are empty")
            item_id = ordered[0].output_item_id
            quantity = ordered[0].requested_count
        cycle_path = next((candidate.cycle_path for candidate in diagnostics if candidate.cycle_path), ())
        best = _unavailable(
            item_id,
            quantity,
            _diagnostic_reasons(diagnostics),
            cycle_path=cycle_path,
        )
        alternatives = ()
    return RouteSelection(best=best, alternatives=alternatives, diagnostics=diagnostics)


def _resolve(
    graph: EconomyGraph,
    item_id: str,
    quantity: int,
    *,
    source_policy: SourcePolicy,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
    max_depth: int,
    current_depth: int,
    stack: tuple[str, ...],
    limits: dict[str, int],
    budget: _ResolutionBudget,
    memo: dict[tuple[object, ...], _Resolved],
) -> _Resolved:
    if item_id in graph.disabled_item_ids:
        disabled = _unavailable(item_id, quantity, ("globally_disabled",))
        return _Resolved((), (disabled,))
    if item_id in stack:
        cycle_start = stack.index(item_id)
        path = (*stack[cycle_start:], item_id)
        cycle = _unavailable(item_id, quantity, ("cycle_detected",), cycle_path=path)
        return _Resolved((), (cycle,))

    cache_key = (
        item_id,
        quantity,
        source_policy,
        availability_mode,
        profile,
        max_depth,
        current_depth,
        stack,
    )
    cached = memo.get(cache_key)
    if cached is not None:
        return cached
    budget.nodes += 1
    if budget.nodes > MAX_RESOLUTION_NODES:
        budget.truncated = True
        limited = _Resolved((), (_unavailable(item_id, quantity, ("search_limit_reached",)),))
        memo[cache_key] = limited
        return limited

    current_stack = (*stack, item_id)
    candidates: list[RouteCandidate] = []
    if source_policy in ("mixed", "flea"):
        for quote in graph.flea_quotes:
            if quote.item_id == item_id:
                candidates.append(_flea_candidate(quote, quantity, availability_mode, profile))
    if source_policy in ("mixed", "trader"):
        for offer in graph.trader_cash_offers:
            if offer.item_id == item_id:
                candidates.append(_trader_candidate(offer, quantity, availability_mode, profile))
        for barter in graph.barters:
            if barter.output_item_id != item_id:
                continue
            if current_depth >= max_depth:
                candidates.append(
                    _incomplete_barter(
                        barter,
                        quantity,
                        ("depth_limit_reached",),
                    )
                )
            else:
                candidates.extend(
                    _barter_candidates(
                        graph,
                        barter,
                        quantity,
                        source_policy=source_policy,
                        availability_mode=availability_mode,
                        profile=profile,
                        max_depth=max_depth,
                        current_depth=current_depth,
                        stack=current_stack,
                        limits=limits,
                        budget=budget,
                        memo=memo,
                    )
                )
    if source_policy == "mixed":
        candidates.extend(
            _mixed_source_candidates(
                graph,
                item_id,
                quantity,
                availability_mode=availability_mode,
                profile=profile,
                max_depth=max_depth,
                current_depth=current_depth,
                stack=current_stack,
                limits=limits,
                budget=budget,
                memo=memo,
            )
        )

    if not candidates:
        missing = _unavailable(item_id, quantity, ("route_unavailable",))
        result = _Resolved((), (missing,))
        memo[cache_key] = result
        return result
    eligible = tuple(candidate for candidate in candidates if candidate.eligible_for_minimum)
    if len(eligible) > MAX_ROUTE_CANDIDATES_PER_NODE:
        budget.truncated = True
    frontier = _prune_frontier(eligible)[:MAX_ROUTE_CANDIDATES_PER_NODE]
    diagnostics = tuple(candidate for candidate in candidates if not candidate.eligible_for_minimum)
    result = _Resolved(frontier, diagnostics)
    memo[cache_key] = result
    return result


def _flea_candidate(
    quote: FleaQuote,
    quantity: int,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
) -> RouteCandidate:
    reasons: list[str] = []
    if quote.unit_price_rub is None:
        reasons.append(quote.missing_reason or "quote_unavailable")
    if quote.no_flea:
        reasons.append("no_flea")
    if availability_mode == "player" and profile is not None:
        if profile.allow_flea is False:
            reasons.append("flea_disabled")
        if profile.level is not None and quote.min_player_level is not None and profile.level < quote.min_player_level:
            reasons.append("flea_level_locked")
    complete = quote.unit_price_rub is not None
    cost = _checked_mul(quote.unit_price_rub, quantity) if quote.unit_price_rub is not None else None
    available = not any(reason in {"no_flea", "flea_disabled", "flea_level_locked"} for reason in reasons)
    return RouteCandidate(
        kind="flea",
        route_id=quote.route_id,
        output_item_id=quote.item_id,
        requested_count=quantity,
        output_count=1,
        transaction_count=quantity,
        produced_count=quantity,
        surplus_count=0,
        cost_rub=cost,
        complete=complete,
        available=available,
        missing_reasons=tuple(reasons),
    )


def _trader_candidate(
    offer: TraderCashOffer,
    quantity: int,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
) -> RouteCandidate:
    reasons = list(_unlock_reasons(offer, availability_mode, profile))
    if offer.unit_price_rub is None:
        reasons.append(offer.missing_reason or "quote_unavailable")
    if offer.buy_limit is not None and quantity > offer.buy_limit:
        reasons.append("capacity_insufficient")
    complete = offer.unit_price_rub is not None
    cost = _checked_mul(offer.unit_price_rub, quantity) if offer.unit_price_rub is not None else None
    available = not any(
        reason in {"trader_level_locked", "task_locked", "edition_locked", "capacity_insufficient"}
        for reason in reasons
    )
    usage = ((offer.route_id, quantity),) if offer.buy_limit is not None else ()
    return RouteCandidate(
        kind="trader_cash",
        route_id=offer.route_id,
        output_item_id=offer.item_id,
        requested_count=quantity,
        output_count=1,
        transaction_count=quantity,
        produced_count=quantity,
        surplus_count=0,
        cost_rub=cost,
        complete=complete,
        available=available,
        missing_reasons=tuple(reasons),
        capacity_usage=usage,
    )


def _mixed_source_candidates(
    graph: EconomyGraph,
    item_id: str,
    quantity: int,
    *,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
    max_depth: int,
    current_depth: int,
    stack: tuple[str, ...],
    limits: dict[str, int],
    budget: _ResolutionBudget,
    memo: dict[tuple[object, ...], _Resolved],
) -> tuple[RouteCandidate, ...]:
    """Combine independent sources without allocating one state per requested unit.

    Each source contributes at most one capacity segment.  After adding a
    segment, dominated states are discarded and the deterministic frontier is
    capped.  Quantities therefore affect arithmetic, not the number of DP
    slots, while each buy limit remains a single shared capacity.
    """
    sources = _mixed_sources(
        graph,
        item_id,
        quantity,
        availability_mode=availability_mode,
        profile=profile,
        max_depth=max_depth,
        current_depth=current_depth,
        stack=stack,
        limits=limits,
        budget=budget,
        memo=memo,
    )
    states: tuple[_MixedState, ...] = (_MixedState(0, 0, (), ()),)
    for source in sources:
        expanded = list(states)
        for state in states:
            remaining = quantity - state.produced
            if remaining <= 0:
                continue
            requested = min(remaining, source.max_output)
            for candidate in _mixed_source_allocations(
                graph,
                source,
                requested,
                availability_mode=availability_mode,
                profile=profile,
                max_depth=max_depth,
                current_depth=current_depth,
                stack=stack,
                limits=limits,
                budget=budget,
                memo=memo,
            ):
                budget.transitions += 1
                if budget.transitions > MAX_RESOLUTION_TRANSITIONS:
                    budget.truncated = True
                    break
                if not candidate.eligible_for_minimum or candidate.cost_rub is None:
                    continue
                usage = _sum_capacity_usage((*state.inputs, candidate))
                if _over_capacity(usage, limits):
                    continue
                expanded.append(
                    _MixedState(
                        produced=min(quantity, _checked_count_sum(state.produced, candidate.produced_count)),
                        cost_rub=_checked_sum((state.cost_rub, candidate.cost_rub)),
                        capacity_usage=tuple(usage.items()),
                        inputs=(*state.inputs, candidate),
                    )
                )
        states = _prune_mixed_states(tuple(expanded), budget)

    results: list[RouteCandidate] = []
    for state in states:
        if state.produced < quantity or len(state.inputs) < 2:
            continue
        route_ids = "+".join(candidate.route_id for candidate in state.inputs)
        produced = sum(candidate.produced_count for candidate in state.inputs)
        results.append(
            RouteCandidate(
                kind="mixed",
                route_id=f"mixed:{route_ids}",
                output_item_id=item_id,
                requested_count=quantity,
                output_count=1,
                transaction_count=sum(candidate.transaction_count for candidate in state.inputs),
                produced_count=produced,
                surplus_count=produced - quantity,
                cost_rub=state.cost_rub,
                complete=True,
                available=True,
                capacity_usage=state.capacity_usage,
                inputs=state.inputs,
            )
        )
    return _prune_frontier(tuple(results))


def _mixed_sources(
    graph: EconomyGraph,
    item_id: str,
    quantity: int,
    *,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
    max_depth: int,
    current_depth: int,
    stack: tuple[str, ...],
    limits: dict[str, int],
    budget: _ResolutionBudget,
    memo: dict[tuple[object, ...], _Resolved],
) -> tuple[_MixedSource, ...]:
    sources: list[_MixedSource] = []
    for offer in graph.trader_cash_offers:
        if offer.item_id != item_id or offer.unit_price_rub is None:
            continue
        probe = _trader_candidate(offer, 1, availability_mode, profile)
        if probe.eligible_for_minimum and (offer.buy_limit is None or offer.buy_limit > 0):
            sources.append(_MixedSource(offer, min(quantity, offer.buy_limit or quantity), 1, offer.unit_price_rub, 1))
    for quote in graph.flea_quotes:
        if quote.item_id != item_id or quote.unit_price_rub is None:
            continue
        probe = _flea_candidate(quote, 1, availability_mode, profile)
        if probe.eligible_for_minimum:
            sources.append(_MixedSource(quote, quantity, 1, quote.unit_price_rub, 1))
    if current_depth < max_depth:
        for barter in graph.barters:
            if barter.output_item_id != item_id or barter.buy_limit == 0:
                continue
            probe_candidates = _barter_candidates(
                graph,
                barter,
                barter.output_quantity,
                source_policy="mixed",
                availability_mode=availability_mode,
                profile=profile,
                max_depth=max_depth,
                current_depth=current_depth,
                stack=stack,
                limits=limits,
                budget=budget,
                memo=memo,
            )
            barter_probe = next((candidate for candidate in probe_candidates if candidate.eligible_for_minimum), None)
            if barter_probe is not None and barter_probe.cost_rub is not None:
                max_batches = barter.buy_limit or ceil_batches(quantity, barter.output_quantity)
                max_output = min(quantity, _checked_count_mul(max_batches, barter.output_quantity))
                sources.append(
                    _MixedSource(
                        barter,
                        max_output,
                        barter.output_quantity,
                        barter_probe.cost_rub,
                        barter_probe.produced_count,
                    )
                )
    return tuple(sorted(sources, key=_mixed_source_sort_key))


def _mixed_source_sort_key(source: _MixedSource) -> tuple[object, ...]:
    record = source.record
    route_id = record.route_id
    bounded = source.max_output < MAX_REQUEST_QUANTITY
    return (
        source.unit_cost_numerator * MAX_BATCH_QUANTITY // source.unit_cost_denominator,
        0 if bounded else 1,
        route_id,
    )


def _mixed_source_allocations(
    graph: EconomyGraph,
    source: _MixedSource,
    requested: int,
    *,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
    max_depth: int,
    current_depth: int,
    stack: tuple[str, ...],
    limits: dict[str, int],
    budget: _ResolutionBudget,
    memo: dict[tuple[object, ...], _Resolved],
) -> tuple[RouteCandidate, ...]:
    record = source.record
    if isinstance(record, TraderCashOffer):
        return (_trader_candidate(record, requested, availability_mode, profile),)
    if isinstance(record, FleaQuote):
        return (_flea_candidate(record, requested, availability_mode, profile),)
    max_batches = ceil_batches(requested, record.output_quantity)
    remaining_node_budget = max(1, MAX_RESOLUTION_NODES - budget.nodes)
    enumeration_cap = min(MAX_MIXED_FRONTIER, remaining_node_budget)
    batch_counts = list(range(1, min(max_batches, enumeration_cap) + 1))
    if max_batches > enumeration_cap:
        budget.truncated = True
        batch_counts.append(max_batches)
    candidates: list[RouteCandidate] = []
    for batches in batch_counts:
        candidates.extend(
            _barter_candidates(
                graph,
                record,
                _checked_count_mul(batches, record.output_quantity),
                source_policy="mixed",
                availability_mode=availability_mode,
                profile=profile,
                max_depth=max_depth,
                current_depth=current_depth,
                stack=stack,
                limits=limits,
                budget=budget,
                memo=memo,
            )
        )
    return tuple(candidates)


def _prune_mixed_states(states: tuple[_MixedState, ...], budget: _ResolutionBudget) -> tuple[_MixedState, ...]:
    ordered = sorted(states, key=_mixed_state_sort_key)
    kept: list[_MixedState] = []
    for state in ordered:
        if any(_mixed_state_dominates(existing, state) for existing in kept):
            continue
        kept = [existing for existing in kept if not _mixed_state_dominates(state, existing)]
        kept.append(state)
    if len(kept) > MAX_MIXED_FRONTIER:
        budget.truncated = True
    return tuple(sorted(kept, key=_mixed_state_sort_key)[:MAX_MIXED_FRONTIER])


def _mixed_state_dominates(left: _MixedState, right: _MixedState) -> bool:
    left_usage = dict(left.capacity_usage)
    right_usage = dict(right.capacity_usage)
    capacity_ids = left_usage.keys() | right_usage.keys()
    not_worse = (
        left.produced >= right.produced
        and left.cost_rub <= right.cost_rub
        and all(left_usage.get(key, 0) <= right_usage.get(key, 0) for key in capacity_ids)
    )
    strictly_better = (
        left.produced > right.produced
        or left.cost_rub < right.cost_rub
        or any(left_usage.get(key, 0) < right_usage.get(key, 0) for key in capacity_ids)
    )
    return not_worse and strictly_better


def _mixed_state_sort_key(state: _MixedState) -> tuple[object, ...]:
    return (
        -state.produced,
        state.cost_rub,
        len(state.inputs),
        tuple(candidate.route_id for candidate in state.inputs),
        state.capacity_usage,
    )


def _barter_candidates(
    graph: EconomyGraph,
    barter: BarterOffer,
    quantity: int,
    *,
    source_policy: SourcePolicy,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
    max_depth: int,
    current_depth: int,
    stack: tuple[str, ...],
    limits: dict[str, int],
    budget: _ResolutionBudget,
    memo: dict[tuple[object, ...], _Resolved],
) -> tuple[RouteCandidate, ...]:
    batches = ceil_batches(quantity, barter.output_quantity)
    unlock_reasons = _unlock_reasons(barter, availability_mode, profile)
    if barter.buy_limit is not None and batches > barter.buy_limit:
        unlock_reasons += ("capacity_insufficient",)

    requirements = _merged_requirements(barter.requirements, batches)
    child_results = [
        _resolve(
            graph,
            requirement.item_id,
            requirement.quantity,
            source_policy=source_policy,
            availability_mode=availability_mode,
            profile=profile,
            max_depth=max_depth,
            current_depth=current_depth + 1,
            stack=stack,
            limits=limits,
            budget=budget,
            memo=memo,
        )
        for requirement in requirements
    ]
    if unlock_reasons or any(not result.frontier for result in child_results):
        diagnostic_reasons = set(unlock_reasons)
        cycle_path: tuple[str, ...] = ()
        inputs: list[RouteCandidate] = []
        for result in child_results:
            if result.frontier:
                inputs.append(result.frontier[0])
            elif result.diagnostics:
                diagnostic = result.diagnostics[0]
                inputs.append(diagnostic)
                diagnostic_reasons.update(diagnostic.missing_reasons)
                cycle_path = cycle_path or diagnostic.cycle_path
        if not diagnostic_reasons:
            diagnostic_reasons.add("missing_input_price")
        return (
            _incomplete_barter(
                barter,
                quantity,
                tuple(diagnostic_reasons),
                inputs=tuple(inputs),
                cycle_path=cycle_path,
            ),
        )

    candidates: list[RouteCandidate] = []
    over_limit_candidates: list[RouteCandidate] = []
    for child_plans in product(*(result.frontier for result in child_results)):
        budget.transitions += 1
        if budget.transitions > MAX_RESOLUTION_TRANSITIONS:
            budget.truncated = True
            break
        usage = _sum_capacity_usage(child_plans)
        if barter.buy_limit is not None:
            usage[barter.route_id] = usage.get(barter.route_id, 0) + batches
        cost = _checked_sum(tuple(child.cost_rub for child in child_plans if child.cost_rub is not None))
        limit_reasons: tuple[str, ...] = ()
        available = True
        if _over_capacity(usage, limits):
            limit_reasons = ("shared_limit_exceeded",)
            available = False
        candidate = RouteCandidate(
            kind="barter",
            route_id=barter.route_id,
            output_item_id=barter.output_item_id,
            requested_count=quantity,
            output_count=barter.output_quantity,
            transaction_count=batches,
            produced_count=_checked_count_mul(batches, barter.output_quantity),
            surplus_count=_checked_count_mul(batches, barter.output_quantity) - quantity,
            cost_rub=cost,
            complete=True,
            available=available,
            missing_reasons=limit_reasons,
            capacity_usage=tuple(usage.items()),
            inputs=child_plans,
        )
        (candidates if available else over_limit_candidates).append(candidate)
    if candidates:
        return _prune_frontier(tuple(candidates)) + tuple(sorted(over_limit_candidates, key=_route_sort_key)[:1])
    if budget.truncated:
        return (_incomplete_barter(barter, quantity, ("search_limit_reached",)),)
    return tuple(sorted(over_limit_candidates, key=_route_sort_key)[:1])


def _merged_requirements(
    requirements: tuple[BarterRequirement, ...],
    batches: int,
) -> tuple[BarterRequirement, ...]:
    merged: dict[str, int] = {}
    for requirement in requirements:
        total = _checked_count_mul(requirement.quantity, batches)
        merged[requirement.item_id] = _checked_count_sum(merged.get(requirement.item_id, 0), total)
    return tuple(BarterRequirement(item_id, quantity) for item_id, quantity in sorted(merged.items()))


def _unlock_reasons(
    offer: TraderCashOffer | BarterOffer,
    availability_mode: AvailabilityMode,
    profile: PlayerProfile | None,
) -> tuple[str, ...]:
    if availability_mode == "ignore_unlocks" or profile is None:
        return ()
    reasons: list[str] = []
    actual_level = profile.trader_level(offer.trader_id)
    if (
        actual_level is not None
        and offer.required_trader_level is not None
        and actual_level < offer.required_trader_level
    ):
        reasons.append("trader_level_locked")
    if offer.task_unlock_id is not None and offer.task_unlock_id in profile.incomplete_task_ids:
        reasons.append("task_locked")
    if offer.allowed_editions and profile.edition is not None and profile.edition not in offer.allowed_editions:
        reasons.append("edition_locked")
    return tuple(reasons)


def _capacity_limits(graph: EconomyGraph) -> dict[str, int]:
    limits: dict[str, int] = {}
    for offer in graph.trader_cash_offers:
        if offer.buy_limit is not None:
            limits[offer.route_id] = offer.buy_limit
    for barter in graph.barters:
        if barter.buy_limit is not None:
            limits[barter.route_id] = barter.buy_limit
    return limits


def _sum_capacity_usage(candidates: tuple[RouteCandidate, ...]) -> dict[str, int]:
    result: dict[str, int] = {}
    for candidate in candidates:
        for capacity_id, amount in candidate.capacity_usage:
            result[capacity_id] = _checked_count_sum(result.get(capacity_id, 0), amount)
    return dict(sorted(result.items()))


def _over_capacity(usage: dict[str, int], limits: dict[str, int]) -> bool:
    return any(amount > limits.get(capacity_id, MAX_BATCH_QUANTITY) for capacity_id, amount in usage.items())


def _prune_frontier(candidates: tuple[RouteCandidate, ...]) -> tuple[RouteCandidate, ...]:
    kept: list[RouteCandidate] = []
    for candidate in sorted(candidates, key=_route_sort_key):
        if any(_dominates(existing, candidate) for existing in kept):
            continue
        kept = [existing for existing in kept if not _dominates(candidate, existing)]
        kept.append(candidate)
    return tuple(sorted(kept, key=_route_sort_key))


def _dominates(left: RouteCandidate, right: RouteCandidate) -> bool:
    # Preserve the cheapest representative of every route kind for the public
    # alternatives contract. Pareto pruning is only valid within one kind.
    if left.kind != right.kind:
        return False
    if left.cost_rub is None or right.cost_rub is None:
        return False
    left_usage = dict(left.capacity_usage)
    right_usage = dict(right.capacity_usage)
    capacity_ids = left_usage.keys() | right_usage.keys()
    not_worse = left.cost_rub <= right.cost_rub and all(
        left_usage.get(capacity_id, 0) <= right_usage.get(capacity_id, 0) for capacity_id in capacity_ids
    )
    strictly_better = left.cost_rub < right.cost_rub or any(
        left_usage.get(capacity_id, 0) < right_usage.get(capacity_id, 0) for capacity_id in capacity_ids
    )
    return not_worse and strictly_better


def _route_sort_key(candidate: RouteCandidate) -> tuple[object, ...]:
    return (
        candidate.cost_rub if candidate.cost_rub is not None else MAX_RUB + 1,
        len(candidate.inputs),
        candidate.surplus_count,
        _ROUTE_KIND_PRIORITY[candidate.kind],
        candidate.route_id,
        candidate.stable_key,
    )


def _diagnostic_reasons(diagnostics: tuple[RouteCandidate, ...]) -> tuple[str, ...]:
    reasons = {reason for candidate in diagnostics for reason in candidate.missing_reasons}
    return tuple(sorted(reasons)) or ("route_unavailable",)


def _unavailable(
    item_id: str,
    quantity: int,
    reasons: tuple[str, ...],
    *,
    cycle_path: tuple[str, ...] = (),
) -> RouteCandidate:
    return RouteCandidate(
        kind="unavailable",
        route_id=f"unavailable:{item_id}",
        output_item_id=item_id,
        requested_count=quantity,
        output_count=1,
        transaction_count=quantity,
        produced_count=quantity,
        surplus_count=0,
        cost_rub=None,
        complete=False,
        available=False,
        missing_reasons=reasons,
        cycle_path=cycle_path,
    )


def _incomplete_barter(
    barter: BarterOffer,
    quantity: int,
    reasons: tuple[str, ...],
    *,
    inputs: tuple[RouteCandidate, ...] = (),
    cycle_path: tuple[str, ...] = (),
) -> RouteCandidate:
    batches = ceil_batches(quantity, barter.output_quantity)
    produced = _checked_count_mul(batches, barter.output_quantity)
    return RouteCandidate(
        kind="barter",
        route_id=barter.route_id,
        output_item_id=barter.output_item_id,
        requested_count=quantity,
        output_count=barter.output_quantity,
        transaction_count=batches,
        produced_count=produced,
        surplus_count=produced - quantity,
        cost_rub=None,
        complete=False,
        available=False,
        missing_reasons=reasons,
        inputs=inputs,
        cycle_path=cycle_path,
    )


def _validate_optional_quote(price: int | None, missing_reason: str | None, field_name: str) -> None:
    if price is None:
        if missing_reason is None:
            raise ValueError(f"{field_name}=None requires a missing_reason")
        _validate_id(missing_reason, f"{field_name}.missing_reason")
    else:
        validate_rub(price, field_name=field_name)
        if missing_reason is not None:
            raise ValueError(f"{field_name} and missing_reason are mutually exclusive")


def _validate_mode(mode: object) -> None:
    if mode not in _GAME_MODES:
        raise ValueError(f"unknown game mode: {mode!r}")


def _validate_id(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty, trimmed string")
    return value


def _validate_positive_int(value: object, field_name: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{field_name} must be an integer from 1 through {maximum}")
    return value


def _validate_nonnegative_int(value: object, field_name: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise ValueError(f"{field_name} must be an integer from 0 through {maximum}")
    return value


def _checked_mul(left: int, right: int) -> int:
    result = left * right
    if result > MAX_RUB:
        raise ValueError("RUB calculation exceeds signed 64-bit range")
    return result


def _checked_sum(values: tuple[int, ...]) -> int:
    result = sum(values)
    if result > MAX_RUB:
        raise ValueError("RUB calculation exceeds signed 64-bit range")
    return result


def _checked_count_mul(left: int, right: int) -> int:
    result = left * right
    if result > MAX_BATCH_QUANTITY:
        raise ValueError("quantity calculation exceeds signed 32-bit range")
    return result


def _checked_count_sum(left: int, right: int) -> int:
    result = left + right
    if result > MAX_BATCH_QUANTITY:
        raise ValueError("quantity calculation exceeds signed 32-bit range")
    return result
