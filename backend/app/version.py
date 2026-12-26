"""Release and immutable container build identity."""
import os

VERSION = "1.4.1"
BUILD_REVISION = os.environ.get("BUILD_REVISION", "development")
