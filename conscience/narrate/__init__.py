# M6: a local model narrates a relationship. A sentence without a valid citation is rejected and
# never repaired.

# Children first. M1 and M2 rebuilds remove these; M4's and M5's do not, as each claim keeps its own
# prompt.
NARRATE_OBJECTS = [
    ("table", "claims"),
    ("table", "claim_rejections"),
    ("table", "narration_attempts"),
    ("table", "narration_messages"),
    ("table", "narrations"),
]
