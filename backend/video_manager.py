import os
import asyncio
import re
import shutil
from backend.utils import natural_sort_key

async def render_video_folder(folder_path, audio_path, sub_path, resolution, use_gpu, overwrite=True, add_subtitles=True, highlight_words=False, add_disclaimer=False, disclaimer_duration=3, image_mode="loop", image_duration=5, progress_callback=None):
    # 1. Gather Assets
    if progress_callback: await progress_callback("Analyzing Assets...", 5)
    
    folder_name = os.path.basename(os.path.normpath(folder_path))
    output_filename = f"{folder_name}.mp4"
    output_path = os.path.join(folder_path, output_filename)
    
    video_dir = os.path.join(folder_path, "videos")
    image_dir = os.path.join(folder_path, "images")
    background_files = [f for f in os.listdir(folder_path) if f.lower().startswith("background.")]
    
    # Check for disclaimer image (case-insensitive)
    # First check in project folder, then check in parent workspace folder
    disclaimer_file = None
    if add_disclaimer:
        # Check project folder first
        for f in os.listdir(folder_path):
            if f.lower().startswith("disclaimer.") and f.lower().endswith(('.png', '.jpg', '.jpeg')):
                disclaimer_file = os.path.join(folder_path, f)
                break
        
        # If not found in project folder, check parent workspace folder
        if not disclaimer_file:
            parent_folder = os.path.dirname(folder_path)
            if os.path.exists(parent_folder):
                for f in os.listdir(parent_folder):
                    if f.lower().startswith("disclaimer.") and f.lower().endswith(('.png', '.jpg', '.jpeg')):
                        # Found in workspace, copy to project folder
                        workspace_disclaimer = os.path.join(parent_folder, f)
                        project_disclaimer = os.path.join(folder_path, "disclaimer.png")
                        try:
                            import shutil
                            shutil.copy2(workspace_disclaimer, project_disclaimer)
                            disclaimer_file = project_disclaimer
                            break
                        except:
                            pass
    
    try:
        duration = await get_duration_async(audio_path)
        if duration <= 0: raise ValueError("Invalid audio duration")

        res_map = {
            "720p": "1280:720",
            "1080p": "1920:1080",
            "1440p": "2560:1440",
            "4k": "3840:2160"
        }
        scale_filter = res_map.get(resolution, "1920:1080")
        
        assets = []
        if os.path.isdir(video_dir):
            v_files = [os.path.join(video_dir, f) for f in os.listdir(video_dir) if f.lower().endswith(('.mp4', '.mov', '.avi'))]
            v_files.sort(key=natural_sort_key)
            assets.extend(v_files)
        if os.path.isdir(image_dir):
            i_files = [os.path.join(image_dir, f) for f in os.listdir(image_dir) if f.lower().endswith(('.png', '.jpg', '.jpeg'))]
            i_files.sort(key=natural_sort_key)
            assets.extend(i_files)
        if not assets and background_files:
            assets.append(os.path.join(folder_path, background_files[0]))
        if not assets: raise ValueError("No visual assets found")
            
        concat_list_path = os.path.join(folder_path, "concat_list.txt")
        processed_dir = os.path.join(folder_path, "processed_assets")
        os.makedirs(processed_dir, exist_ok=True)
        
        normalized_files = []
        current_dur = 0.0
        loop_idx = 0
        
        # Check overwrite for normalization
        # If overwrite=False and concat_list exists, we might try to reuse it?
        # Better: check if processed_dir is populated. For simplicity, we just check if concat_list exists and has content.
        skip_normalization = False
        if not overwrite and os.path.exists(concat_list_path) and os.path.getsize(concat_list_path) > 0:
             if progress_callback: await progress_callback("Found existing assets. Skipping processing...", 40)
             skip_normalization = True
        

        if not skip_normalization:
            # Part 1: Normalization (10-50%)
            try:
                # Semaphore to limit concurrent FFmpeg processes (avoid VRAM/CPU spikes)
                # 4-6 is usually a safe bet for modern GPUs
                sem = asyncio.Semaphore(4)

                async def process_clip(asset_path, out_p, duration_val, is_video_clip, clip_idx_label, total_count):
                    async with sem:
                        w, h = scale_filter.split(':')
                        # Use GPU encoder for intermediate clips if enabled
                        # Note: libx264 is very fast for short clips, but NVENC is better for consistency if user wants "max GPU"
                        vcodec_inter = "h264_nvenc" if use_gpu else "libx264"
                        preset_inter = "p1" if use_gpu else "ultrafast" # p1 is fastest NVENC preset
                        
                        cmd = ["ffmpeg", "-y", "-hwaccel", "auto"]
                        if not is_video_clip:
                            cmd.extend(["-loop", "1", "-r", "25", "-i", asset_path, "-t", str(duration_val)])
                        else:
                            cmd.extend(["-i", asset_path])
                            
                        cmd.extend([
                            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2", 
                            "-c:v", vcodec_inter, "-preset", preset_inter, "-pix_fmt", "yuv420p", "-an", out_p
                        ])
                        
                        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                        await proc.wait()
                        
                        if not os.path.exists(out_p) or os.path.getsize(out_p) == 0:
                            raise RuntimeError(f"FFmpeg failed to create clip: {out_p}")
                        
                        # Update progress
                        pct_norm = 10 + int((clip_idx_label / total_count) * 40)
                        if progress_callback: 
                             label = f"Clip {clip_idx_label}/{total_count}"
                             await progress_callback(f"Preparing {label}...", pct_norm)

                # Collect all preparation tasks
                prep_tasks = []
                
                # 1. Disclaimer
                if disclaimer_file and os.path.exists(disclaimer_file):
                    fname = f"norm_disclaimer.mp4"
                    out_p = os.path.join(processed_dir, fname)
                    normalized_files.append(out_p)
                    prep_tasks.append(process_clip(disclaimer_file, out_p, disclaimer_duration, False, 1, 1)) # Dummy counts for now

                # 2. Images/Videos
                images = [a for a in assets if a.lower().endswith(('.png', '.jpg', '.jpeg'))]
                
                if image_mode == "full" and images:
                    num_images = len(images)
                    duration_per_image = duration / num_images if num_images > 0 else 5.0
                    for idx, img in enumerate(images):
                        fname = f"norm_{len(normalized_files):04d}.mp4"
                        out_p = os.path.join(processed_dir, fname)
                        normalized_files.append(out_p)
                        prep_tasks.append(process_clip(img, out_p, duration_per_image, False, idx + 1, num_images))
                else:
                    items_to_process = []
                    temp_dur = 0.0
                    l_idx = 0
                    while temp_dur < duration:
                        asset = assets[l_idx % len(assets)]
                        l_idx += 1
                        is_vid = asset.lower().endswith(('.mp4', '.mov', '.avi'))
                        added = await get_duration_async(asset) if is_vid else float(image_duration)
                        items_to_process.append((asset, is_vid, added))
                        temp_dur += added
                        if temp_dur > duration + 5: break
                    
                    total_p = len(items_to_process)
                    for idx, (asset, is_vid, added) in enumerate(items_to_process):
                        fname = f"norm_{len(normalized_files):04d}.mp4"
                        out_p = os.path.join(processed_dir, fname)
                        normalized_files.append(out_p)
                        prep_tasks.append(process_clip(asset, out_p, added, is_vid, idx + 1, total_p))

                # Update disclaimer task with real total if it exists
                if prep_tasks and disclaimer_file:
                    # Minor adjustment to labels if needed, but simple index is fine
                    pass

                # Run all preparation tasks in parallel
                if prep_tasks:
                    await asyncio.gather(*prep_tasks)

                with open(concat_list_path, "w", encoding="utf-8") as f:
                    for nf in normalized_files:
                        line = "file '" + nf.replace(os.sep, '/') + "'" + os.linesep
                        f.write(line)

            except asyncio.CancelledError:
                raise

        # Part 2: Final Render (50-100%)
        # Note: sub_path is guaranteed to exist by tts_manager (even if blank)
            
        # Debug: Check if we can read it and what's in it
        try:
            file_size = os.path.getsize(sub_path)
            print(f"DEBUG: Subtitle file size: {file_size} bytes")
            
            with open(sub_path, 'r', encoding='utf-8') as f:
                head = f.read(500)
            print(f"DEBUG: Subtitle Header (first 500 chars):\n{head!r}")
            
            if file_size == 0 or not head.strip():
                print("WARNING: Subtitle file is empty using fallback default.")
                with open(sub_path, 'w', encoding='utf-8') as f:
                     # valid minimal srt
                     f.write("1\n00:00:00,000 --> 00:00:01,000\n[No Audio Info]\n\n")
        except Exception as e:
            raise RuntimeError(f"Python failed to read subtitle file: {e}")

        # Part 2: Final Render (50-100%)
        
        ass_filename = "subtitles.ass"
        ass_path = os.path.join(folder_path, ass_filename)
        
        if add_subtitles:
            # Step 2a: Convert SRT to ASS (Mandatory now if adding subtitles)
            if progress_callback: await progress_callback("Processing Subtitles...", 45)
            
            # Step 2a: Generate Fancy ASS Subtitles (Karaoke / sliding window style)
            if progress_callback: await progress_callback("Generating Styled Captions...", 45)
            
            # Check for JSON words file
            words_json_path = os.path.join(folder_path, "word_timestamps.json")
            has_json = os.path.exists(words_json_path)
            
            if has_json:
                import json
                try:
                    with open(words_json_path, 'r', encoding='utf-8') as f:
                        word_events = json.load(f)
                except:
                    print("DEBUG: Failed to load json, falling back to simple conversion")
                    word_events = []
            else:
                word_events = []

            if word_events:
                # Header
                # Style Update:
                # Alignment=2 (Bottom Center)
                # MarginV=50
                # PrimaryColour=&H0000FFFF (Yellow)
                # OutlineColour=&H00000000 (Black Stroke)
                # BorderStyle=1 (Outline, no box)
                # Outline=3 (Thick stroke)
                ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,65,&H0000FFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,0,2,10,10,50,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
                ass_events = []
                
                def format_ass_time(s):
                    # H:MM:SS.cs
                    h = int(s // 3600)
                    m = int((s % 3600) // 60)
                    sec = int(s % 60)
                    cs = int((s % 1) * 100)
                    return f"{h}:{m:02}:{sec:02}.{cs:02}"

                # Paging logic (Max 5 words per view)
                # We iterate in chunks of 5
                chunk_size = 5
                
                for i in range(0, len(word_events), chunk_size):
                    chunk = word_events[i : i + chunk_size]
                    if not chunk: continue
                    
                    start_t = chunk[0]['start']
                    end_t = chunk[-1]['end']
                    
                    if highlight_words:
                        # Karaoke style: {\k<duration_in_cs>}text
                        line_text = ""
                        current_time = start_t
                        for w_idx, w in enumerate(chunk):
                            w_text = w['text'].upper().strip()
                            w_start = w['start']
                            w_end = w['end']
                            
                            # Duration in centiseconds
                            dur_cs = int(max(0, (w_end - w_start) * 100))
                            
                            # Add gap if necessary
                            gap_cs = int(max(0, (w_start - current_time) * 100))
                            if gap_cs > 0:
                                line_text += f"{{\\k{gap_cs}}}"
                            
                            # Highlighted word
                            line_text += f"{{\\k{dur_cs}}}{w_text}"
                            if w_idx < len(chunk) - 1:
                                line_text += " "
                            
                            current_time = w_end
                        
                        ass_events.append(f"Dialogue: 0,{format_ass_time(start_t)},{format_ass_time(end_t)},Default,,0,0,0,,{line_text}")
                    else:
                        # Join text and uppercase
                        text_content = " ".join(w['text'] for w in chunk).upper()
                        ass_events.append(f"Dialogue: 0,{format_ass_time(start_t)},{format_ass_time(end_t)},Default,,0,0,0,,{text_content}")

                with open(ass_path, "w", encoding="utf-8") as f:
                    f.write(ass_header + "\n".join(ass_events))
                    
            else:
                # Fallback to ffmpeg conversion if no JSON (e.g. legacy or error)
                convert_cmd = ["ffmpeg", "-y", "-i", sub_path, ass_path]
                conv_proc = await asyncio.create_subprocess_exec(
                    *convert_cmd,
                    cwd=folder_path,
                    stdout=asyncio.subprocess.PIPE, 
                    stderr=asyncio.subprocess.PIPE
                )
                _, conv_err = await conv_proc.communicate()
                
                if conv_proc.returncode != 0:
                    err_text = conv_err.decode('utf-8', errors='ignore')
                    raise RuntimeError(f"Subtitle CONVERSION failed. FFmpeg Error:\n{err_text}")

            # Debug: Check ASS content
            try:
                with open(ass_path, 'r', encoding='utf-8') as f:
                    ass_head = f.read(500)
                print(f"DEBUG: ASS Header:\n{ass_head!r}")
            except:
                 print("DEBUG: Could not read generated ASS file.")
            
        # Step 2b: Burn Subtitles
        # We run in CWD, so we just use the filename 'subtitles.ass'
        
        vcodec = "h264_nvenc" if use_gpu else "libx264"
        preset = "fast" if use_gpu else "fast"
        
        final_cmd = [
            "ffmpeg", "-y", 
            "-thread_queue_size", "4096", "-f", "concat", "-safe", "0", "-i", "concat_list.txt",
            "-thread_queue_size", "4096", "-i", "audio.mp3", 
            "-map", "0:v", "-map", "1:a",
        ]
        
        if add_subtitles:
            final_cmd.extend(["-vf", f"subtitles='{ass_filename}'"])
             
        final_cmd.extend([
            "-c:v", vcodec, "-preset", preset, 
            "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", 
            "-shortest", "-loglevel", "error", "-stats", "-max_muxing_queue_size", "9999", output_filename
        ])
        
        
        if progress_callback: await progress_callback("Starting Final Render...", 50)
        
        print(f"DEBUG: Running in {folder_path}")
        
        stderr_log = []
        # Custom environment to force FFmpeg to use local temp dir
        loc_env = os.environ.copy()
        temp_work_dir = os.path.join(folder_path, "process_temp")
        os.makedirs(temp_work_dir, exist_ok=True)
        loc_env["TEMP"] = temp_work_dir
        loc_env["TMP"] = temp_work_dir

        # Check disk space (Debug)
        try:
            total, used, free = shutil.disk_usage(folder_path)
            print(f"DEBUG: Disk space for {folder_path} - Free: {free / (1024**3):.2f} GB")
        except: 
            pass

        process = await asyncio.create_subprocess_exec(
            *final_cmd,
            cwd=folder_path,
            env=loc_env,
            stdout=asyncio.subprocess.DEVNULL, # Ignore stdout to avoid buffer fill issues
            stderr=asyncio.subprocess.PIPE
        )
        
        # Read stderr line by line for progress
        # duration is total seconds
        # ffmpeg output contains "time=HH:MM:SS.mm"
        
        while True:
            # Read chunks instead of lines to avoid "Separator is not found" (LimitOverrunError)
            # because ffmpeg uses \r for stats which readline doesn't treat as a separator by default,
            # and stats lines can accumulate > 64KB.
            chunk = await process.stderr.read(2048)
            if not chunk: break
            
            chunk_str = chunk.decode('utf-8', errors='ignore')
            stderr_log.append(chunk_str)
            
            # Limit log size in memory (keep roughly last 100 chunks)
            if len(stderr_log) > 100:
                stdout_log = stderr_log[-100:]

            if "time=" in chunk_str:
                # Extract time using findall to get the latest one
                matches = re.findall(r"time=(\d{2}):(\d{2}):(\d{2}\.\d+)", chunk_str)
                if matches:
                    last_match = matches[-1]
                    try:
                        h, m, s = map(float, last_match)
                        current_seconds = h*3600 + m*60 + s
                        
                        raw_pct = min(current_seconds / duration, 1.0)
                        mapped_pct = 50 + int(raw_pct * 50)
                        
                        if progress_callback: await progress_callback(f"Rendering: {int(raw_pct*100)}% done...", mapped_pct)
                    except: pass
        
        await process.wait()
        
        if process.returncode != 0:
            # We need to capture what happened.
            # Since we consumed stderr in loop, we might have lost the error if it was at the end or if we only read partial lines.
            # But the loop breaks on EOF. The stderr buffer should be fully read.
            # Reconstruct the last part of the log
            full_log = "".join(stderr_log)
            error_msg = full_log[-2000:] if full_log else "No stderr output captured."
            raise RuntimeError(f"FFmpeg render failed. Code: {process.returncode}\nNoted Error:\n{error_msg}")

    except asyncio.CancelledError:
        try: os.remove(output_path)
        except: pass
        raise

    return output_path

async def get_duration_async(fpath):
    try:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", fpath]
        process = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await process.communicate()
        return float(out.decode().strip())
    except: return 0.0
