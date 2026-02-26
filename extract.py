"""
Medical PDF Extraction using Mistral (via Groq)
================================================
Step 1: OCR reads scanned PDF → raw messy text
Step 2: Mistral LLM structures it → clean JSON

Model: mixtral-8x7b-32768 (Mistral's open source model)
API:   Groq (free) - https://console.groq.com
"""

import json
import time
import os
import pypdfium2
import pytesseract
import groq

# ── Config ────────────────────────────────────────────────────────────────────
GROQ_API_KEY  = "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"
PDF_PATH      = "Ahmed_Ziaeian.pdf"
OUTPUT_FILE   = "mistral_extracted.json"
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


# ── Step 1: OCR ───────────────────────────────────────────────────────────────

def get_raw_text(pdf_path: str) -> str:
    """Convert scanned PDF pages to images → run OCR → return raw text."""
    from PIL import Image

    print(f"📄 Running OCR on {pdf_path}...")
    doc  = pypdfium2.PdfDocument(pdf_path)
    text = ""

    for i, page in enumerate(doc):
        bitmap   = page.render(scale=2)        # page → image at 144 DPI
        img      = bitmap.to_pil()             # convert to PIL Image
        page_txt = pytesseract.image_to_string(img, lang="eng")  # OCR
        if page_txt.strip():
            text += f"\n--- PAGE {i+1} ---\n{page_txt.strip()}"
        print(f"   ✅ Page {i+1}/{len(doc)}")

    print(f"\n✅ OCR done: {len(text)} characters extracted\n")
    return text


# ── Step 2: Mistral Extraction ────────────────────────────────────────────────

def extract_with_mistral(raw_text: str) -> dict:
    """
    Send raw OCR text to Mistral LLM.
    Mistral reads messy text and returns clean structured JSON.
    """
    print("🤖 Sending to Mistral (mixtral-8x7b)...")

    prompt = f"""You are a medical data extraction expert.
Extract ALL information from the medical record below and return ONLY valid JSON.

Use this exact structure:
{{
  "patient": {{
    "name": "",
    "date_of_birth": "",
    "age": "",
    "gender": "",
    "medical_record_number": "",
    "visit_date": "",
    "doctor": ""
  }},
  "diagnoses": [],
  "medications": [
    {{
      "name": "",
      "dosage": "",
      "instructions": ""
    }}
  ],
  "allergies": [],
  "vitals": {{
    "blood_pressure": "",
    "pulse": "",
    "weight": "",
    "spo2": ""
  }},
  "lab_results": {{
    "creatinine": "",
    "egfr": "",
    "bun": "",
    "potassium": "",
    "sodium": "",
    "hemoglobin": "",
    "platelets": "",
    "calcium": "",
    "pth": "",
    "vitamin_d": ""
  }},
  "assessment_and_plan": [],
  "follow_up": ""
}}

MEDICAL RECORD:
{raw_text[:3000]}

Return ONLY the JSON. No explanation. No markdown.
"""

    client   = groq.Groq(api_key=GROQ_API_KEY)
    start    = time.time()

    response = client.chat.completions.create(
        model       = "mixtral-8x7b-32768",
        max_tokens  = 2048,
        temperature = 0,               # 0 = deterministic, best for extraction
        messages    = [
            {"role": "user", "content": prompt}
        ]
    )

    elapsed      = time.time() - start
    raw_response = response.choices[0].message.content
    print(f"✅ Mistral responded in {elapsed:.2f}s\n")

    # ── Parse JSON ─────────────────────────────────────────────────────────
    try:
        clean = raw_response.strip()
        # Remove markdown code blocks if present
        if "```" in clean:
            clean = clean.split("```")[1]
            if clean.startswith("json"):
                clean = clean[4:]
        result = json.loads(clean)
        return result, elapsed

    except json.JSONDecodeError as e:
        print(f"⚠️ JSON parse error: {e}")
        print(f"Raw response: {raw_response[:300]}")
        return {"raw_response": raw_response, "error": str(e)}, elapsed


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("="*50)
    print("MEDICAL PDF → MISTRAL EXTRACTION")
    print("="*50)

    if not os.path.exists(PDF_PATH):
        print(f"❌ {PDF_PATH} not found!")
    else:
        # Step 1: OCR
        raw_text = get_raw_text(PDF_PATH)

        # Step 2: Mistral
        result, elapsed = extract_with_mistral(raw_text)

        # Save output
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)

        # Print result
        print("📋 EXTRACTED DATA:")
        print("="*50)
        print(json.dumps(result, indent=2))
        print("="*50)
        print(f"⏱️  Time taken: {elapsed:.2f}s")
        print(f"💾 Saved to:   {OUTPUT_FILE}")