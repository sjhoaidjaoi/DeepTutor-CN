"""Offline complexity hints."""

import json

import typer


def register(app: typer.Typer):
    @app.command()
    def info():
        from deeptutor.services.atce import get_atce_metadata

        typer.echo(json.dumps(get_atce_metadata()))

    @app.command()
    def evaluate(text: str, algorithm: str = "enhanced"):
        from deeptutor.services.atce import evaluate_task

        try:
            typer.echo(evaluate_task(text, algorithm=algorithm).model_dump_json())
        except ValueError as exc:
            raise typer.BadParameter("Expected base or enhanced") from exc
