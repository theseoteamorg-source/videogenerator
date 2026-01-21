import tkinter
from tkinter import filedialog
import sys

def pick_folder():
    try:
        root = tkinter.Tk()
        root.withdraw()  # Hide main window
        # Calculate center of screen
        
        # Make sure it's on top
        root.attributes("-topmost", True)
        
        folder = filedialog.askdirectory(title="Select Video Project Folder")
        
        # Print directory to stdout so parent process can read it
        # Avoid printing newline to make reading easier
        if folder:
            sys.stdout.write(folder)
            sys.stdout.flush()
    except Exception as e:
        pass

if __name__ == "__main__":
    pick_folder()
