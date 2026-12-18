"""Deterministic disassembly and assembly instructions for Loadout tree diffs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .loadout_preset import TreeChange, TreeChangeKind, parse_instance_path


class OperationAction(StrEnum):
    REMOVE = "remove"
    INSTALL = "install"


@dataclass(frozen=True, slots=True)
class OperationStep:
    sequence: int
    action: OperationAction
    item_id: str
    change_kind: TreeChangeKind
    baseline_path: str | None
    final_path: str | None
    caused_by_ancestor_path: str | None


@dataclass(frozen=True, slots=True)
class _PendingStep:
    action: OperationAction
    item_id: str
    change_kind: TreeChangeKind
    baseline_path: str | None
    final_path: str | None
    caused_by_ancestor_path: str | None
    source_index: int


def plan_loadout_operations(changes: tuple[TreeChange, ...]) -> tuple[OperationStep, ...]:
    """Topologically order instance-level changes without merging equal item IDs."""
    removals: list[_PendingStep] = []
    installs: list[_PendingStep] = []
    for source_index, change in enumerate(changes):
        _validate_change(change)
        if change.kind is TreeChangeKind.KEPT:
            continue
        if change.kind in {TreeChangeKind.REMOVED, TreeChangeKind.MOVED, TreeChangeKind.REPLACED}:
            removals.append(
                _PendingStep(
                    OperationAction.REMOVE,
                    change.item_id,
                    change.kind,
                    change.baseline_path,
                    change.final_path,
                    change.caused_by_ancestor_path,
                    source_index,
                )
            )
        if change.kind in {TreeChangeKind.ADDED, TreeChangeKind.MOVED, TreeChangeKind.REPLACED}:
            installs.append(
                _PendingStep(
                    OperationAction.INSTALL,
                    _installed_item_id(change),
                    change.kind,
                    change.baseline_path,
                    change.final_path,
                    change.caused_by_ancestor_path,
                    source_index,
                )
            )

    ordered = sorted(removals, key=_removal_key) + sorted(installs, key=_installation_key)
    return tuple(
        OperationStep(
            index,
            step.action,
            step.item_id,
            step.change_kind,
            step.baseline_path,
            step.final_path,
            step.caused_by_ancestor_path,
        )
        for index, step in enumerate(ordered, start=1)
    )


def _validate_change(change: TreeChange) -> None:
    if change.kind is TreeChangeKind.KEPT:
        if change.baseline_path is None or change.final_path is None or change.baseline_path != change.final_path:
            raise ValueError("kept changes require one identical baseline and final path")
        return
    if change.kind is TreeChangeKind.REMOVED:
        if change.baseline_path is None or change.final_path is not None:
            raise ValueError("removed changes require only a baseline path")
        return
    if change.kind is TreeChangeKind.ADDED:
        if change.baseline_path is not None or change.final_path is None:
            raise ValueError("added changes require only a final path")
        return
    if change.kind is TreeChangeKind.MOVED:
        if change.baseline_path is None or change.final_path is None:
            raise ValueError("moved changes require baseline and final paths")
        return
    if change.kind is TreeChangeKind.REPLACED and (
        change.baseline_path is None or change.final_path is None or change.other_item_id is None
    ):
        raise ValueError("replaced changes require both paths and a replacement item")


def _removal_key(step: _PendingStep) -> tuple[object, ...]:
    path = _required_path(step.baseline_path)
    replacement_phase = 1 if step.change_kind is TreeChangeKind.REPLACED else 0
    return -_depth(path), replacement_phase, _stable_path_key(path), step.source_index


def _installation_key(step: _PendingStep) -> tuple[object, ...]:
    path = _required_path(step.final_path)
    replacement_phase = 0 if step.change_kind is TreeChangeKind.REPLACED else 1
    return _depth(path), replacement_phase, _stable_path_key(path), step.source_index


def _required_path(path: str | None) -> str:
    if path is None:
        raise ValueError("operation path is required")
    return path


def _installed_item_id(change: TreeChange) -> str:
    if change.kind is not TreeChangeKind.REPLACED:
        return change.item_id
    if change.other_item_id is None:
        raise ValueError("replacement item is required")
    return change.other_item_id


def _depth(path: str) -> int:
    return path.count("/")


def _stable_path_key(path: str) -> tuple[object, ...]:
    """Use numeric slot order for canonical paths; golden shorthand keeps signed input order."""
    try:
        parsed = parse_instance_path(path)
    except ValueError:
        return (1,)
    segments = tuple((part.slot_index, part.slot_id, part.item_id, part.ordinal) for part in parsed.segments)
    return 0, parsed.root_item_id, segments


__all__ = ["OperationAction", "OperationStep", "plan_loadout_operations"]
