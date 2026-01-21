import edge_tts
import os
import aiofiles
import asyncio
from typing import List, Tuple
import torch
import gc
import json
from faster_whisper import WhisperModel

# Silence HuggingFace symlink warnings on Windows
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

# Helper to find sentence boundaries near the limit
def chunk_text(text: str, limit: int = 10000) -> List[str]:
    chunks = []
    while len(text) > limit:
        # Find a suitable break point
        # Look for the last sentence ending punctuation within the limit
        split_idx = -1
        for punct in ['.', '!', '?', '\n']:
            idx = text.rfind(punct, 0, limit)
            if idx > split_idx:
                split_idx = idx
        
        if split_idx == -1:
            # No punctuation found, hard split at limit (or look for space)
            split_idx = text.rfind(' ', 0, limit)
            if split_idx == -1:
                split_idx = limit
        
        # Include the punctuation in the first chunk
        chunks.append(text[:split_idx+1])
        text = text[split_idx+1:].strip()
    
    if text:
        chunks.append(text)
    return chunks

async def get_voice_list():
    voices = await edge_tts.list_voices()
    grouped = {}
    for v in voices:
        locale = v['Locale']
        parts = locale.split('-')
        lang = parts[0]
        country = parts[-1] if len(parts) > 1 else 'Unknown'
        
        region_name = f"{country} ({lang})"
        if region_name not in grouped:
            grouped[region_name] = []
        
        grouped[region_name].append({
            "name": v['ShortName'],
            "gender": v['Gender'],
            "friendly_name": f"{v['ShortName']} ({v['Gender']})"
        })
    return grouped

def vtt_timestamp(seconds: float) -> str:
    """Convert seconds to VTT timestamp MM:SS.mmm"""
    ms = int((seconds % 1) * 1000)
    s = int(seconds)
    m = s // 60
    h = m // 60
    m = m % 60
    s = s % 60
    return f"{h:02}:{m:02}:{s:02}.{ms:03}"

def srt_timestamp(seconds: float) -> str:
    """Convert seconds to SRT timestamp HH:MM:SS,mmm"""
    ms = int((seconds % 1) * 1000)
    s = int(seconds)
    m = s // 60
    h = m // 60
    m = m % 60
    s = s % 60
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

async def transcribe_audio(audio_path: str, srt_path: str, progress_callback=None):
    if progress_callback: await progress_callback("Transcribing audio (Faster-Whisper)...", 5)
    
    try:
        from faster_whisper import WhisperModel
        import torch
        import json
        
        # Decide device and compute type
        device = "cuda" if torch.cuda.is_available() else "cpu"
        # int8 is best for CPU, float16 is best for GPU
        compute_type = "float16" if device == "cuda" else "int8"
        
        # Use 'tiny' or 'base' based on speed preference
        # faster-whisper 'base' is usually fast enough even on CPU
        model_size = "base" 
        
        if progress_callback: await progress_callback(f"Loading {model_size} model on {device} ({compute_type})...", 10)
        
        # Load model
        model = WhisperModel(model_size, device=device, compute_type=compute_type)
        
        try:
            if progress_callback: await progress_callback("Processing audio (Faster-Whisper)...", 15)
            
            # Helper to run blocking transcription
            def run_transcribe():
                # Transcription (word_timestamps=True is very fast in faster-whisper)
                segments_gen, _ = model.transcribe(audio_path, beam_size=5, word_timestamps=True)
                return list(segments_gen)

            # OFF-LOAD to thread to avoid freezing FastAPI event loop
            segments = await asyncio.to_thread(run_transcribe)
            
            # 1. Generate SRT
            srt_content = ""
            for i, segment in enumerate(segments):
                start = segment.start
                end = segment.end
                text = segment.text.strip()
                
                srt_content += f"{i+1}\n"
                srt_content += f"{srt_timestamp(start)} --> {srt_timestamp(end)}\n"
                srt_content += f"{text}\n\n"
                
            async with aiofiles.open(srt_path, 'w', encoding='utf-8') as f:
                await f.write(srt_content)
                
            # 2. Generate word_timestamps.json for fancy subtitles
            word_data = []
            for segment in segments:
                if segment.words:
                    for w in segment.words:
                        word_data.append({
                            "word": w.word.strip(),
                            "start": w.start,
                            "end": w.end,
                            "text": w.word.strip()
                        })
                else:
                    # Fallback
                    word_data.append({
                        "word": segment.text.strip(),
                        "start": segment.start,
                        "end": segment.end,
                        "text": segment.text.strip()
                    })
                    
            json_path = os.path.join(os.path.dirname(srt_path), "word_timestamps.json")
            async with aiofiles.open(json_path, 'w', encoding='utf-8') as f:
                await f.write(json.dumps(word_data))
            
            # CLEAR segments references before model cleanup
            # This is critical because segments often hold references to model's C++ memory
            del segments
            
            if progress_callback: await progress_callback("Transcription complete!", 30)
            print(f"DEBUG: Transcription successful for {audio_path}")
            
        finally:
            # CRITICAL: Clean up GPU memory immediately to avoid crashes in FFmpeg
            print("DEBUG: Cleaning up Whisper model from memory...")
            try:
                # Clear references
                if 'model' in locals():
                    del model
                
                # Force GC and clear VRAM cache
                import gc
                gc.collect()
                
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                    torch.cuda.synchronize() # Wait for all kernels to finish
                
                print("DEBUG: Memory cleanup complete.")
            except Exception as cleanup_err:
                print(f"DEBUG: Cleanup non-fatal error: {cleanup_err}")
        
    except Exception as e:
        print(f"Transcription error: {e}")
        # Create blank fallback on error
        async with aiofiles.open(srt_path, 'w', encoding='utf-8') as f:
            await f.write("1\n00:00:00,000 --> 00:00:01,000\n[Transcription Failed or No Audio Content]\n\n")

async def generate_audio_for_folder(folder_path: str, voice: str, overwrite: bool = True, progress_callback=None) -> Tuple[str, str]:
    final_audio_path = os.path.join(folder_path, "audio.mp3")
    final_srt_path = os.path.join(folder_path, "final_subs.srt")
    
    # Case-insensitive script detection
    script_file_actual = None
    for f in os.listdir(folder_path):
        if f.lower() == "script.txt":
            script_file_actual = os.path.join(folder_path, f)
            break
    
    has_script = script_file_actual is not None
    has_audio = os.path.exists(final_audio_path)
    has_srt = os.path.exists(final_srt_path)
    
    if not has_script:
        if has_audio:
            if not has_srt or overwrite:
                await transcribe_audio(final_audio_path, final_srt_path, progress_callback)
            else:
                if progress_callback: await progress_callback("Script missing but Audio/Subs exist. Using existing...", 30)
            return final_audio_path, final_srt_path
        else:
             raise FileNotFoundError(f"script.txt not found in {folder_path} and no existing audio.mp3 found.")

    # Check skip logic: only skip if both exist and overwrite is false
    if not overwrite and has_audio and has_srt:
        if progress_callback: await progress_callback("Found existing audio/subs. Skipping generation...", 30)
        return final_audio_path, final_srt_path

    async with aiofiles.open(script_file_actual, 'r', encoding='utf-8') as f:
        text = await f.read()

    chunks = chunk_text(text)
    total_chunks = len(chunks)
    
    # Semaphore to limit concurrency to 10 requests at a time
    sem = asyncio.Semaphore(10)
    
    # Helper to process a single chunk
    async def process_chunk(idx, chunk):
        async with sem:
            if not chunk.strip(): return None
            
            # Report progress (approximate, since ordered)
            if progress_callback:
                pct = int((idx / total_chunks) * 100)
                await progress_callback(f"Generating Audio Part {idx+1}/{total_chunks}...", pct)

            temp_audio = os.path.join(folder_path, f"temp_{idx}.mp3")
            comm = edge_tts.Communicate(chunk, voice)
            
            chunk_word_count = 0
            block_word_events = []
            block_srt_entries = [] # Just list of (start, end, text) tuples
            
            chunk_duration = 0.0

            with open(temp_audio, "wb") as file:
                async for message in comm.stream():
                    if message["type"] == "audio":
                        file.write(message["data"])
                    elif message["type"] == "WordBoundary":
                        chunk_word_count += 1
                        # offset is 100ns units -> seconds. Relative to chunk start 0
                        start_s = message["offset"] / 10_000_000
                        duration_s = message["duration"] / 10_000_000
                        end_s = start_s + duration_s
                        word = message["text"]
                        
                        if not word or not word.strip(): continue

                        block_word_events.append({
                            "text": word,
                            "start": start_s, # Relative
                            "end": end_s,      # Relative
                        })
                        
                        # We store tuple for SRT, we'll format later with offset
                        block_srt_entries.append((start_s, end_s, word))

            chunk_duration = get_audio_duration(temp_audio)
            
            # FALLBACK
            if chunk_word_count == 0 and chunk.strip():
                print(f"WARNING: No word boundaries for chunk {idx}. Simulating word timings.")
                clean_text = chunk.strip().replace('\n', ' ')
                words = clean_text.split()
                if words:
                    def get_weight(w):
                        base = len(w)
                        if w.endswith((',', ';', ':')): base += 3
                        elif w.endswith(('.', '!', '?')): base += 5
                        return base

                    total_weight = sum(get_weight(w) for w in words)
                    sim_start = 0.0
                    for w in words:
                        w_weight = get_weight(w)
                        w_dur = (w_weight / total_weight) * chunk_duration
                        sim_end = sim_start + w_dur
                        
                        block_word_events.append({
                            "text": w,
                            "start": sim_start,
                            "end": sim_end
                        })
                        sim_start = sim_end
                    
                    # SRT Block fallback
                    block_srt_entries.append((0.0, chunk_duration, clean_text))

            return {
                "idx": idx,
                "audio_path": temp_audio,
                "duration": chunk_duration,
                "word_events": block_word_events,
                "srt_entries": block_srt_entries
            }

    # Gather all tasks
    tasks = [process_chunk(i, c) for i, c in enumerate(chunks)]
    results = await asyncio.gather(*tasks)
    
    # Sort results by index just to be absolutely sure (gather preserves order usually, but good practice)
    # Filter Nones
    sorted_results = [r for r in results if r is not None]
    
    # Assembly
    merged_subtitles = []
    all_word_events = [] # For JSON
    chunk_files = []
    
    current_global_offset = 0.0
    srt_counter = 1
    
    for res in sorted_results:
        chunk_files.append(res['audio_path'])
        
        # Shift timings by global offset and append
        for evt in res['word_events']:
            all_word_events.append({
                "text": evt['text'],
                "start": evt['start'] + current_global_offset,
                "end": evt['end'] + current_global_offset
            })
            
        for s_start, s_end, s_text in res['srt_entries']:
            # If fallback block, s_text is long text. If strictly words, s_text is word.
            final_start = s_start + current_global_offset
            final_end = s_end + current_global_offset
            
            entry = f"{srt_counter}\n{srt_timestamp(final_start)} --> {srt_timestamp(final_end)}\n{s_text}"
            merged_subtitles.append(entry)
            srt_counter += 1
            
        current_global_offset += res['duration']

    # Dump word timestamps to JSON
    import json
    json_path = os.path.join(folder_path, "word_timestamps.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(all_word_events, f, indent=2)
        
    # Write final SRT
    if not merged_subtitles:
        merged_subtitles.append("1\n00:00:00,000 --> 00:00:01,000\n[Audio Only]\n")

    with open(final_srt_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(merged_subtitles))
        f.write("\n\n") 
        
    # Merge Audio Files using FFmpeg concat demuxer
    concat_file_path = os.path.join(folder_path, "audio_chunks.txt")
    try:
        with open(concat_file_path, "w", encoding="utf-8") as f:
            for cf in chunk_files:
                # Use forward slashes and escape for FFmpeg
                f.write(f"file '{cf.replace(os.sep, '/')}'\n")
        
        merge_cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_file_path, "-c", "copy", final_audio_path]
        process = await asyncio.create_subprocess_exec(
            *merge_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await process.communicate()
        
        if process.returncode != 0:
            print(f"ERROR: Audio merge failed: {stderr.decode()}")
            # Fallback to binary if FFmpeg fails for some reason
            with open(final_audio_path, "wb") as out_f:
                for cf in chunk_files:
                    with open(cf, "rb") as in_f:
                        out_f.write(in_f.read())
        
    finally:
        if os.path.exists(concat_file_path):
            try: os.remove(concat_file_path)
            except: pass
        for cf in chunk_files:
            if os.path.exists(cf):
                try: os.remove(cf)
                except: pass
            
    return final_audio_path, final_srt_path

def parse_vtt_time(timestr):
    # 00:00:00.500
    parts = timestr.split(':')
    h = int(parts[0])
    m = int(parts[1])
    s = float(parts[2])
    return h*3600 + m*60 + s

def get_audio_duration(fpath):
    # Extremely basic estimation if probing fails:
    # But better to use subprocess ffprobe
    import subprocess
    try:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", fpath]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return float(result.stdout.strip())
    except Exception as e:
        print(f"Error checking duration: {e}. fallback to file size.")
        size = os.path.getsize(fpath)
        # Edge TTS often 128kbps approx? Or 24kHz mono...
        # Fallback to a dumb constant or just fail?
        # Let's hope ffmpeg is installed as required.
        return 0.0

