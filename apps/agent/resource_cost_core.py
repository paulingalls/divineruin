"""Admission rules for loaded Focus and Stamina pools."""


def pool_refusal(player: dict, pool_name: str, cost: int, *, label: str) -> str | None:
    pool = player.get(pool_name) or {}
    current = pool.get("current", 0)
    if cost <= 0:
        return None
    title = pool_name.capitalize()
    if "current" not in pool:
        sentence_label = label[:1].upper() + label[1:]
        return f"{sentence_label} costs {title} but you have no {title} pool."
    if cost > current:
        return f"Not enough {title} for {label}: costs {cost}, you have {current}."
    return None
