"""Offline context analysis for the local CLI."""

from dataclasses import asdict
import json
from pathlib import Path
from typing import Literal

import typer


def register(app: typer.Typer):
    @app.command()
    def info(format: Literal["json", "text"] = "json"):
        from deeptutor.services.amor.versioning import PRODUCTION_AUTO_ROUTING_ALLOWED
        from deeptutor.services.resource_governance.context_optimizer import detect_token_source

        source, name = detect_token_source()
        data = {
            "phase": "02.5",
            "context_compression_default_enabled": False,
            "production_auto_routing_allowed": PRODUCTION_AUTO_ROUTING_ALLOWED,
            "real_paid_model_calls": 0,
            "token_source": source.value,
            "token_counter": name,
        }
        typer.echo(
            json.dumps(data)
            if format == "json"
            else "\n".join(f"{k} = {v}" for k, v in data.items())
        )

    @app.command()
    def preview(path: Path = typer.Option(..., "--input", exists=True, dir_okay=False)):
        from deeptutor.services.resource_governance.context_optimizer import (
            ContextItem,
            ContextSegmentType,
            optimize_context_view,
        )

        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            items = [
                ContextItem(**{**raw, "segment_type": ContextSegmentType(raw["segment_type"])})
                for raw in payload.pop("items")
            ]
            decision = optimize_context_view(items, **payload)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise typer.BadParameter("Invalid context preview JSON") from exc
        result = asdict(decision)
        result.pop("selected_items", None)
        typer.echo(
            json.dumps(
                {
                    "is_preview_only": True,
                    "raw_history_mutated": False,
                    "is_real_api_cost_savings_proven": False,
                    "decision": result,
                },
                ensure_ascii=False,
            )
        )
