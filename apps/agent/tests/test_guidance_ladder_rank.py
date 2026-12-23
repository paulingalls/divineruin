from guidance_ladder import rank_objectives


def test_ranked_objectives():
    here = "accord_guild_hall"
    rows = [
        ("local-main-a", here, "main", 3),
        ("local-main-b", here, "main", 3),
        ("local-main-middle", here, "main", 2),
        ("local-side-recent", here, "side", 3),
        ("local-side-old", here, "side", 1),
        ("local-side-legacy", here, "side", None),
        ("remote-main-recent", "millhaven", "main", 3),
        ("remote-side-recent", "millhaven", "side", 3),
    ]
    quests = [
        {
            "quest_id": quest_id,
            "quest_name": quest_id,
            "type": kind,
            "updated_at": f"2026-11-0{day}T00:00:00+00:00" if day else None,
            "current_stage": 1,
            "stages": [
                {"id": "finished", "objective": "finished", "target_location_id": "elsewhere"},
                {"id": quest_id, "objective": quest_id, "target_location_id": target},
            ],
        }
        for quest_id, target, kind, day in reversed(rows)
    ]
    assert [objective.stage["id"] for objective in rank_objectives(quests, here, {})] == [row[0] for row in rows]
    assert rank_objectives([], here, {}) == []
