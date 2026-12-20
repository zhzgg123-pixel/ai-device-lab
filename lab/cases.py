"""Built-in generic demo scenarios (PromoCart Checkout Demo)."""

from __future__ import annotations

RELEASES = ("demo-v1", "demo-v1-bug")

CASES = {
    "cart.quote": {
        "title": "Standard solo quote check",
        "intent": "Open a 20.00 item in solo mode and verify displayed payable matches the API quote.",
        "group": "pricing",
        "scope": "browser",
        "releases": list(RELEASES),
        "params": {"unitFen": 2000, "couponFen": 0, "mode": "solo"},
        "expected": {"ownerFen": 2000, "partnerFen": None},
    },
    "cart.split_pay": {
        "title": "Split-pay quote parity",
        "intent": "Toggle to split pay on a 26.00 item and verify both participant quotes match expected split.",
        "group": "pricing",
        "scope": "browser",
        "releases": list(RELEASES),
        "params": {"unitFen": 2600, "couponFen": 0, "mode": "split"},
        "expected": {"ownerFen": 2600, "partnerFen": 2600},
    },
    "cart.coupon_personal": {
        "title": "Personal coupon applies only to owner",
        "intent": "Apply an 8.50 personal coupon on a 26.00 split-pay order; partner must still pay 26.00.",
        "group": "coupon",
        "scope": "browser",
        "releases": list(RELEASES),
        "params": {"unitFen": 2600, "couponFen": 850, "mode": "split"},
        "expected": {"ownerFen": 1750, "partnerFen": 2600},
    },
    "cart.coupon_zero": {
        "title": "Full personal coupon reduces owner to zero",
        "intent": "Apply a coupon equal to the unit price; owner payable must be 0.00 and partner unchanged.",
        "group": "coupon",
        "scope": "browser",
        "releases": list(RELEASES),
        "params": {"unitFen": 1500, "couponFen": 1500, "mode": "split"},
        "expected": {"ownerFen": 0, "partnerFen": 1500},
    },
    "cart.coupon_penny": {
        "title": "Coupon leaving one cent remaining",
        "intent": "Apply a coupon leaving exactly 0.01 payable; ensure rounding stays exact.",
        "group": "coupon",
        "scope": "browser",
        "releases": list(RELEASES),
        "params": {"unitFen": 1500, "couponFen": 1499, "mode": "split"},
        "expected": {"ownerFen": 1, "partnerFen": 1500},
    },
    "cart.free_item": {
        "title": "Free item split-pay stays zero",
        "intent": "Open a 0.00 free item in split-pay mode and re-enter checkout; both owner and partner must stay 0.00.",
        "group": "pricing",
        "scope": "browser",
        "releases": list(RELEASES),
        "params": {"unitFen": 0, "couponFen": 0, "mode": "split", "reenter": True},
        "expected": {"ownerFen": 0, "partnerFen": 0},
    },
    "cart.reentry": {
        "title": "Leave and re-enter checkout consistency",
        "intent": "Switch from solo to split pay, leave checkout, and re-enter; quotes must match server state.",
        "group": "state",
        "scope": "browser",
        "releases": list(RELEASES),
        "params": {"unitFen": 2400, "couponFen": 400, "mode": "split", "reenter": True},
        "expected": {"ownerFen": 2000, "partnerFen": 2400},
    },
}


def supports(code: str, release: str) -> bool:
    spec = CASES.get(code)
    return bool(spec and release in spec["releases"])


def group(code: str) -> str:
    return CASES.get(code, {}).get("group", "general")
