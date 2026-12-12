"""Release and immutable container build identity."""
import os

VERSION = "1.0.0"
BUILD_REVISION = os.environ.get("BUILD_REVISION", "development")
