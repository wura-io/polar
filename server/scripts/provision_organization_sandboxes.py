"""Provision missing sandboxes without reclassifying historical connections."""

from uuid import UUID

import typer

from polar.kit.db.postgres import create_async_sessionmaker
from polar.organization.repository import OrganizationRepository
from polar.postgres import create_async_engine
from scripts.helper import configure_script_console_logging, typer_async

cli = typer.Typer()


@cli.command()
@typer_async
async def main(execute: bool = False) -> None:
    configure_script_console_logging()
    engine = create_async_engine("script")
    sessionmaker = create_async_sessionmaker(engine)
    try:
        after: UUID | None = None
        count = 0
        skipped = 0
        while True:
            async with sessionmaker.begin() as session:
                repository = OrganizationRepository.from_session(session)
                batch = await repository.get_missing_sandbox_ids(after=after, limit=250)
                if not batch:
                    break
                after = batch[-1]
                legacy = await repository.get_legacy_test_organizations(batch)
                for principal_id in sorted(legacy):
                    typer.echo(
                        f"Skipped {principal_id}: review historical test connections."
                    )
                skipped += len(legacy)
                eligible = [
                    principal_id for principal_id in batch if principal_id not in legacy
                ]
                count += (
                    await repository.provision_sandboxes(eligible)
                    if execute
                    else len(eligible)
                )
        typer.echo(
            f"Created {count} sandboxes."
            if execute
            else f"Dry run: {count} missing sandboxes eligible."
        )
        if skipped:
            raise typer.Exit(1)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    cli()
