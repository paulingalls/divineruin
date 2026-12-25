"""Quest presentation and decisions for players without a companion."""

from livekit.agents.llm import ToolError

from companion_refusal import get_companion_refusal

COMPANION_SHARE = "show_companion"


def decision_options(condition: dict, *, companion_refused: bool) -> dict:
    options = condition["options"]
    if companion_refused:
        return {key: option for key, option in options.items() if key != COMPANION_SHARE}
    return options


# Solo text for a stage whose authored copy assumes a companion. It lives here, not in
# quests.json, by the story's no-content-edit ruling. `authored` pins the options and
# text it was written against, so a content edit fails the content-validation test instead of
# leaving a stale solo copy.
SOLO_STAGE_TEXT = {
    ("greyvale_anomaly", "stage_artifact_choice"): {
        "options": frozenset({"keep_artifact", COMPANION_SHARE}),
        "authored": (
            "Decide whether to keep the artifact secret or show it to your companion.",
            (
                "The tablet warms your hand. Your companion has gone quiet.",
                "Take a breath. Think about who you want to know what we found.",
                "Decide whether to keep the tablet secret or show it to your companion.",
            ),
        ),
        "objective": "Decide what to do with the artifact.",
        "hints": ["The tablet warms your hand.", "", "Decide what to do with the artifact."],
    },
}


def project_quest_without_companion(quest: dict) -> dict:
    quest_id = quest["quest_id"] if "quest_id" in quest else quest["id"]
    stages = []
    projected = quest
    for stage in quest["stages"]:
        condition = stage.get("completion_conditions", {})
        options = condition.get("options", {})
        solo = SOLO_STAGE_TEXT.get((quest_id, stage["id"]))
        if solo is None:
            if COMPANION_SHARE in options:
                raise RuntimeError(f"{quest_id}.{stage['id']} offers {COMPANION_SHARE} but has no SOLO_STAGE_TEXT")
            stages.append(stage)
            continue
        authored = (stage.get("objective"), tuple(quest.get("global_hints", {}).get(stage["id"], ())))
        if set(options) != solo["options"] or authored != solo["authored"]:
            raise RuntimeError(
                f"SOLO_STAGE_TEXT for {quest_id}.{stage['id']} was written against other authored options or text; "
                "rewrite its solo copy"
            )
        stage = {
            **stage,
            "objective": solo["objective"],
            "completion_conditions": {**condition, "options": decision_options(condition, companion_refused=True)},
        }
        projected = {**projected, "global_hints": {**projected["global_hints"], stage["id"]: list(solo["hints"])}}
        stages.append(stage)
    return {**projected, "stages": stages} if projected is not quest else quest


def quests_for_player(player: dict | None, quests: list[dict]) -> list[dict]:
    if player is not None and get_companion_refusal(player) is not None:
        return [project_quest_without_companion(quest) for quest in quests]
    return quests


def decision_option(condition: dict, option_id: str | None, *, companion_refused: bool = False) -> dict | None:
    if condition.get("type") != "decision_made":
        if option_id is not None:
            raise ToolError("This stage is not a decision; omit option_id.")
        return None
    if option_id not in condition["options"]:
        options = decision_options(condition, companion_refused=companion_refused)
        raise ToolError(f"Choose option_id for {condition['decision']}. Valid options: {', '.join(options)}.")
    if companion_refused and option_id == COMPANION_SHARE:
        raise ToolError("The player declined their companion and cannot show them the artifact.")
    return condition["options"][option_id]
