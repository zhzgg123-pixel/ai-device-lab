"""Freeze the independent rule with each dispatch. Reject a changed rule instead of regrading silently."""

from .cases import CASES
from .settings import dump, load, sha


def snapshot(code):
    obj = load(dump(CASES[code]))
    return {**obj, "fingerprint": sha(dump(obj).encode())}


def current(code, rule):
    return code in CASES and rule is not None and rule == snapshot(code)


def describe(job):
    encoded = job.get("rule")
    saved = load(encoded) if isinstance(encoded, str) else encoded
    return saved or CASES.get(
        job["scenario"], {"title": "历史检查", "intent": "请以历史报告中的覆盖清单为准"}
    )
