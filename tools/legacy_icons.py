"""Small original RGB332 icons for the four published games with no icon.

These are new drawings, not extractions from game assets. A publisher-owned
icon or an explicit removal always wins. New build reviews own their own icon.
"""

import base64

# Only seed the initial public records: a later approved full release owns its
# media, even when it deliberately has no icon.
BOUNDARIES = {"ardubreakout": 0, "arduventure": 0, "microcity": 3, "tinydungeon": 5}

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
    for game in catalog["games"]:
        game_id = game["id"]
        if (game.get("kind", "game") != "game" or game_id not in ART or game.get("icon_base64")
                or game.get("review_id", 0) > BOUNDARIES[game_id]):
            continue
        listing = listing_records.get(game_id)
        if (listing and game.get("listing_review_id") == listing["id"]
                and "icon" in listing.get("removed_assets", [])):
            continue
        game["icon_base64"] = default_icon(game_id)
