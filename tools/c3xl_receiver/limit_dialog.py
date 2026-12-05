"""Size-limit question for the C3XL receiver. Prints one JSON line: the limit in GB (0 = no limit) or null if cancelled."""
import json
import sys
import tkinter as tk
from tkinter import simpledialog


def main() -> None:
  try:
    current = float(sys.argv[1])
  except (IndexError, ValueError):
    current = 0.0
  root = tk.Tk()
  root.withdraw()
  root.attributes("-topmost", True)
  value = simpledialog.askfloat(
    "C3XL receiver",
    "\n".join(["Largest size of the drives folder, in GB (0 = no limit).",
              "Receiving pauses by itself when the folder reaches it",
              "and resumes when there is room again."]),
    initialvalue=current, minvalue=0.0, maxvalue=1_000_000.0, parent=root)
  print(json.dumps(value))


if __name__ == "__main__":
  main()
