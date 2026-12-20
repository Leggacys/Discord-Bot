def normalize_game_name(name: str) -> str:
    """Match names that differ only by case, spacing or trademark signs."""
    for symbol in "™®©":
        name = name.replace(symbol, "")

    return " ".join(name.split()).casefold()
