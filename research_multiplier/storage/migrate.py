"""Versioned PostgreSQL schema setup for a migration identity."""

from contextlib import contextmanager
from importlib.resources import as_file, files


@contextmanager
def _migration_config():
    from alembic.config import Config

    assets = files("research_multiplier").joinpath("migrations")
    with as_file(assets.joinpath("env.py")) as environment:
        config = Config()
        config.set_main_option("script_location", str(environment.parent).replace("%", "%%"))
        yield config


def migration_head():
    """Read the latest revision in the same package that applies migrations."""
    from alembic.script import ScriptDirectory

    with _migration_config() as config:
        return ScriptDirectory.from_config(config).get_current_head()


def migration_lineage(minimum_revision):
    """Return the packaged route from its single head to the supported floor, inclusive."""
    from alembic.script import ScriptDirectory
    from alembic.util import CommandError

    with _migration_config() as config:
        scripts = ScriptDirectory.from_config(config)
        try:
            revisions = tuple(revision.revision for revision in
                              scripts.walk_revisions(base=minimum_revision, head="head"))
        except CommandError:
            return ()
    return revisions if revisions and revisions[-1] == minimum_revision else ()


def migration_url(dsn):
    """Validate the DSN and return the URL used by Alembic."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    invalid = "Use a postgresql:// or postgresql+psycopg:// migration DSN."
    try:
        url = make_url(dsn)
    except (ArgumentError, ValueError):
        raise ValueError(invalid) from None
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise ValueError(invalid)
    return url.set(drivername="postgresql+psycopg")


def migration(dsn, command, revision, *, locked_upgrade=None):
    from alembic import command as alembic_command

    with _migration_config() as config:
        config.attributes["rm_url"] = migration_url(dsn)
        if locked_upgrade is not None:
            config.attributes["rm_locked_upgrade"] = locked_upgrade
        getattr(alembic_command, command)(config, revision)


def upgrade(dsn, revision="head", *, locked_upgrade=None):
    """Apply migrations as their owner, optionally through a callback inside the migration lock."""
    migration(dsn, "upgrade", revision, locked_upgrade=locked_upgrade)


def downgrade(dsn, revision="base"):
    """Roll back the research schema. A complete rollback deletes its data."""
    migration(dsn, "downgrade", revision)
