"""
snjvirtual/sunnypilot: the C3XL layer. The C3XL is a comma-three-class board (same SoC and road cameras as the comma
3X, an SPI panda of the tres class) without a cabin camera, a modem, an amplifier/speaker or an RTC battery. It runs
Mr-One's AGNOS (launch_env.sh) and is presented to openpilot as a comma 3X (launch_chffrplus.sh: c3xl_identity);
C3XL=1 marks the board for the code below.
"""
import os

IS_C3XL = os.environ.get("C3XL") == "1"
