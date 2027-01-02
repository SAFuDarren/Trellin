"""Load the pinned Lean setup or explicitly supplied legacy sources."""

from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path, PurePosixPath
import sysconfig

from research_multiplier.lean_candidates import AUDIT_SHA256, AUDIT_SOURCE
from research_multiplier.proof.lean_runner import PINNED_SOURCES, digest
from research_multiplier.storage import paths
from research_multiplier.storage.artifacts import write_bytes


SETUP_SOURCES = {
    "lean-toolchain": PINNED_SOURCES["lean-toolchain"],
    "lakefile.toml": "1d7890b0f72db5dbf96b916fd68ae463840f665282db34bdb8ad824eac96add7",
    "lake-manifest.json": "07c1813e3aa1c0b81649f668d31c93e5ca63eeb474e79d532ab946514ebe2b94",
}
LEGACY_SOURCES = {**PINNED_SOURCES, AUDIT_SOURCE: AUDIT_SHA256}


def _candidate_roots():
    root = Path(__file__).resolve().parents[2]
    shared = Path("share") / "research-multiplier" / "lean"
    yield root / "lean"
    try:
        installed = distribution("research-multiplier")
    except PackageNotFoundError:
        installed = None
    if installed is not None:
        for path in installed.files or ():
            if PurePosixPath(path.as_posix()).parts[-4:] == (*shared.parts, "lean-toolchain"):
                yield Path(str(installed.locate_file(path))).parent
    yield root / shared
    yield Path(sysconfig.get_path("data")) / shared


def _pinned_sources(directory, checksums):
    contents = {}
    for name, checksum in checksums.items():
        path = directory / name
        missing = f"Cannot read pinned Lean project input {name} in {directory}."
        try:
            if not path.is_file():
                raise ValueError(missing)
            content = path.read_bytes()
        except OSError as error:
            raise ValueError(missing) from error
        if digest(content) != checksum:
            raise ValueError(f"Lean project input differs from its pinned source: {name}.")
        contents[name] = content
    return contents


def read(source=None):
    """Return one source directory and the bytes checked against the pinned hashes."""
    if source is not None:
        directory = Path(source)
        try:
            contents = _pinned_sources(directory, SETUP_SOURCES)
        except ValueError:
            if not (directory / "RMFlow").is_dir():
                raise
            contents = _pinned_sources(directory, LEGACY_SOURCES)
        return directory.resolve(), contents
    for directory in _candidate_roots():
        try:
            contents = _pinned_sources(directory, SETUP_SOURCES)
        except ValueError:
            continue
        return directory.resolve(), contents
    raise ValueError("The pinned Lean setup is unavailable. Install the release wheel or supply a verified source path.")


def prepare(source, project):
    """Copy the verified pinned Lean setup or legacy sources into a workspace directory."""
    project = Path(project).resolve()
    directory, sources = read(source)
    if directory == project:
        raise ValueError("Use a different directory for the prepared Lean project.")
    pending = {}
    for name, content in sources.items():
        destination = project / name
        if paths.strict_workspace():
            destination = paths.category_path(destination, "lean-project")
        if destination.exists():
            if destination.read_bytes() != content:
                raise ValueError(f"Prepared project already contains a different {name}. Choose another directory.")
        else:
            pending[destination] = content
    for destination, content in pending.items():
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_bytes(destination, content)
    return {"project_dir": str(project)}
