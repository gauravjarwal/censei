"""The agent. The only package that knows which agent framework we use."""

import os

# Read when pydantic_ai is first used: no start-up banner, and no daily call to check for updates.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")
