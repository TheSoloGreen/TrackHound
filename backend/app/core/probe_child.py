"""Private, disposable libmediainfo process; opens no database or service clients."""

import json
import sys

from app.core.analyzer import AudioAnalyzer


def library_version():
    """Report the native library loaded by the pinned Python binding."""
    from pymediainfo import MediaInfo
    # PyMediaInfo exposes this version only on its internal library handle.
    # Keep the native call isolated just like a normal file analysis.
    lib, handle, version, _ = MediaInfo._get_library()
    try:
        return version
    finally:
        lib.MediaInfo_Close(handle)
        lib.MediaInfo_Delete(handle)


if __name__ == "__main__":
    if sys.argv[1] == "--version":
        print(library_version())
    else:
        result = AudioAnalyzer()._analyze_in_process(sys.argv[1])
        print(json.dumps(result))
