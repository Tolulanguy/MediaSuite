import google.generativeai as genai
import os
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv("GEMINI_API_KEY")

if not api_key:
    print("❌ Error: No API Key found in .env")
else:
    genai.configure(api_key=api_key)
    print("🔍 Scanning for available models...")
    try:
        count = 0
        for m in genai.list_models():
            if 'generateContent' in m.supported_generation_methods:
                print(f"✅ Found: {m.name}")
                count += 1
        if count == 0:
            print("⚠️ No models found! Your API key might be inactive or restricted.")
    except Exception as e:
        print(f"❌ Error connecting to Google: {e}")