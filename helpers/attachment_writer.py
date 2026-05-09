"""
Write attachment files into execution runtime. 

No agent/tool dependencies.
"""

import base64
import os
import re
from typing import TypedDict


# ------------------------------------------------------------------
# Data models
# ------------------------------------------------------------------

class WriteResult(TypedDict):
    path: str
    error: str


# ------------------------------------------------------------------
# File writer
# ------------------------------------------------------------------

def write_attachment(rel_path: str, content_b64: str) -> WriteResult:
    try:
        rel = str(rel_path or "").lstrip("/")
        abs_path = rel if os.path.isabs(rel_path) else os.path.join("/a0", rel)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)

        content = base64.b64decode(content_b64)
        with open(abs_path, "wb") as fh:
            fh.write(content)

        return WriteResult(path=abs_path, error="")
    except Exception as e:
        return WriteResult(path="", error=str(e))