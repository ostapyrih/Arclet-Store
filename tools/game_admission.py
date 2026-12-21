"""Generated from Arclet-SDK sdk/compatibility.json by tools/export_game_admission.py. Do not edit."""

POLICY = {
  "base_os": 512,
  "interfaces": {
    "1": {
      "256": 512
    },
    "10": {
      "256": 512
    },
    "11": {
      "256": 512
    },
    "12": {
      "256": 512
    },
    "13": {
      "256": 512
    },
    "14": {
      "256": 512
    },
    "15": {
      "256": 512
    },
    "16": {
      "256": 512
    },
    "2": {
      "256": 512
    },
    "3": {
      "256": 512
    },
    "4": {
      "256": 512
    },
    "5": {
      "256": 512
    },
    "6": {
      "256": 512
    },
    "7": {
      "256": 512
    },
    "8": {
      "256": 512
    },
    "9": {
      "256": 512
    }
  },
  "native_abi": [
    1,
    0
  ],
  "preferred_sdk": "0.2.0",
  "schema": 1,
  "supported_sdks": [
    "0.2.0",
    "0.2.1"
  ]
}
CURRENT_SDK = POLICY["preferred_sdk"]
ABI_TEXT = ".".join(map(str, POLICY["native_abi"]))

def require_sdk(pin):
    if not isinstance(pin, str) or pin not in POLICY["supported_sdks"]:
        versions = " or ".join(POLICY["supported_sdks"])
        raise ValueError(f"New uploads require game SDK {versions} (Arclet ABI {ABI_TEXT}). "
                         "Rebuild and upload the new .arc.")


def check(pin, abi, minimum, floor, required_interfaces):
    require_sdk(pin)
    if tuple(abi) != tuple(POLICY["native_abi"]):
        raise ValueError(f"package ABI {'.'.join(map(str, abi))} is not {ABI_TEXT}; rebuild with Arclet SDK {CURRENT_SDK}")
    # Pack version fields the same way as the wire format, preserving order.
    def packed(v):
        return v[0] << 16 | v[1] << 8 | v[2]
    first = POLICY["base_os"]
    for ident, requested in required_interfaces:
        available = POLICY["interfaces"].get(str(ident), {})
        versions = [int(v) for v in available if int(v) >> 8 == requested >> 8 and int(v) >= requested]
        if not versions:
            raise ValueError(f"unsupported required Arclet interface {ident} ({requested >> 8}.{requested & 255})")
        first = max(first, available[str(min(versions))])
    if packed(floor) < first or packed(minimum) < packed(floor):
        raise ValueError("invalid minimum Arclet OS version or compatibility floor")
