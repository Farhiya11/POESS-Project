"""P3-Naive demo event mapping; decision rules must not depend on these IDs."""

DCR_RULES = {
    "high_water": "A3",
    "peak": "A4",
    "collect": "A7",
    "verify": "A9",
    "approve": "A10",
    "reject": "A11",
    "declaration": [
        "A14", "A15", "A17", "A19", "A22", "A24", "A28", "A30",
        "A31", "A47", "A48", "A38", "A39", "A40", "A43", "A44",
        "A42", "A45",
    ],
}
