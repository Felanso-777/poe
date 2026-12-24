"""Double-click to start the local services manager without a terminal."""
import subprocess
import sys
from pathlib import Path
from tkinter import messagebox

root = Path(__file__).resolve().parent
try:
    for folder in (root / ".venv", root.parent / "venv"):
        interpreter = folder / "Scripts/pythonw.exe"
        if interpreter.is_file():
            if Path(sys.prefix).resolve() != folder:
                subprocess.Popen([str(interpreter), str(root / "scripts/blockchain_manager_gui.py")],
                                 cwd=root)
                sys.exit()
            break
    from scripts.blockchain_manager_gui import main
    main()
except (ImportError, OSError) as exc:
    messagebox.showerror("Cannot start manager", f"{exc}\nCheck Python and requirements.txt.")
