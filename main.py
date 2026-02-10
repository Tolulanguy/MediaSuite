import os
import shutil
import subprocess
import yt_dlp
import img2pdf
import docx
import time
from fpdf import FPDF
from docx import Document
from PIL import Image
from pypdf import PdfWriter, PdfReader
from pdf2docx import Converter
from fastapi import FastAPI, UploadFile, File, Form, BackgroundTasks
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from typing import List

# --- NEW AI LIBRARY (GOOGLE GENAI) ---
from google import genai
from dotenv import load_dotenv

# 1. Load the API Key
load_dotenv()
api_key = os.getenv("GEMINI_API_KEY")

'''
# CONCEPT: Key Rotation Logic
import random

# Load all keys
keys = [
    os.getenv("GEMINI_KEY_1"),
    os.getenv("GEMINI_KEY_2"),
    os.getenv("GEMINI_KEY_3")
]

# Filter out None values
valid_keys = [k for k in keys if k]

def get_random_client():
    """Pick a random key for each request to spread the load."""
    if not valid_keys: return None
    selected_key = random.choice(valid_keys)
    return genai.Client(api_key=selected_key)

Only use this if you have multiple keys and want to implement basic load distribution. 
For now, we will just use a single key from .env for simplicity.
'''

# 2. Initialize the AI Client
ai_client = None
if not api_key:
    print("⚠️ WARNING: No API Key found in .env file! AI tools will not work.")
else:
    try:
        ai_client = genai.Client(api_key=api_key)
        print("✅ AI System Online: Gemini Models Connected.")
    except Exception as e:
        print(f"❌ Error connecting to AI: {e}")

app = FastAPI()

# Setup Folders
UPLOAD_FOLDER = "temp_files"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app.mount("/static", StaticFiles(directory="static"), name="static")

# --- CLEANUP FUNCTION ---
def cleanup_file(path: str):
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception as e:
        print(f"Error cleaning up {path}: {e}")

# --- HELPER: Parse Time ---
def parse_time(time_str):
    if not time_str: return None
    try:
        parts = list(map(int, time_str.split(':')))
        if len(parts) == 3: return parts[0]*3600 + parts[1]*60 + parts[2]
        if len(parts) == 2: return parts[0]*60 + parts[1]
        return parts[0]
    except: return 0

# --- HELPER: Extract PDF Text ---
def extract_text_from_pdf(path):
    try:
        reader = PdfReader(path)
        text = ""
        for page in reader.pages:
            result = page.extract_text()
            if result:
                text += result + "\n"
        return text
    except Exception as e:
        return ""

@app.get("/")
def home():
    return FileResponse("static/index.html")

# ==========================================
# TOOL 1: UNIVERSAL CONVERTER (Media)
# ==========================================
@app.post("/convert")
async def convert_media(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    target_format: str = Form("mp4")
):
    if not file.filename: return {"error": "No filename"}
    
    # SECURITY FIX: Ensure filename is safe
    safe_filename = os.path.basename(file.filename)
    input_path = f"{UPLOAD_FOLDER}/{safe_filename}"
    output_filename = f"converted_{safe_filename.rsplit('.', 1)[0]}.{target_format}"
    output_path = f"{UPLOAD_FOLDER}/{output_filename}"

    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    
    # Cleanup Input later
    background_tasks.add_task(cleanup_file, input_path)

    # Build Command
    command = ["ffmpeg", "-i", input_path]
    is_input_audio = file.filename.lower().endswith(('.mp3', '.wav', '.aac'))

    if target_format in ["mp3", "wav"]:
        command.extend(["-vn"])
        if target_format == "mp3": command.extend(["-acodec", "libmp3lame", "-q:a", "2"])
        elif target_format == "wav": command.extend(["-acodec", "pcm_s16le"])
    elif target_format in ["mp4", "mov"]:
        if is_input_audio:
            command = ["ffmpeg", "-f", "lavfi", "-i", "color=c=black:s=1280x720:r=30", "-i", input_path, "-shortest", "-vcodec", "libx264", "-acodec", "aac"]
        else:
            command.extend(["-vcodec", "libx264", "-acodec", "aac"])
    elif target_format == "gif":
        command.extend(["-vf", "fps=10,scale=320:-1:flags=lanczos"])

    command.extend(["-y", output_path])
    
    try:
        subprocess.run(command, check=True)
        # Cleanup Output later
        background_tasks.add_task(cleanup_file, output_path)
        return FileResponse(output_path, filename=output_filename)
    except Exception as e:
        return {"error": str(e)}

# ==========================================
# TOOL 2: URL DOWNLOADER
# ==========================================
@app.post("/download-url")
async def download_url(
    background_tasks: BackgroundTasks,
    url: str = Form(...), 
    start_time: str = Form(None), 
    end_time: str = Form(None)
):
    try:
        output_template = f"{UPLOAD_FOLDER}/downloaded_video.%(ext)s"
        ydl_opts = {'format': 'best[ext=mp4]/best', 'outtmpl': output_template, 'quiet': True}

        if start_time and end_time:
            ydl_opts['download_ranges'] = yt_dlp.utils.download_range_func(None, [(parse_time(start_time), parse_time(end_time))])
            ydl_opts['force_keyframes_at_cuts'] = True

        with yt_dlp.YoutubeDL(ydl_opts) as ydl: # type: ignore
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
        
        # Cleanup Output later
        background_tasks.add_task(cleanup_file, filename)
        return FileResponse(filename, filename="downloaded_video.mp4")
    except Exception as e:
        return {"error": str(e)}

# ==========================================
# TOOL 3: PDF TOOLKIT
# ==========================================

# A. PDF to Word Converter
@app.post("/pdf-to-word")
async def pdf_to_word(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...)
):
    safe_filename = os.path.basename(file.filename)
    input_path = f"{UPLOAD_FOLDER}/{safe_filename}"
    output_filename = f"{safe_filename.rsplit('.', 1)[0]}.docx"
    output_path = f"{UPLOAD_FOLDER}/{output_filename}"

    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    background_tasks.add_task(cleanup_file, input_path)

    try:
        # Convert
        cv = Converter(input_path)
        cv.convert(output_path, start=0, end=None)
        cv.close()
        
        background_tasks.add_task(cleanup_file, output_path)
        return FileResponse(output_path, filename=output_filename)
    except Exception as e:
        return {"error": f"Conversion failed: {str(e)}"}

# --- Helper to parse page ranges (e.g., "1-3, 5") ---
def parse_page_ranges(range_str: str, max_pages: int):
    """Converts string '1-3, 5' into list of page indices [0, 1, 2, 4]."""
    if not range_str or range_str.lower() == "all":
        return range(max_pages)
    
    selected_pages = set()
    try:
        parts = range_str.split(',')
        for part in parts:
            part = part.strip()
            if '-' in part:
                start, end = map(int, part.split('-'))
                # Python is 0-indexed, users are 1-indexed
                selected_pages.update(range(start - 1, end)) 
            else:
                selected_pages.add(int(part) - 1)
    except:
        return range(max_pages) # Fallback to all pages if error
    
    # Filter out invalid pages (e.g. user asks for page 10 of a 5-page doc)
    return sorted([p for p in selected_pages if 0 <= p < max_pages])

# B. Smart PDF Merger
@app.post("/merge-pdfs")
async def merge_pdfs(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    ranges: List[str] = Form(...) # New: Receives list of ranges ["1-5", "all", "1"]
):
    merger = PdfWriter()
    temp_pdf_paths = []

    # Iterate through files AND their corresponding ranges
    # zip() lets us loop through two lists at the same time
    for file, range_str in zip(files, ranges):
        safe_filename = os.path.basename(file.filename)
        path = f"{UPLOAD_FOLDER}/{safe_filename}"
        
        with open(path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        
        temp_pdf_paths.append(path)
        background_tasks.add_task(cleanup_file, path)

        # Smart Merging Logic
        reader = PdfReader(path)
        num_pages = len(reader.pages)
        
        # Calculate which pages to keep
        pages_to_add = parse_page_ranges(range_str, num_pages)
        
        for page_num in pages_to_add:
            merger.append(fileobj=reader, pages=(page_num, page_num + 1))

    output_path = f"{UPLOAD_FOLDER}/merged_document.pdf"
    merger.write(output_path)
    merger.close()

    background_tasks.add_task(cleanup_file, output_path)
    return FileResponse(output_path, filename="merged_document.pdf")

# ==========================================
# TOOL 4: PDF SECURITY (LOCK & UNLOCK)
# ==========================================

@app.post("/lock-pdf")
async def lock_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    password: str = Form(...)
):
    safe_filename = os.path.basename(file.filename)
    input_path = f"{UPLOAD_FOLDER}/{safe_filename}"
    output_filename = f"locked_{safe_filename}"
    output_path = f"{UPLOAD_FOLDER}/{output_filename}"

    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    background_tasks.add_task(cleanup_file, input_path)

    try:
        reader = PdfReader(input_path)
        writer = PdfWriter()

        # Add all pages to writer
        for page in reader.pages:
            writer.add_page(page)

        # Encrypt with password
        writer.encrypt(password)

        with open(output_path, "wb") as f:
            writer.write(f)
        
        background_tasks.add_task(cleanup_file, output_path)
        return FileResponse(output_path, filename=output_filename)
    except Exception as e:
        return {"error": f"Failed to lock PDF: {str(e)}"}

@app.post("/unlock-pdf")
async def unlock_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    password: str = Form(...)
):
    safe_filename = os.path.basename(file.filename)
    input_path = f"{UPLOAD_FOLDER}/{safe_filename}"
    output_filename = f"unlocked_{safe_filename}"
    output_path = f"{UPLOAD_FOLDER}/{output_filename}"

    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    background_tasks.add_task(cleanup_file, input_path)

    try:
        reader = PdfReader(input_path)
        
        # Check if actually encrypted
        if reader.is_encrypted:
            reader.decrypt(password)
        
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)

        with open(output_path, "wb") as f:
            writer.write(f)
            
        background_tasks.add_task(cleanup_file, output_path)
        return FileResponse(output_path, filename=output_filename)
    except Exception as e:
        return {"error": f"Failed to unlock (Wrong password?): {str(e)}"}

# ==========================================
# TOOL 6: IMAGE TO PDF (The "Scanner")
# ==========================================
@app.post("/images-to-pdf")
async def images_to_pdf(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...)
):
    # Create a list of image paths
    image_paths = []
    for file in files:
        safe_filename = os.path.basename(file.filename)
        path = f"{UPLOAD_FOLDER}/{safe_filename}"
        with open(path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        image_paths.append(path)
        background_tasks.add_task(cleanup_file, path)

    output_filename = "scanned_documents.pdf"
    output_path = f"{UPLOAD_FOLDER}/{output_filename}"

    try:
        # Convert images to PDF bytes
        # layout_fun=img2pdf.get_layout_fun((img2pdf.mm_to_pt(210),img2pdf.mm_to_pt(297))) sets A4 size
        # But default is fine for now (uses image size)
        with open(output_path, "wb") as f:
            f.write(img2pdf.convert(image_paths))
            
        background_tasks.add_task(cleanup_file, output_path)
        return FileResponse(output_path, filename=output_filename)
    except Exception as e:
        return {"error": f"Failed to convert images: {str(e)}"}

# ==========================================
# TOOL 7: PDF SPLITTER
# ==========================================
@app.post("/split-pdf")
async def split_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    split_mode: str = Form(...), # "extract" or "explode"
    page_range: str = Form(None) # e.g. "1-5"
):
    safe_filename = os.path.basename(file.filename)
    input_path = f"{UPLOAD_FOLDER}/{safe_filename}"
    
    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    background_tasks.add_task(cleanup_file, input_path)

    try:
        reader = PdfReader(input_path)
        writer = PdfWriter()
        
        # MODE A: Extract Specific Pages (e.g. "1-3") -> One new PDF
        if split_mode == "extract":
            pages_to_keep = parse_page_ranges(page_range, len(reader.pages))
            for p in pages_to_keep:
                writer.add_page(reader.pages[p])
            
            output_filename = f"extracted_{safe_filename}"
            output_path = f"{UPLOAD_FOLDER}/{output_filename}"
            with open(output_path, "wb") as f:
                writer.write(f)
                
            background_tasks.add_task(cleanup_file, output_path)
            return FileResponse(output_path, filename=output_filename)

        # MODE B: Explode (Every page becomes a file)
        # Note: Sending multiple files is hard in a simple response. 
        # For MVP, we will just support "Extract" mode to keep it simple.
        else:
            return {"error": "Explode mode coming in Pro version!"}

    except Exception as e:
        return {"error": str(e)}

# ==========================================
# TOOL 8: AI CHAT (UPDATED WITH GEMINI 2.5 & FALLBACK)
# ==========================================
@app.post("/chat-with-pdf")
async def chat_with_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    question: str = Form(...),
    model: str = Form("gemini-2.5-flash-lite") # Default
):
    if not ai_client:
        return JSONResponse(content={"error": "AI System is offline (No API Key)."}, status_code=500)

    safe_filename = os.path.basename(file.filename)
    path = f"{UPLOAD_FOLDER}/{safe_filename}"
    
    with open(path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    background_tasks.add_task(cleanup_file, path)

    try:
        pdf_text = extract_text_from_pdf(path)
        if not pdf_text.strip():
            return JSONResponse(content={"answer": "I couldn't read any text. This might be an improperly scanned image."})

        # Try the user's selected model
        response = ai_client.models.generate_content(
            model=model, 
            contents=f"Document:\n{pdf_text[:50000]}\n\nQuestion:\n{question}"
        )
        return JSONResponse(content={"answer": response.text})

    except Exception as e:
        print(f"Primary AI Error: {e}")
        # Fallback Mechanism
        try:
            print("Trying fallback to the Default AI Assistant...")
            response = ai_client.models.generate_content(
                model='gemini-2.5-flash-lite', 
                contents=f"Document:\n{pdf_text[:50000]}\n\nQuestion:\n{question}"
            )
            return JSONResponse(content={"answer": response.text})
        except Exception as fallback_error:
            return JSONResponse(content={"error": f"AI Error: {str(fallback_error)}"}, status_code=500)

# --- NEW HELPER FUNCTION ---
def extract_text_from_file(path, filename):
    """Smart text extractor for PDF, DOCX, and TXT."""
    text = ""
    try:
        ext = filename.lower().split('.')[-1]
        
        if ext == 'pdf':
            reader = PdfReader(path)
            for page in reader.pages:
                text += (page.extract_text() or "") + "\n"
                
        elif ext == 'docx':
            doc = docx.Document(path)
            for para in doc.paragraphs:
                text += para.text + "\n"
                
        elif ext == 'txt':
            with open(path, 'r', encoding='utf-8') as f:
                text = f.read()
                
        return text.strip()
    except Exception as e:
        print(f"Extraction Error: {e}")
        return ""

# ==========================================
# TOOL 9: RESUME TAILORER (UPDATED)
# ==========================================
@app.post("/tailor-resume")
async def tailor_resume(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    job_description: str = Form(...)
):
    if not ai_client:
        return JSONResponse(content={"error": "AI System Offline"}, status_code=500)

    safe_filename = os.path.basename(file.filename)
    path = f"{UPLOAD_FOLDER}/{safe_filename}"
    
    with open(path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    background_tasks.add_task(cleanup_file, path)

    try:
        # 1. Extract Resume Text (Supports PDF, DOCX, TXT)
        resume_text = extract_text_from_file(path, safe_filename)
        
        if not resume_text:
            return JSONResponse(content={"analysis": "❌ Error: I couldn't read this file. Please upload a standard PDF or DOCX."})

        if len(resume_text) < 100:
             return JSONResponse(content={"analysis": "⚠️ Warning: Your resume seems empty or is an image-based PDF. Please convert it to text first."})

        # 2. The Prompt
        prompt = f"""
        You are an expert AI Career Coach and ATS Specialist.
        
        TASK: Compare the Candidate's Resume to the Job Description.
        
        OUTPUT FORMAT (Use Markdown):
        1. **Match Score:** (Give a percentage, e.g., 75% match score, based on how well the resume matches the job description).
        2. **Key Missing Keywords:** (List 3-5 skills the job needs that are missing from the resume/cv).
        3. **Critical Feedback:** (1-2 sentences on how to improve).
        4. **Tailored Professional Summary:** (Write a new 3-sentence summary for the resume that targets this job).
        5. **Draft Cover Letter:** (A short, punchy cover letter connecting the resume to the job).
        6. **ATS Optimization Tips:** (1-2 tips to help the resume get past automated screening).
        7. **Suggest Multiple Improvements:** (List some specific changes to make on the resume sections to better fit the job description).


        CANDIDATE RESUME:
        {resume_text[:25000]}

        TARGET JOB DESCRIPTION:
        {job_description[:10000]}
        """
        
        # 3. Call AI (Using Standard Flash to avoid Quota errors)
        try:
            response = ai_client.models.generate_content(
                model='gemini-2.0-flash', 
                contents=prompt
            )
            return JSONResponse(content={"analysis": response.text})
            
        except Exception as e:
            # FALLBACK to Gemma-3 27B if Gemini 2.0 Flash is busy/exhausted
            print(f"Gemini 2.0 Failed ({e}), trying Gemma with more tokens...")
            response = ai_client.models.generate_content(
                model='gemma-3-27b-it', 
                contents=prompt
            )
            return JSONResponse(content={"analysis": response.text})

    except Exception as e:
        return JSONResponse(content={"error": str(e)}, status_code=500)

# ==========================================
# TOOL 10: VIRAL CONTENT GENERATOR (WITH VIDEO PROCESSING WAIT LOOP)
# ==========================================
@app.post("/generate-social")
async def generate_social(
    background_tasks: BackgroundTasks,
    topic: str = Form(None),
    platform: str = Form(...),
    file: UploadFile = File(None)
):
    if not ai_client:
        return JSONResponse(content={"error": "AI System Offline"}, status_code=500)

    if not topic and not file:
        return JSONResponse(content={"error": "Please provide a Topic OR upload a Video!"}, status_code=400)

    try:
        # Define Platform Styles
        styles = {
            "tiktok": "Fast-paced, visual cues, trending audio suggestions, slang.",
            "linkedin": "Professional, insightful, storytelling, spacing for readability.",
            "twitter": "Short, punchy, threads, controversial or high-value insights.",
            "youtube": "Detailed script, intro hook, chapters, B-roll suggestions.",
            "facebook": "Short, catchy, trendy, slang suggestions.",
            "instagram": "Visual-focused, trendy, use of emojis, short captions, hashtags suggestions.",
            "bluesky": "Concise, engaging, use of hashtags, conversational tone."
        }
        style_guide = styles.get(platform, "General social media style.")

        # --- SCENARIO A: VIDEO UPLOAD ---
        if file:
            safe_filename = os.path.basename(file.filename)
            path = f"{UPLOAD_FOLDER}/{safe_filename}"
            with open(path, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)
            background_tasks.add_task(cleanup_file, path)

            print("1. Uploading Video...")
            video_file = ai_client.files.upload(file=path)
            
            # --- THE FIX: WAIT LOOP ---
            print("2. Analzying Video ...")
            while True:
                # Check status
                file_check = ai_client.files.get(name=video_file.name)
                
                # If ready, break loop
                if file_check.state.name == "ACTIVE":
                    print("3. Video is Active and Ready.")
                    break
                # If failed, stop error
                elif file_check.state.name == "FAILED":
                    raise Exception("Video processing failed on server's side.")
                
                # Wait 2 seconds before checking again
                print("...still processing...")
                time.sleep(2)
            # --------------------------

            prompt = f"""
            You are a Viral Content Strategist.
            TASK: Watch this video and create a viral post for {platform.upper()}.
            
            CONTEXT: {topic if topic else "Based on the video content"}
            STYLE GUIDE: {style_guide}
            
            OUTPUT FORMAT (Markdown):
            1. **The Hook:** (Based on first 3 seconds)
            2. **The Script/Caption:** (Engaging text)
            3. **Visual Critique:** (How to improve)
            4. **Hashtags:** (SEO optimized)
            """
            
            try:
                # Primary: Gemini 2.5 Flash
                response = ai_client.models.generate_content(
                    model='gemini-2.5-flash', 
                    contents=[video_file, prompt]
                )
            except Exception as e:
                # ASCII Fix: Encode error message safely before printing
                error_msg = str(e).encode('utf-8', errors='ignore').decode('utf-8')
                print(f"Gemini 2.5 Flash Failed (Video), falling back to 2.5 Flash Lite: {error_msg}")
                
                # Fallback: Gemini 2.5 Flash Lite
                response = ai_client.models.generate_content(
                    model='gemini-2.5-flash-lite', 
                    contents=[video_file, prompt]
                )

        # --- SCENARIO B: TEXT TOPIC ONLY ---
        else:
            prompt = f"""
            You are a Viral Content Strategist.
            TASK: Create a viral post for {platform.upper()} about: "{topic}"
            STYLE GUIDE: {style_guide}
            
            OUTPUT FORMAT (Markdown):
            1. **The Hook:** (Attention grabber)
            2. **The Body/Script:** (Main content)
            3. **Visual/Audio Cues:** (If applicable)
            4. **Caption & Hashtags:** (SEO optimized)
            """
            
            try:
                # Primary: Gemini 2.5 Flash
                response = ai_client.models.generate_content(
                    model='gemini-2.5-flash', 
                    contents=prompt
                )
            except Exception as e:
                print(f"Gemini 2.5 Flash Failed (Text), falling back to Gemma 3.")
                # Fallback: Gemma 3 27B
                response = ai_client.models.generate_content(
                    model='gemma-3-27b-it', 
                    contents=prompt
                )

        return JSONResponse(content={"content": response.text})

    except Exception as e:
        # ASCII Fix for the main error handler
        safe_error = str(e).encode('utf-8', errors='ignore').decode('utf-8')
        print(f"Social Gen Fatal Error: {safe_error}")
        return JSONResponse(content={"error": safe_error}, status_code=500)

# ==========================================
# TOOL 11: DEEP RESEARCH (WITH DOWNLOADS)
# ==========================================

# 1. The Research Endpoint (Updated with your Fallback Logic)
@app.post("/deep-research")
async def deep_research(
    topic: str = Form(...)
):
    if not ai_client: return JSONResponse(content={"error": "Offline"}, status_code=500)

    try:
        prompt = f"""
        You are a Deep Research Analyst.
        TASK: Create a detailed Dossier on: "{topic}"
        STRUCTURE:
        1. EXECUTIVE SUMMARY
        2. HISTORICAL CONTEXT
        3. KEY PLAYERS & TRENDS
        4. FINANCIAL/TECHNICAL ANALYSIS
        5. FUTURE OUTLOOK
        6. CONTROVERSIES
        Format: Markdown.
        """
        
        # Primary: Gemini 2.5 Flash
        try:
            response = ai_client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        except Exception:
            # Fallback 1: Gemini 2.5 Flash Lite (More Reliable)
            try:
                print("Switching to Gemini 2.5 Flash Lite...")
                response = ai_client.models.generate_content(model='gemma-3-27b-it', contents=prompt)
            except Exception:
                # Fallback 2: Gemini 2.5 Flash Lite (Reliable)
                print("Switching to Gemini 2.5 Flash Lite...")
                response = ai_client.models.generate_content(model='gemini-2.5-flash-lite', contents=prompt)
        
        return JSONResponse(content={"report": response.text})

    except Exception as e:
        return JSONResponse(content={"error": str(e)}, status_code=500)

# 2. The NEW Download Endpoint
@app.post("/download-report")
async def download_report(
    background_tasks: BackgroundTasks,
    report_text: str = Form(...),
    file_type: str = Form(...) # "pdf" or "docx"
):
    try:
        # Clean text (remove markdown symbols for cleaner file)
        clean_text = report_text.replace('**', '').replace('##', '').replace('###', '')
        filename = "Deep_Research_Dossier"
        output_path = ""

        if file_type == "docx":
            output_path = f"{UPLOAD_FOLDER}/{filename}.docx"
            doc = Document()
            doc.add_heading('Deep Research Dossier', 0)
            doc.add_paragraph(clean_text)
            doc.save(output_path)

        elif file_type == "pdf":
            output_path = f"{UPLOAD_FOLDER}/{filename}.pdf"
            pdf = FPDF()
            pdf.add_page()
            pdf.set_font("Arial", size=12)
            # FPDF has trouble with some unicode characters, so we encode/decode carefully
            # sanitize for basic latin to avoid crash
            sanitized_text = clean_text.encode('latin-1', 'replace').decode('latin-1')
            pdf.multi_cell(0, 10, txt=sanitized_text)
            pdf.output(output_path)

        background_tasks.add_task(cleanup_file, output_path)
        return FileResponse(output_path, filename=f"{filename}.{file_type}")

    except Exception as e:
        return JSONResponse(content={"error": str(e)}, status_code=500)

