# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Symbols of parts that several boards share, each one with the document that gives its pins.

A pin number is the most expensive mistake of a schematic, and no check of KiCad sees it.  Drawn once here, a symbol is read
again by one person for all the boards.  `netlist.numbering_faults` also compares it with the stock symbol, when there is one.
"""
from .symbols import block, poly

# GPIO 0 to 47 of the RP2350B: pin of the package for each of them ("RP2350 Datasheet", figure 3, QFN-80).
GPIO_PINS = (77, 78, 79, 80, 1, 2, 3, 4, 6, 7, 8, 9, 11, 12, 13, 14, 16, 17, 18, 19, 20, 21, 22, 23, 25, 26, 27, 28, 36, 37,
             38, 39, 40, 42, 43, 44, 45, 46, 47, 48, 49, 52, 53, 54, 55, 56, 57, 58)
IOVDD_PINS = (5, 15, 24, 29, 41, 50, 60, 76)
DVDD_PINS = (10, 32, 51)


def rp2350b():
    """RP2350B with its supplies at the top, its signals in the order of their names on the right."""
    # Electrical types follow KiCad, so that its check stays meaningful: "power_in" must be fed, "input" must be driven.
    supply, logic, both = "power_in", "input", "bidirectional"
    # Names on the right in the order of the GPIO, not of the package: a person looks for "GPIO18", not for pin 18.
    pins = [(pin, f"GPIO{i}" + (f"/ADC{i - 40}" if i >= 40 else ""), 26, -72 + 3 * i, both)
            for i, pin in enumerate(GPIO_PINS)]
    # All supply pins are visible: KiCad hides most of them, and a forgotten one would not be seen on the paper.
    pins += [(pin, "IOVDD", -20 + 3 * i, -83, supply) for i, pin in enumerate(IOVDD_PINS)]
    pins += [(69, "QSPI_IOVDD", 4, -83, supply), (68, "USB_OTP_VDD", 7, -83, supply), (59, "ADC_AVDD", 12, -83, supply)]
    # The three DVDD pins take the 1.1 V back from the coil: the chip does not join them inside to its own regulator.
    pins += [(pin, "DVDD", 16 + 3 * i, -83, supply) for i, pin in enumerate(DVDD_PINS)]
    # Pin 81 is the pad under the package, the only ground of the chip: without solder there, it does not work.
    # Left side, in the order of the subjects of the sheet: core supply, debugger, memory, clock, USB.
    pins += [(61, "VREG_AVDD", -26, -70, supply), (64, "VREG_VIN", -26, -60, supply), (63, "VREG_LX", -26, -50, "power_out"),
             (62, "VREG_PGND", -26, -44, supply), (65, "VREG_FB", -26, -36, logic), (35, "RUN", -26, -32, logic),
             (33, "SWCLK", -26, -20, logic), (34, "SWDIO", -26, -16, both), (75, "~{QSPI_SS}", -26, 2, both),
             (71, "QSPI_SCLK", -26, 5, "output"), (72, "QSPI_SD0", -26, 8, both), (74, "QSPI_SD1", -26, 11, both),
             (73, "QSPI_SD2", -26, 14, both), (70, "QSPI_SD3", -26, 17, both), (30, "XIN", -26, 28, logic),
             (31, "XOUT", -26, 36, "output"), (67, "USB_DP", -26, 50, both), (66, "USB_DM", -26, 54, both),
             (81, "GND", 0, 77, supply)]
    return block("RP2350B_QFN80", "Dual core microcontroller, 48 GPIO, 8 analogue inputs, QFN-80", 24, -81, 75, pins)


def usblc6():
    """USB protection.  IO1 and IO2 go through the package: 1 and 6 are the same point, 3 and 4 as well (ST, USBLC6-2, figure 1)."""
    passive = "passive"
    return block("USBLC6_SOT23_6", "USB protection against electrostatic discharges, SOT-23-6", 6, -6, 6,
                 [(1, "IO1", -8, -2, passive), (3, "IO2", -8, 2, passive), (6, "IO1", 8, -2, passive),
                  (4, "IO2", 8, 2, passive), (5, "VBUS", 0, -8, passive), (2, "GND", 0, 8, passive)])


def flash_so8():
    """Serial flash memory.  All makers give these pins to this package."""
    supply, logic, both = "power_in", "input", "bidirectional"
    # Wires straight to the processor: the signals are in the order of its pins.
    return block("W25Q32_SO8", "32 Mbit serial flash memory, SO-8 150 mil", 8, -10, 11,
                 [(1, "~{CS}", 10, -7, logic), (6, "CLK", 10, -4, logic), (5, "IO0", 10, -1, both), (2, "IO1", 10, 2, both),
                  (3, "IO2", 10, 5, both), (7, "IO3", 10, 8, both), (8, "VCC", 0, -12, supply), (4, "GND", 0, 13, supply)])


def crystal_3225():
    """Crystal in a case with four pads.  Pins 2 and 4 are the metal case, on ground: the clock must not leave as a radio wave."""
    passive = "passive"
    # Drawing of a crystal: two electrodes, and their two wires.
    plates = [poly([(-2.0, 1.27), (2.0, 1.27)]), poly([(-2.0, -1.27), (2.0, -1.27)]),
              poly([(0, 1.27), (0, 2.54)]), poly([(0, -1.27), (0, -2.54)])]
    return block("CRYSTAL_3225", "Crystal, 3.2 x 2.5 mm: 1 and 3 crystal, 2 and 4 case", 3, -2, 2,
                 [(1, "", 0, -4, passive), (3, "", 0, 4, passive), (2, "", -5, -1, passive), (4, "", -5, 1, passive)],
                 ref="Y", graphics=plates)


def marked_coil():
    """Coil with a mark.  Its way round matters for the RP2350 (data sheet, 6.3.8): the mark goes to the output of the regulator."""
    passive = "passive"
    return block("COIL_MARKED", "Coil with a mark on pin 1", 4, -2, 2, [(1, "mark", -6, 0, passive), (2, "", 6, 0, passive)],
                 ref="L")
