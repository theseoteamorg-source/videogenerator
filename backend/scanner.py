import os
from typing import List, Dict
from backend.utils import natural_sort_key

def scan_directory(base_path: str) -> List[Dict]:
    """
    Recursively scans for folders containing a 'script.txt'.
    Returns a list of dicts with folder details and asset status.
    """
    valid_folders = []
    
    print(f"DEBUG: Scanning directory: {base_path}")
    base_path = os.path.normpath(base_path)
    
    print(f"DEBUG: Scanning directory (Depth 1): {base_path}")
    base_path = os.path.normpath(base_path)
    
    # Only look at immediate subdirectories of the selected folder
    try:
        subdirs = [os.path.join(base_path, d) for d in os.listdir(base_path) if os.path.isdir(os.path.join(base_path, d))]
        subdirs.sort(key=natural_sort_key)
    except Exception as e:
        print(f"DEBUG: Error listing directory: {e}")
        return []

    for root in subdirs:
        folder_name = os.path.basename(root)
        files = os.listdir(root)
        
        # DEBUG
        # print(f"DEBUG: Checking {root}")

        # Criteria: Has script.txt OR Folder name starts with "Video" (case-insensitive)
        has_script = "script.txt" in files
        is_video_folder = folder_name.lower().startswith("video")
        
        if has_script or is_video_folder:
            print(f"DEBUG: MATCH FOUND: {root}")
            assets = {
                "script": has_script,
                "audio": False,
                "background": False,
                "videos": False,
                "images": False,
                "disclaimer": False
            }
            
            # Check for audio.mp3 (case-insensitive)
            for f in files:
                if f.lower() == "audio.mp3":
                    assets["audio"] = True
                    break
            
            # Check for disclaimer image (case-insensitive)
            for f in files:
                if f.lower().startswith("disclaimer.") and f.lower().endswith(('.png', '.jpg', '.jpeg')):
                    assets["disclaimer"] = True
                    break
            
            # Check for background
            for f in files:
                if f.lower().startswith("background.") and f.lower().endswith(('.png', '.jpg', '.jpeg')):
                    assets["background"] = True
                    break
            
            # Check for videos/images folders inside this project folder
            # We assume assets are inside 'videos' and 'images' subdirs of the project folder
            videos_path = os.path.join(root, "videos")
            if os.path.isdir(videos_path) and len(os.listdir(videos_path)) > 0:
                assets["videos"] = True
                
            images_path = os.path.join(root, "images")
            if os.path.isdir(images_path) and len(os.listdir(images_path)) > 0:
                assets["images"] = True

            # Check for existing video output (case-insensitive, folder_name.mp4)
            video_output_name = f"{folder_name}.mp4"
            assets["video_output"] = False
            for f in files:
                if f.lower() == video_output_name.lower():
                    assets["video_output"] = True
                    break

            # Determine Status - Two-part validation
            # Part 1: Script OR Audio must exist
            # Part 2: Background OR Videos OR Images must exist
            has_audio_source = assets["script"] or assets["audio"]
            has_visual_assets = assets["background"] or assets["videos"] or assets["images"]
            
            status = "Ready"
            if assets.get("video_output"):
                status = "Already Created"
            elif not has_audio_source and not has_visual_assets:
                status = "Missing Script/Audio & Visuals"
            elif not has_audio_source:
                status = "Missing Script/Audio"
            elif not has_visual_assets:
                status = "Missing Visuals"
            
            valid_folders.append({
                "path": root,
                "name": folder_name,
                "assets": assets,
                "status": status
            })
            
    # Final robust natural sort by name
    valid_folders.sort(key=lambda x: natural_sort_key(x['name']))
    print(f"DEBUG: Scan complete. Found {len(valid_folders)} folders.")
    return valid_folders
