"""Folder picker and move question for the C3XL receiver. Prints one JSON line: {"folder": ..., "move": bool} or null."""
import json
import sys
import tkinter as tk
from tkinter import filedialog, messagebox


def main() -> None:
  current = sys.argv[1]
  root = tk.Tk()
  root.withdraw()
  root.attributes("-topmost", True)
  new = filedialog.askdirectory(parent=root, initialdir=current, title="Choose the drives folder")
  if not new:
    print(json.dumps(None))
    return
  text = ("Move the drives already saved in:\n" + current + "\n\nto:\n" + new + "\n\n"
          "Yes = move them now\nNo = keep them where they are; only new drives go to the new folder\n"
          "Cancel = change nothing")
  answer = messagebox.askyesnocancel("C3XL receiver", text, parent=root)
  if answer is None:
    print(json.dumps(None))
    return
  print(json.dumps({"folder": new, "move": bool(answer)}))


if __name__ == "__main__":
  main()
