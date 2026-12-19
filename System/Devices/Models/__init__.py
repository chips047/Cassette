from __future__ import annotations

from System.Devices.Base import DeviceConfig

from System.Devices.Models.Phone1          import PHONE1
from System.Devices.Models.Phone2          import PHONE2
from System.Devices.Models.Phone3          import PHONE3
from System.Devices.Models.Phone2a         import PHONE2A
from System.Devices.Models.Phone3a         import PHONE3A
from System.Devices.Models.Phone4a         import PHONE4A
from System.Devices.Models.Phone4b         import PHONE4B
from System.Devices.Models.Phone4aPro      import PHONE4APRO

DEVICES = {
    "PHONE1":      PHONE1,
    "PHONE2":      PHONE2,
    "PHONE3":      PHONE3,
    "PHONE2A":     PHONE2A,
    "PHONE3A":     PHONE3A,
    "PHONE4A":     PHONE4A,
    "PHONE4B":     PHONE4B,
    "PHONE4APRO":  PHONE4APRO
}

ALL_MODEL_SHORT_NAMES = [
    configuration.short_name
    for configuration in DEVICES.values()
]

for configuration in DEVICES.values():
    existing_variants = set(configuration.port_variants)

    for short_name in ALL_MODEL_SHORT_NAMES:
        if short_name != configuration.short_name and short_name not in existing_variants:
            configuration.port_variants.append(short_name)

NUMBER_TO_CODE = {
    configuration.short_name: code_name
    for code_name, configuration in DEVICES.items()
}

PORT_MAPS = {
    code_name: {"to": configuration.port_map}
    for code_name, configuration in DEVICES.items()
    if configuration.port_map
}