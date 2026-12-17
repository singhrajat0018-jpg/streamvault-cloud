"""Pure playlist ordering / looping logic — unit-tested without FFmpeg."""
import random

def ordered_media_ids(items, shuffle=False, seed=None):
    """items: list of dicts {media_id, position, repeat_count}. Returns expanded order."""
    ordered = sorted(items, key=lambda i: i["position"])
    if shuffle:
        rnd = random.Random(seed)
        rnd.shuffle(ordered)
    out = []
    for it in ordered:
        out.extend([it["media_id"]] * max(1, int(it.get("repeat_count") or 1)))
    return out

def next_index(current_index: int, count: int, loop: bool):
    """Next index, or None when a non-looping playlist ends. Looping wraps to 0."""
    if count <= 0: return None
    nxt = current_index + 1
    if nxt >= count:
        return 0 if loop else None
    return nxt

def concat_list(media_paths):
    """FFmpeg concat demuxer file content. Paths are server-generated storage keys."""
    lines = []
    for p in media_paths:
        esc = p.replace("'", "'\\''")
        lines.append(f"file '{esc}'")
    return "\n".join(lines) + "\n"

def build_playback_sequence(items, loop=True, shuffle=False, seed=None):
    seq = ordered_media_ids(items, shuffle=shuffle, seed=seed)
    return {"sequence": seq, "loop": loop, "length": len(seq),
            "wrapped_index_after_end": next_index(len(seq) - 1, len(seq), loop) if seq else None}
