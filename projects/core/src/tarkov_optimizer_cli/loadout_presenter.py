"""Deterministic human, JSON and Markdown projections from one frozen ResultView."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.result_service import ResultView


@dataclass(frozen=True, slots=True)
class ResultPresentation:
    payload: Mapping[str, object]
    human_text: str
    json_text: str
    markdown_text: str


class LoadoutResultPresenter:
    """Project a verified result once and reuse that exact source for every format."""

    def present(self, view: ResultView) -> ResultPresentation:
        if not isinstance(view, ResultView):
            raise validation_error("result_presenter_view_invalid", "只能展示经过查询服务验证的 ResultView。")
        payload = view.to_dict()
        summary = cast(dict[str, object], payload["summary"])
        domain = payload["result"]
        domain_json = json.dumps(domain, ensure_ascii=False, sort_keys=True, indent=2)
        json_text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        header = (
            f"Result ID: {summary['resultId']}\n"
            f"Module: {summary['module']}\n"
            f"Schema version: {summary['schemaVersion']}\n"
            f"Parent result ID: {summary['parentResultId'] or '-'}\n"
            f"Created at: {summary['createdAt']}\n"
        )
        markdown_text = (
            "# Tarkov Optimizer saved result\n\n"
            f"- Result ID: `{summary['resultId']}`\n"
            f"- Module: `{summary['module']}`\n"
            f"- Schema version: `{summary['schemaVersion']}`\n"
            f"- Parent result ID: `{summary['parentResultId'] or '-'}`\n"
            f"- Created at: `{summary['createdAt']}`\n\n"
            "## Frozen domain result\n\n"
            f"```json\n{domain_json}\n```\n"
        )
        return ResultPresentation(
            cast(Mapping[str, object], _freeze_json(payload)),
            f"{header}\nFrozen domain result:\n{domain_json}\n",
            json_text,
            markdown_text,
        )


def _freeze_json(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze_json(child) for key, child in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_json(child) for child in value)
    return value


__all__ = ["LoadoutResultPresenter", "ResultPresentation"]
