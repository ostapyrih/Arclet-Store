"""Small original RGB332 icons for the four published games with no icon.

These are new drawings, not extractions from game assets. A publisher-owned
icon or an explicit removal always wins. New build reviews own their own icon.
"""

import base64

# These are Store-owned defaults, not build-review media. An SDK/ABI rebuild
# may change the review ID without changing the owner of the artwork.
ART = {
    # Bright bricks, a bounce and a paddle.
    "ardubreakout": ({"B": 0x05, "R": 0xE5, "O": 0xF0, "G": 0x7C, "W": 0xFF, "T": 0x1F}, (
        "BBBBBBBBBBBBBBBB",
        "BBBBBBBBBBBBBBBB",
        "BBRRRBRRRBRRRBBB",
        "BBRRRBRRRBRRRBBB",
        "BBBBBBBBBBBBBBBB",
        "BBOOOBOOOBOOOBBB",
        "BBOOOBOOOBOOOBBB",
        "BBBBBBBBBBBBBBBB",
        "BBGGGBGGGBBBBBBB",
        "BBGGGBGGGBBBBBBB",
        "BBBBBBBBBBBBWBBB",
        "BBBBBBBBBBBWBBBB",
        "BBBBBBBBBBBBBBBB",
        "BBBBBTTTTTTBBBBB",
        "BBBBBTTTTTTBBBBB",
        "BBBBBBBBBBBBBBBB",
    )),
    # An adventurer's sword against a moss-green field.
    "arduventure": ({"B": 0x04, "G": 0x0C, "L": 0xB6, "W": 0xFF, "Y": 0xF4, "H": 0x6C}, (
        "BBBBBBBBBBBBBBBB",
        "BBBBGGGGGGGGBBBB",
        "BBBGGGGGGGGGGBBB",
        "BBGGGGGGGGGGLWBB",
        "BBGGGGGGGGGLWWBB",
        "BBGGGGGGGGLWWGBB",
        "BBGGGGGGGLWWGGBB",
        "BBGGGGGGLWWGGGBB",
        "BBGGGGYLWWGGGGBB",
        "BBGGGGYYWGGGGGBB",
        "BBGGGGGYYGGGGGBB",
        "BBGGGGHHYYGGGGBB",
        "BBGGGHHGGYYGGGBB",
        "BBBYYHGGGGGGGBBB",
        "BBBYYGGGGGGGBBBB",
        "BBBBBBBBBBBBBBBB",
    )),
    # Lit windows on a blue city skyline.
    "microcity": ({"B": 0x26, "S": 0x1A, "H": 0x2F, "Y": 0xFC, "W": 0xFF, "G": 0x54}, (
        "BBBBBBBBBBBBBBBB",
        "BBBWWBBBBBBBBBBB",
        "BBWWWWBBBBBBBBBB",
        "BBBWWBBHHHBBBBBB",
        "BBBBBBBHHHBBBBBB",
        "BBBBBBBHYHBBBBBB",
        "BBHHHBBHHHBBSSBB",
        "BBHHHBBHYHBBSSBB",
        "BBHYHBBHHHBBYSBB",
        "BBHHHBBHYHBBSSBB",
        "BBHYHBBHHHBBYSBB",
        "BBHHHBBHYHBBSSBB",
        "GGGGGGGGGGGGGGGG",
        "SSSYSSSYSSSYSSSS",
        "SSSSSSSSSSSSSSSS",
        "BBBBBBBBBBBBBBBB",
    )),
    # A lit dungeon door with a luminous threshold.
    "tinydungeon": ({"B": 0x05, "S": 0x2E, "P": 0x4F, "L": 0x93, "R": 0xEC, "Y": 0xFC, "D": 0x24}, (
        "BBBBBBBBBBBBBBBB",
        "BBBBBSSSSSSBBBBB",
        "BBBSSLLLLLLSSBBB",
        "BBBSPPLLLLPPSBBB",
        "BBSPPBBBBBBPPSBB",
        "BBSPBBBBBBBBPSBB",
        "BBSPBRBBBBRBPSBB",
        "BBSPBYBBBBYBPSBB",
        "BBSPBDBBBBDBPSBB",
        "BBSPBDBBBBDBPSBB",
        "BBSPBBBBBBBBPSBB",
        "BBSPBBBDDBBBPSBB",
        "BBSPBBDDDDBBPSBB",
        "BBBPLLLLLLLLPBBB",
        "BBSSPPPPLPPPSSBB",
        "BBBBBBBBBBBBBBBB",
    )),
}


def default_icon(game_id):
    palette, rows = ART[game_id]
    if len(rows) != 16 or any(len(row) != 16 for row in rows):
        raise ValueError(f"{game_id}: fallback icon must be exactly 16×16")
    return base64.b64encode(bytes(palette[pixel] for row in rows for pixel in row)).decode("ascii")


def seed(catalog, listing_records):
    added = set()
    for game in catalog["games"]:
        game_id = game["id"]
        if (game.get("kind") not in (None, "", "game") or game_id not in ART
                or game.get("icon_base64")):
            continue
        listing = listing_records.get(game_id, {})
        if "icon" in listing.get("assets", {}) or "icon" in listing.get("removed_assets", []):
            continue
        game["icon_base64"] = default_icon(game_id)
        added.add(game_id)
    return added
