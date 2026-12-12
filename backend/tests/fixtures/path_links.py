"""Exercise escapes with a real filesystem link on every supported host."""
from pathlib import Path


def link_outside(link: Path, target: Path) -> Path:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
        return link
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
    # Without Windows Developer Mode, an unprivileged account can still
    # create a directory junction to test resolution outside the media root.
    import _winapi
    parent = target if target.is_dir() else target.parent
    _winapi.CreateJunction(str(parent), str(link))
    return link if target.is_dir() else link / target.name
