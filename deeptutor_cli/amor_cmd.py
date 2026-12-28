"""Read-only catalog recommendations."""

import json

import typer


def register(app: typer.Typer):
    @app.command()
    def info():
        from deeptutor.services.amor import amor_version_metadata

        typer.echo(json.dumps(amor_version_metadata()))

    @app.command()
    def recommend(text: str, preference: str = "balanced"):
        from deeptutor.services.amor import recommend_from_catalog

        try:
            typer.echo(recommend_from_catalog(text, preference=preference).model_dump_json())
        except ValueError as exc:
            raise typer.BadParameter("Invalid routing input") from exc
