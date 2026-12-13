"""Release and immutable container build identity."""
import os

VERSION = "1.1.1"
BUILD_REVISION = os.environ.get("BUILD_REVISION", "development")
