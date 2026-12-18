"""Integer model for a rooted, unique-item game catalog and its joint purchase ledger."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Any

from ortools.sat.python import cp_model as cp

from tarkov_optimizer_cli.loadout_model import (
    ProcurementChoice,
    ProductionLoadoutModel,
    ProductionModelCandidate,
)
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints


class CatalogProgram:
    def __init__(
        self,
        data: ProductionLoadoutModel,
        rules: ProductionSolveConstraints,
        weight: int,
        locks: dict[str, str],
        *,
        price_bound: bool = False,
        performance_only: bool = False,
    ) -> None:
        self.data = data
        self.rules = rules
        self.price_bound = price_bound
        self.model = cp.CpModel()
        self.order: list[cp.IntVar] = []
        self.edges: dict[str, cp.IntVar] = {}
        self.parents: dict[str, str] = {}
        self.routes: dict[str, list[tuple[ProcurementChoice, cp.IntVar]]] = {}
        self.rows = sorted(data.candidates, key=lambda c: (c.path, c.item_id, c.candidate_id))
        self.by_item: dict[str, list[ProductionModelCandidate]] = defaultdict(list)
        self.by_path: dict[tuple[str, str], list[cp.IntVar]] = defaultdict(list)
        self.by_instance: dict[str, list[cp.IntVar]] = defaultdict(list)
        self.active: dict[str, cp.IntVar] = {}
        self._structure(locks)
        if not performance_only:
            self._ledger()
        self._objectives(weight, performance_only=performance_only)

    def _flag(self) -> cp.IntVar:
        var = self.model.new_bool_var("")
        self.order.append(var)
        return var

    def _structure(self, locks: dict[str, str]) -> None:
        d, r, m = self.data, self.rules, self.model
        root = d.root_item_id
        self.active[root] = m.new_constant(1)
        self.by_path["root", root].append(self.active[root])
        categories: dict[str, set[str]] = defaultdict(set)
        slots: dict[str, list[ProductionModelCandidate]] = defaultdict(list)
        allowed = {key for slot in d.slots for key in slot.candidate_ids}
        for row in self.rows:
            key, item = row.candidate_id, row.item_id
            x = self.edges[key] = self._flag()
            if (
                key not in allowed
                or not row.available
                or item == root
                or item in r.excluded_item_ids
                or item in d.root_conflicting_item_ids
                or root in row.conflicting_item_ids
                or row.slot_id in d.root_conflicting_slot_ids
                or set(row.category_ids).intersection(d.root_conflicting_category_ids)
                or set(row.conflicting_category_ids).intersection(d.root_category_ids)
            ):
                m.add(x == 0)
            self.by_item[item].append(row)
            self.by_path[row.path, item].append(x)
            slots[row.slot_id].append(row)
            for cat in row.category_ids:
                categories[cat].add(item)
            if row.reuse_instance_id is not None:
                self.by_instance[row.reuse_instance_id].append(x)
        for item, incoming in self.by_item.items():
            if item == root:
                continue
            chosen = m.new_bool_var("")
            self.active[item] = chosen
            m.add(chosen == sum(self.edges[c.candidate_id] for c in incoming))
        for copies in self.by_instance.values():
            m.add(sum(copies) <= 1)
        for group in (*r.required_item_groups, *((key,) for key in r.required_item_ids)):
            m.add(sum(self.active[key] for key in group if key in self.active) >= 1)
        if root in r.excluded_item_ids:
            m.add(self.active[root] == 0)

        # For a projected path, exactly one parent rule can be active. Compact graphs
        # instead have one slot per (owner ID, slot ID), independent of its incoming edge.
        lookup = {row.candidate_id: row for row in self.rows}
        for slot in d.slots:
            used = sum(self.edges[key] for key in slot.candidate_ids)
            if d.item_graph:
                rule = slot.rules[0]
                parent = self.active.get(rule.parent_item_id, 0)
                m.add(used == parent if rule.required else used <= parent)
                for key in slot.candidate_ids:
                    self.parents[key] = rule.parent_item_id
                continue
            m.add(used <= 1)
            owners: dict[str, list[Any]] = defaultdict(list)
            for rule in slot.rules:
                owner = sum(self.by_path[slot.parent_path, rule.parent_item_id])
                if rule.required:
                    m.add(used >= owner)
                for child in rule.allowed_item_ids:
                    owners[child].append(owner)
            for key in slot.candidate_ids:
                m.add(self.edges[key] <= sum(owners[lookup[key].item_id]))
        for blocked in d.unexpanded_required_parents:
            m.add(sum(self.by_path[blocked]) == 0)
        if d.item_graph:
            self._connected()
        self._locks(locks)
        # Conflict facts are intrinsic to an item. Exclude the same item's own edge.
        conflicts: set[tuple[str, str]] = set()
        for item, variants in self.by_item.items():
            row = variants[0]
            others = set(row.conflicting_item_ids)
            for cat in row.conflicting_category_ids:
                others.update(categories[cat])
            for other in others:
                if other != item and other in self.active:
                    conflicts.add((min(item, other), max(item, other)))
            for slot_id in row.conflicting_slot_ids:
                for other_row in slots[slot_id]:
                    if other_row.item_id != item:
                        m.add(self.active[item] + self.edges[other_row.candidate_id] <= 1)
        for a, b in sorted(conflicts):
            m.add(self.active[a] + self.active[b] <= 1)

    def _connected(self) -> None:
        # Single incoming edge plus increasing ranks excludes disconnected cycles.
        # Leaves need no ranks, and any acyclic selection admits such a numbering.
        owners = sorted(set(self.parents.values()) - {self.data.root_item_id})
        adjacency: dict[str, set[str]] = {item: set() for item in owners}
        for row in self.rows:
            parent = self.parents[row.candidate_id]
            if parent in adjacency and row.item_id in adjacency:
                adjacency[parent].add(row.item_id)
        # Only edges with a return path can participate in cycles.
        reach: dict[str, set[str]] = {}
        for start in owners:
            seen: set[str] = set()
            pending = list(adjacency[start])
            while pending:
                key = pending.pop()
                if key not in seen:
                    seen.add(key)
                    pending.extend(adjacency[key] - seen)
            reach[start] = seen
        cyclic = [key for key in owners if key in reach[key]]
        n = len(cyclic)
        ranks = {item: self.model.new_int_var(1, n, "") for item in cyclic}
        for row in self.rows:
            parent = self.parents[row.candidate_id]
            if parent in ranks and row.item_id in ranks and parent in reach[row.item_id]:
                x = self.edges[row.candidate_id]
                self.model.add(ranks[row.item_id] >= ranks[parent] + 1 - n * (1 - x))

    def _locks(self, locks: dict[str, str]) -> None:
        # Follow each required path from the root. Only the terminal identity is
        # pinned, so different compatible ancestors can still satisfy a path lock.
        for path, instance in locks.items():
            if not self.data.item_graph:
                self.model.add(
                    sum(
                        self.edges[c.candidate_id]
                        for c in self.rows
                        if c.path == path and c.reuse_instance_id == instance
                    )
                    == 1
                )
                continue
            current = {self.data.root_item_id: self.active[self.data.root_item_id]}
            parts = path.split("/")[1:]
            for i, slot in enumerate(parts):
                next_step: dict[str, list[cp.IntVar]] = defaultdict(list)
                for row in self.rows:
                    parent = self.parents[row.candidate_id]
                    if parent not in current or row.slot_id != slot:
                        continue
                    if i == len(parts) - 1 and row.reuse_instance_id != instance:
                        continue
                    flag = self.model.new_bool_var("")
                    self.model.add(flag <= current[parent])
                    self.model.add(flag <= self.edges[row.candidate_id])
                    next_step[row.item_id].append(flag)
                current = {}
                for key, flags in next_step.items():
                    current[key] = self.model.new_bool_var("")
                    self.model.add(current[key] == sum(flags))
                self.model.add(sum(current.values()) == 1)

    def _ledger(self) -> None:
        m, r = self.model, self.rules
        batches: dict[str, list[cp.IntVar]] = defaultdict(list)
        facts: dict[str, ProcurementChoice] = {}
        supply: dict[tuple[str, str], list[cp.IntVar]] = defaultdict(list)
        groups: dict[tuple[str, tuple[ProcurementChoice, ...]], list[str]] = defaultdict(list)
        for row in self.rows:
            if row.reuse_instance_id is None:
                groups[row.item_id, row.procurement_choices].append(row.candidate_id)
        batch_items: dict[str, set[str]] = defaultdict(set)
        limit_items: dict[str, set[str]] = defaultdict(set)
        limits = {limit.capacity_id: limit.maximum_units for limit in self.data.capacity_limits}
        for item, options in groups:
            for option in options:
                batch_items[option.batch_id].add(item)
                for usage in option.capacity_usage:
                    limit_items[usage.capacity_id].add(item)
        for (item, options), keys in groups.items():
            routes = []
            private = []
            shared = []
            for option in options:
                if option.sensitivity_only and not r.allow_joint_preset:
                    continue
                if not option.complete and not self.price_bound and not r.allow_unpriced:
                    continue
                if any(u.units > limits[u.capacity_id] for u in option.capacity_usage):
                    continue
                # One selected occurrence per item. A more expensive independent
                # source cannot free capacity or share its cost with another item.
                if (
                    option.complete
                    and len(batch_items[option.batch_id]) == 1
                    and all(len(limit_items[u.capacity_id]) == 1 for u in option.capacity_usage)
                ):
                    private.append(option)
                else:
                    shared.append(option)
            if private:
                shared.append(min(private, key=lambda x: (x.batch_cost_rub or 0, x.batch_id, x.choice_id)))
            for option in sorted(shared, key=lambda x: x.choice_id):
                var = self._flag()
                routes.append((option, var))
                facts[option.batch_id] = option
                batches[option.batch_id].append(var)
                supply[option.batch_id, option.supplied_instance_id].append(var)
            selected = (
                self.active[item]
                if len(self.by_item[item]) == len(keys) and item != self.data.root_item_id
                else sum(self.edges[k] for k in keys)
            )
            m.add(sum(v for _, v in routes) == selected)
            for key in keys:
                self.routes[key] = routes
        for uses in supply.values():
            if len(uses) > 1:
                m.add(sum(uses) <= 1)
        capacity: dict[str, list[Any]] = defaultdict(list)
        costs: list[Any] = []
        unknown = []
        for key, consumers in batches.items():
            flag = consumers[0]
            if len(consumers) > 1:
                flag = m.new_bool_var("")
                for consumer in consumers:
                    m.add(consumer <= flag)
                m.add(flag <= sum(consumers))
            fact = facts[key]
            if fact.batch_cost_rub is None:
                unknown.append(flag)
            else:
                costs.append(fact.batch_cost_rub * flag)
            for usage in fact.capacity_usage:
                capacity[usage.capacity_id].append(usage.units * flag)
        for limit in self.data.capacity_limits:
            if limit.capacity_id in capacity:
                m.add(sum(capacity[limit.capacity_id]) <= limit.maximum_units)
        resale = []
        for base in self.data.baseline_instances:
            removed = 1 - sum(self.by_instance[base.instance_id])
            trader = base.trader_recovery_rub or 0
            costs.append(-trader * removed)
            advantage = (base.flea_recovery_net_rub or 0) - trader
            if advantage > 0 and r.flea_resale_item_limit:
                use = m.new_bool_var("")
                m.add(use <= removed)
                resale.append(use)
                costs.append(-advantage * use)
        if resale:
            m.add(sum(resale) <= r.flea_resale_item_limit)
        self.net: Any = sum(costs)
        self.missing: Any = sum(unknown)
        if r.budget_max_rub is not None:
            m.add(self.net <= r.budget_max_rub)

    def _objectives(self, weight: int, *, performance_only: bool = False) -> None:
        d, r = self.data, self.rules
        first: Any = d.root_ergonomics_milli + sum(
            rows[0].ergonomics_milli * self.active[item]
            for item, rows in self.by_item.items()
            if item != d.root_item_id
        )
        second: Any = d.root_recoil_percentage_milli + sum(
            rows[0].recoil_percentage_milli * self.active[item]
            for item, rows in self.by_item.items()
            if item != d.root_item_id
        )
        for value, low, high in (
            (first, r.minimum_ergonomics_milli, r.maximum_ergonomics_milli),
            (second, r.minimum_recoil_percentage_milli, r.maximum_recoil_percentage_milli),
        ):
            if low is not None:
                self.model.add(value >= low)
            if high is not None:
                self.model.add(value <= high)
        self.first = first
        self.second = second
        self.score: Any = first * 1000 - second * weight
        if performance_only:
            return
        self.stages = [] if r.minimize_cost else [-self.score]
        if not isinstance(self.missing, int):
            self.stages.append(self.missing)
        self.stages.append(self.net)

    def decode(self, values: list[int]) -> tuple[list[ProductionModelCandidate], dict[str, ProcurementChoice]]:
        if self.price_bound:
            raise ValueError("An optimistic bound must never be returned as a priced solution")
        chosen = [row for row in self.rows if values[self.edges[row.candidate_id].index]]
        selected = {
            row.candidate_id: next(choice for choice, x in self.routes[row.candidate_id] if values[x.index])
            for row in chosen
            if row.reuse_instance_id is None
        }
        if self.data.item_graph:
            children: dict[str, list[ProductionModelCandidate]] = defaultdict(list)
            for row in chosen:
                children[self.parents[row.candidate_id]].append(row)
            queue = [(self.data.root_item_id, "root")]
            resolved = []
            while queue:
                parent, path = queue.pop()
                for row in children.pop(parent, []):
                    child_path = f"{path}/{row.slot_id}"
                    resolved.append(replace(row, path=child_path, parent_path=path))
                    queue.append((row.item_id, child_path))
            if children:
                raise ValueError("disconnected solver assignment")
            chosen = resolved
        return chosen, selected
