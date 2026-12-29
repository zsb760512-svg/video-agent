def unique(tags: list[str]) -> list[str]:
    """Keep the first occurrence of each tag."""
    return list(dict.fromkeys(tags))

steps = ["build", "test", "build", "ship", "test"]
print(unique(steps))
