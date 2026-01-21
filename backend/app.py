import os
import subprocess
import sys
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, File, UploadFile, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict
import uvicorn
import asyncio
from backend.scanner import scan_directory
from backend.tts_manager import get_voice_list, generate_audio_for_folder
from backend.video_manager import render_video_folder

app = FastAPI(title="# Video Creation App Backend\n# Forced Reload Trigger")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# State manager for websockets and tasks
class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}
        self.active_tasks: Dict[str, asyncio.Task] = {}

    async def connect(self, websocket: WebSocket, client_id: str):
        await websocket.accept()
        self.active_connections[client_id] = websocket

    def disconnect(self, client_id: str):
        if client_id in self.active_connections:
            del self.active_connections[client_id]
        # Also maybe cancel tasks? 
        # For now, we prefer explicit cancel.

    async def send_progress(self, client_id: str, message: str, percent: int):
        if client_id in self.active_connections:
            try:
                await self.active_connections[client_id].send_json({
                    "status": message,
                    "percent": percent
                })
            except:
                self.disconnect(client_id)
                
    def register_task(self, client_id: str, task: asyncio.Task):
         self.active_tasks[client_id] = task

    def unregister_task(self, client_id: str):
        if client_id in self.active_tasks:
            del self.active_tasks[client_id]
            
    async def cancel_task(self, client_id: str):
        if client_id in self.active_tasks:
            task = self.active_tasks[client_id]
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            del self.active_tasks[client_id]
            return True
        return False

manager = ConnectionManager()

# Models
class ScanRequest(BaseModel):
    path: str

class RenderRequest(BaseModel):
    folder_path: str
    voice: str
    resolution: str
    use_gpu: bool = True
    year: str = "2024" # Dummy
    overwrite: bool = True
    add_subtitles: bool = True
    highlight_words: bool = False
    cleanup: bool = True
    add_disclaimer: bool = False
    disclaimer_duration: int = 3
    image_mode: str = "loop"  # "loop" or "full"
    image_duration: int = 5  # Duration per image in loop mode
    client_id: str = "default" 

class StopRequest(BaseModel):
    client_id: str

# Routes
@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/api/browse")
def browse_folder():
    # Run independent script to avoid tkinter thread issues in uvicorn
    script_path = os.path.join(os.path.dirname(__file__), "dialog.py")
    try:
        result = subprocess.check_output([sys.executable, script_path], text=True)
        return {"path": result.strip()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/scan")
async def scan_folders(req: ScanRequest):
    if not os.path.exists(req.path):
        raise HTTPException(status_code=404, detail="Path not found")
    results = scan_directory(req.path)
    return {"folders": results}

@app.get("/api/voices")
async def list_voices():
    return await get_voice_list()

@app.post("/api/upload-disclaimer")
async def upload_disclaimer(folder_path: str = Form(...), file: UploadFile = File(...)):
    """Upload disclaimer image to a specific folder"""
    if not folder_path or not os.path.exists(folder_path):
        raise HTTPException(status_code=400, detail="Invalid folder path")
    
    # Validate file type
    if not file.content_type.startswith('image/'):
        raise HTTPException(status_code=400, detail="File must be an image")
    
    # Save as disclaimer.png in the folder
    disclaimer_path = os.path.join(folder_path, "disclaimer.png")
    
    try:
        contents = await file.read()
        with open(disclaimer_path, "wb") as f:
            f.write(contents)
        return {"status": "success", "path": disclaimer_path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str):
    await manager.connect(websocket, client_id)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(client_id)
        
@app.post("/api/stop")
async def stop_render(req: StopRequest):
    success = await manager.cancel_task(req.client_id)
    if success:
        # Give UI time to receive the message before next check
        await manager.send_progress(req.client_id, "Stopped by user", 0)
        return {"status": "stopped"}
    return {"status": "no_active_task"}

def has_visual_assets(folder_path: str) -> bool:
    """Check if folder has any visual assets (videos, images, or background)"""
    video_dir = os.path.join(folder_path, "videos")
    image_dir = os.path.join(folder_path, "images")
    
    try:
        background_files = [f for f in os.listdir(folder_path) if f.lower().startswith("background.") and f.lower().endswith(('.png', '.jpg', '.jpeg'))]
    except:
        background_files = []
    
    assets = []
    if os.path.isdir(video_dir):
        try:
            assets.extend([f for f in os.listdir(video_dir) if f.lower().endswith(('.mp4', '.mov', '.avi'))])
        except:
            pass
    if os.path.isdir(image_dir):
        try:
            assets.extend([f for f in os.listdir(image_dir) if f.lower().endswith(('.png', '.jpg', '.jpeg'))])
        except:
            pass
    if background_files:
        assets.extend(background_files)
    
    return len(assets) > 0

async def render_worker(req: RenderRequest):
    cid = req.client_id
    print(f"DEBUG: Starting render_worker for client {cid}...")
    try:
        # Progress callback wrapper
        async def report(msg, pct):
            print(f"DEBUG: [Progress {pct}%] {msg}")
            await manager.send_progress(cid, msg, pct)
            
        async def tts_report(msg, pct):
            # Map 0-100 to 0-30
            global_pct = int((pct / 100) * 30)
            print(f"DEBUG: [TTS Progress {pct}%] {msg}")
            await manager.send_progress(cid, msg, global_pct)

        await report("Initializing...", 0)
        
        # Validate visual assets exist
        print(f"DEBUG: Validating assets in {req.folder_path}")
        if not has_visual_assets(req.folder_path):
            print("ERROR: No visual assets found.")
            raise ValueError("No visual assets found. Please add images, videos, or a background file.")
        
        # Step 1: Generate Audio & Subs
        print("DEBUG: Entering Audio Generation step...")
        await report("Starting Audio Generation...", 1)
        audio_path, sub_path = await generate_audio_for_folder(
            req.folder_path, 
            req.voice, 
            overwrite=req.overwrite,
            progress_callback=tts_report
        )
        print(f"DEBUG: Audio step complete. Audio: {audio_path}, Subs: {sub_path}")
        
        await report("Audio Generated. Processing Visuals...", 30)
        
        # Step 2: Render Video
        print("DEBUG: Entering Video Rendering step...")
        output_file = await render_video_folder(
            req.folder_path, 
            audio_path, 
            sub_path, 
            req.resolution, 
            req.use_gpu,
            overwrite=req.overwrite,
            add_subtitles=req.add_subtitles,
            highlight_words=req.highlight_words,
            add_disclaimer=req.add_disclaimer,
            disclaimer_duration=req.disclaimer_duration,
            image_mode=req.image_mode,
            image_duration=req.image_duration,
            progress_callback=report
        )
        print(f"DEBUG: Video Render complete. Output: {output_file}")
        
        # Cleanup if requested
        if req.cleanup:
             print("DEBUG: Starting cleanup...")
             await report("Cleaning up assets...", 99)
             import shutil
             # Files to remove
             files_to_remove = [
                 audio_path,
                 sub_path, # final_subs.srt
                 os.path.join(req.folder_path, "subtitles.ass"),
                 os.path.join(req.folder_path, "word_timestamps.json"),
                 os.path.join(req.folder_path, "concat_list.txt")
             ]
             
             for f in files_to_remove:
                 if os.path.exists(f):
                     try: 
                         os.remove(f)
                         print(f"DEBUG: Removed {f}")
                     except Exception as e: 
                         print(f"DEBUG: Failed to remove {f}: {e}")
            
             # Folders
             processed_dir = os.path.join(req.folder_path, "processed_assets")
             temp_work_dir = os.path.join(req.folder_path, "process_temp")
             
             if os.path.exists(processed_dir):
                 try:
                     shutil.rmtree(processed_dir)
                     print(f"DEBUG: Removed dir {processed_dir}")
                 except Exception as e:
                     print(f"DEBUG: Failed to remove {processed_dir}: {e}")
                     
             if os.path.exists(temp_work_dir):
                 try:
                     shutil.rmtree(temp_work_dir)
                     print(f"DEBUG: Removed dir {temp_work_dir}")
                 except Exception as e:
                     print(f"DEBUG: Failed to remove {temp_work_dir}: {e}")
        
        print(f"DEBUG: render_worker finished successfully for {cid}")
        await report("Complete!", 100)
        return {"status": "success", "output_file": output_file}
    except asyncio.CancelledError:
        print(f"Task {cid} cancelled.")
        await manager.send_progress(cid, "Cancelled", 0)
        raise
    except Exception as e:
        print(f"Render error: {e}")
        await manager.send_progress(cid, f"Error: {str(e)}", 0)
        raise
    finally:
        print(f"DEBUG: Unregistering task for client {cid}")
        manager.unregister_task(cid)

@app.post("/api/render")
async def render_video(req: RenderRequest):
    # Check if already running?
    if req.client_id in manager.active_tasks:
        raise HTTPException(status_code=400, detail="Already rendering")

    # Create task
    task = asyncio.create_task(render_worker(req))
    manager.register_task(req.client_id, task)
    
    # We detach the task so the HTTP request returns immediately
    # The client will listen to WS for updates
    return {"status": "started"}

# Mount static files for frontend
frontend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
app.mount("/static", StaticFiles(directory=frontend_dir, html=True), name="static")

@app.get("/")
async def read_root():
    return FileResponse(os.path.join(frontend_dir, "index.html"))

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9000)
