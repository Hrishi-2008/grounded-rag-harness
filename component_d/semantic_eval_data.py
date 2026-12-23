"""Hand-authored, synthetic A09 evaluation cases, version 1.

Labels are authored independently of the evaluated algorithms. They have not
received independent human review and are unsuitable for production estimates.
"""

DATASET_VERSION = "a09-synthetic-v1"

RANKING = [
    {"query": "car repair costs", "passages": [
        ("Car repair policy is reviewed annually.", 0),
        ("Automobile servicing costs $80.", 2), ("Bicycle repairs are free.", 0),
        ("Car repairs cost $90.", 2)]},
    {"query": "staff vacation allowance", "passages": [
        ("Staff vacation allowance is discussed at meetings.", 0),
        ("Employees receive 20 days of annual leave.", 2),
        ("Contractors receive travel expenses.", 0), ("Staff vacation allowance is 20 days.", 2)]},
    {"query": "server outage duration", "passages": [
        ("Server outage duration is a dashboard label.", 0),
        ("The service interruption lasted two hours.", 2),
        ("A planned meeting lasted an hour.", 0), ("Server outage duration was 120 minutes.", 2)]},
    {"query": "parcel delivery fee", "passages": [
        ("Parcel delivery fee appears on invoices.", 0),
        ("The shipment shipping charge is $5.", 2),
        ("Pickup is free.", 0), ("Parcel delivery fee is $5.", 2)]},
]

ALIASES = {
    "car": ("automobile",), "repair": ("servicing", "repairs"),
    "staff": ("employees",), "vacation": ("annual leave",), "allowance": (),
    "server": ("service",), "outage": ("interruption",), "duration": ("lasted",),
    "parcel": ("shipment",), "delivery": ("shipping",), "fee": ("charge",),
}

# Each pair has a relation label. Temporal materiality is a separate label.
RELATIONS = [
    {"a": "Employees receive 10 sick days.", "b": "Employees receive 12 sick days.", "label": "contradiction"},
    {"a": "Employees are eligible.", "b": "Employees are not eligible.", "label": "contradiction"},
    {"a": "Staff members may work remotely.", "b": "Staff members may not work remotely.", "label": "contradiction"},
    {"a": "The office is open on Fridays.", "b": "The office is closed on Fridays.", "label": "contradiction"},
    {"a": "Employees receive 10 days.", "b": "Employees receive 10 days.", "label": "entailment"},
    {"a": "The fee is five dollars.", "b": "The charge is five dollars.", "label": "entailment"},
    {"a": "Employees receive 10 days.", "b": "Contractors receive 12 days.", "label": "neutral"},
    {"a": "The office is open on Friday.", "b": "The office is painted blue.", "label": "neutral"},
    {"a": "Employees receive 10 days.", "b": "Employees receive 12 days.",
     "label": "contradiction", "disjoint_periods": True},
    {"a": "Employees may work remotely.", "b": "Staff members are prohibited from working remotely.",
     "label": "contradiction"},
]

def requirement(text, supported, mandatory=True):
    return {"text": text, "supported": supported, "mandatory": mandatory}


COVERAGE = [
    {"query": "How many sick days do employees receive and how many vacation days do employees receive?",
     "text": "Employees receive 10 sick days.",
     "requirements": [requirement("How many sick days do employees receive", True),
                      requirement("how many vacation days do employees receive", False)]},
    {"query": "How many sick days do employees receive?",
     "text": "Employees receive 10 sick days.",
     "requirements": [requirement("How many sick days do employees receive", True)]},
    {"query": "How many vacation days do employees receive?",
     "text": "This policy discusses vacation days.",
     "requirements": [requirement("How many vacation days do employees receive", False)]},
    {"query": "How many sick days do employees receive? optional: What is the travel fee?",
     "text": "Employees receive 10 sick days.",
     "requirements": [requirement("How many sick days do employees receive", True),
                      requirement("What is the travel fee", False, False)]},
    {"query": "How many sick days do employees and contractors receive?",
     "text": "Employees receive 10 sick days.",
     "requirements": [requirement("How many sick days do employees receive", True),
                      requirement("How many sick days do contractors receive", False)]},
    {"query": "What is the travel fee?", "text": "Travel requests require approval.",
     "requirements": [requirement("What is the travel fee", False)]},
]

# Independent fixture rules for exercising planner behavior, not a semantic
# verifier. These patterns intentionally require an answer-bearing sentence.
SUPPORT_PATTERNS = {
    "how many sick days do employees receive": r"Employees receive \d+ sick days\.",
    "how many vacation days do employees receive": r"Employees receive \d+ vacation days\.",
    "how many sick days do contractors receive": r"Contractors receive \d+ sick days\.",
    "what is the travel fee": r"The travel fee is \$\d+\.",
}
