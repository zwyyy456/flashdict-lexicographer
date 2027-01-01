"""Pack physical turns without changing logical group IDs or per-word checkpoints."""


def capacity(senses):
    for upper, count in ((2, 30), (5, 20), (10, 12), (20, 6)):
        if senses <= upper:
            return count
    return 3


def portions(items, measure, *, max_chars=60000):
    """Bound the largest task and aggregate text. Never truncate a single word."""
    group, size, limit = [], 0, 30
    # Keep short tasks together even when the frozen list is randomized.
    measured = [(item, *measure(item)) for item in items]
    for item, senses, chars in sorted(measured, key=lambda row: -capacity(row[1])):
        cap = capacity(senses)
        if group and (len(group) >= min(limit, cap) or size + chars > max_chars):
            yield group
            group, size, limit = [], 0, 30
        group.append(item)
        size += chars
        limit = min(limit, cap)
    if group:
        yield group
