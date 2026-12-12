# -*- coding: utf-8 -*-
from skidl import *

@subcircuit
def top():
    # Local nets
    GND = Net('GND')
    IN = Net('IN')
    OUT = Net('OUT')

    # Components
    C1 = Part('NO_LIB', 'C', value='10n', footprint='Capacitor_SMD:C_0603_1608Metric', ref='C1')
    R1 = Part('NO_LIB', 'R', value='1k', footprint='Resistor_SMD:R_0603_1608Metric', ref='R1')
    V1 = Part('NO_LIB', 'VSIN', value='AC 1', footprint='Simulation_SPICE:VSIN', ref='V1')


    # Connections
    GND += C1['2'], V1['2']
    IN += R1['1'], V1['1']
    OUT += C1['1'], R1['2']
    return
