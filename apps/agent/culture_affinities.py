"""Affinity inputs for culture inference. Insertion order breaks ties."""

CULTURE_MAP: dict[str, dict] = {
    "sunward_accord": {
        "races": {"human", "elari", "korath", "vaelti", "thessyn", "draethar"},
        "categories": {"support", "arcane", "shadow"},
        "deities": {"aelora", "none"},
        "weight": 1,  # default fallback
    },
    "drathian_clans": {
        "races": {"human", "draethar"},
        "categories": {"martial"},
        "deities": {"kaelen"},
        "weight": 0,
    },
    "thornwardens": {
        "races": {"elari", "vaelti"},
        "categories": {"primal"},
        "deities": {"thyra"},
        "weight": 0,
    },
    "keldaran_holds": {
        "races": {"korath", "human"},
        "categories": {"martial", "arcane"},
        "deities": {"aelora", "kaelen"},
        "weight": 0,
    },
    "marsh_kindred": {
        "races": {"vaelti", "thessyn"},
        "categories": {"shadow"},
        "deities": {"syrath"},
        "weight": 0,
    },
    "dawnsworn": {
        "races": {"human", "elari", "korath", "vaelti", "thessyn", "draethar"},
        "categories": {"divine"},
        "deities": {"orenthel"},
        "weight": 0,
    },
    "tidecallers": {
        "races": {"thessyn", "human"},
        "categories": {"primal", "arcane"},
        "deities": {"nythera"},
        "weight": 0,
    },
    "aelindran_diaspora": {
        "races": {"elari", "human"},
        "categories": {"arcane"},
        "deities": {"veythar"},
        "weight": 0,
    },
}
