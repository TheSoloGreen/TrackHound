"""Release and immutable container build identity."""
import os

VERSION = "1.3.3"
BUILD_REVISION = os.environ.get("BUILD_REVISION", "development")
