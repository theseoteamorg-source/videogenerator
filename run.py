import uvicorn
import webbrowser
import os
import sys
import threading
import time

def start_server():
    # Make sure we are in the right directory or path is added
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    from backend.app import app
    uvicorn.run(app, host="127.0.0.1", port=9000, log_level="info")

def open_browser():
    # Wait for server to start
    time.sleep(2)
    webbrowser.open("http://127.0.0.1:9000/static/index.html")

if __name__ == "__main__":
    # We need to mount the frontend static files in the backend app first!
    # I'll update backend/app.py to mount static files properly before running.
    # Actually, let's just do it here or update app.py?
    # Updating app.py is cleaner.
    
    print("Starting Video Creator App...")
    
    # Start browser thread
    threading.Thread(target=open_browser).start()
    
    # Start server
    start_server()
