# Veridian Field Sensor Firmware Brief

## Section 1: Radio Schedule
Soil probe nodes transmit LoRaWAN uplink packets every 300 seconds in low-power duty mode.
Factory volumetric moisture calibration applies a fixed +1.8 percent baseline offset.

## Section 2: Packet Integrity
Payload frames append a standard CRC-16 checksum computed with generator polynomial 0x8005.
