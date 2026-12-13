def _crafting_outcome(npc_id):
    return {
        "tier": "success",
        "narrative_context": {
            "tier": "success",
            "roll": 18,
            "dc": 11,
            "recipe_name": "Iron Sword",
            "npc_id": npc_id,
        },
        "decision_options": [{"id": "keep", "label": "Keep it"}],
    }


def _training_outcome(mentor_id):
    return {
        "tier": "breakthrough",
        "stat_gains": {"strength": 1},
        "narrative_context": {
            "tier": "breakthrough",
            "roll": 20,
            "dc": 13,
            "training_stat": "strength",
            "training_skill": None,
            "mentor_id": mentor_id,
        },
        "decision_options": [{"id": "rest", "label": "Rest"}],
    }
