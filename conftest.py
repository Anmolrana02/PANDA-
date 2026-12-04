"""Test settings for the whole repo: tests never send traces to LangSmith."""

import os

os.environ["LANGSMITH_TRACING"] = "false"
