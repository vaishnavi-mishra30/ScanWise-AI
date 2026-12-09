import os
import json
import re
import base64
import binascii
import shutil
from io import BytesIO

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv
from google import genai
import pytesseract
from pytesseract import Output
from PIL import Image, ImageOps, ImageEnhance, UnidentifiedImageError


# ==========================================
# 1. APP SETUP
# ==========================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Frontend folder containing index.html, style.css and app.js
FRONTEND_DIR = os.path.abspath(
    os.path.join(BASE_DIR, "..")
)

app = Flask(
    __name__,
    static_folder=FRONTEND_DIR,
    static_url_path=""
)

CORS(app)
app.config["MAX_CONTENT_LENGTH"] = 15 * 1024 * 1024
load_dotenv(os.path.join(BASE_DIR, ".env"))

API_KEY = os.getenv("GOOGLE_API_KEY")
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
client = genai.Client(api_key=API_KEY) if API_KEY else None

if not shutil.which("tesseract"):
    homebrew_tesseract = "/opt/homebrew/bin/tesseract"
    if os.path.exists(homebrew_tesseract):
        pytesseract.pytesseract.tesseract_cmd = homebrew_tesseract


# ==========================================
# 2. HOME ROUTE
# ==========================================
@app.route("/")
def home():
    return send_from_directory(FRONTEND_DIR, "index.html")
# ==========================================
# 3. PROFILE NORMALIZATION
# ==========================================

def normalize_profile(profile):
    profile = profile if isinstance(profile, dict) else {}

    conditions = profile.get("conditions", [])
    if isinstance(conditions, str):
        conditions = (
            [conditions]
            if conditions.strip() and conditions.lower() != "none"
            else []
        )
    elif not isinstance(conditions, list):
        conditions = []

    other_conditions = profile.get("otherConditions", [])
    if isinstance(other_conditions, str):
        other_conditions = [
            item.strip()
            for item in other_conditions.split(",")
            if item.strip()
        ]
    elif not isinstance(other_conditions, list):
        other_conditions = []

    conditions = conditions + other_conditions

    allergies = profile.get("allergies", [])
    goals = profile.get("goals", [])

    if isinstance(allergies, str):
        allergies = [
            item.strip()
            for item in allergies.split(",")
            if item.strip()
        ]

    if isinstance(goals, str):
        goals = [
            item.strip()
            for item in goals.split(",")
            if item.strip()
        ]

    return {
        "name": profile.get("name", ""),
        "age": profile.get("age", ""),
        "gender": profile.get("gender", ""),
        "conditions": conditions,
        "allergies": allergies if isinstance(allergies, list) else [],
        "goals": goals if isinstance(goals, list) else []
    }


# ==========================================
# 4. IMAGE OCR
# ==========================================

def extract_text_from_image(image_base64):
    if not isinstance(image_base64, str) or not image_base64.strip():
        raise ValueError("No image was received.")

    if image_base64.startswith("data:") and "," in image_base64:
        image_base64 = image_base64.split(",", 1)[1]

    try:
        image_bytes = base64.b64decode(image_base64, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The uploaded image data is invalid.")

    if not image_bytes:
        raise ValueError("The uploaded image is empty.")

    if len(image_bytes) > 10 * 1024 * 1024:
        raise ValueError("Image must be smaller than 10 MB.")

    try:
        image = Image.open(BytesIO(image_bytes))
        image = ImageOps.exif_transpose(image)
        image.load()
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombError
    ):
        raise ValueError("The uploaded file could not be opened as an image.")

    image = image.convert("L")

    if image.width < 1800:
        scale = 1800 / image.width
        image = image.resize(
            (1800, int(image.height * scale)),
            Image.Resampling.LANCZOS
        )
    elif image.width > 3000:
        scale = 3000 / image.width
        image = image.resize(
            (3000, int(image.height * scale)),
            Image.Resampling.LANCZOS
        )

    image = ImageOps.autocontrast(image)
    image = ImageEnhance.Contrast(image).enhance(1.5)

    config = "--oem 3 --psm 6"

    extracted_text = pytesseract.image_to_string(
        image,
        lang="eng",
        config=config
    ).strip()

    ocr_data = pytesseract.image_to_data(
        image,
        lang="eng",
        config=config,
        output_type=Output.DICT
    )

    confidence_values = []

    for value in ocr_data.get("conf", []):
        try:
            confidence = float(value)
            if confidence >= 0:
                confidence_values.append(confidence)
        except (TypeError, ValueError):
            pass

    average_confidence = (
        sum(confidence_values) / len(confidence_values)
        if confidence_values else None
    )

    if not extracted_text:
        raise ValueError(
            "No readable text was found. Try a clearer, well-lit photo "
            "with the ingredients label in focus."
        )

    return extracted_text, average_confidence


def extract_ingredient_section(ocr_text):
    """Return the likely ingredient section and whether a heading was found."""

    lines = [
        line.strip()
        for line in ocr_text.splitlines()
        if line.strip()
    ]

    start_index = None

    for index, line in enumerate(lines):
        if re.search(
            r"\b(ingredients?|composition)\b",
            line,
            re.IGNORECASE
        ):
            start_index = index
            break

    if start_index is None:
        return ocr_text.strip(), False

    stop_pattern = re.compile(
        r"\b(nutrition facts|nutritional information|nutrition information|"
        r"allergen information|allergy advice|may contain|contains:|"
        r"made in a factory|manufactured by|marketed by|customer care|"
        r"best before|expiry date|net weight|storage instructions|"
        r"suitable for vegetarians)\b",
        re.IGNORECASE
    )

    collected = []

    for line in lines[start_index:]:
        match = stop_pattern.search(line)

        if match:
            line = line[:match.start()].strip()
            if line:
                collected.append(line)
            break

        collected.append(line)

    ingredient_text = " ".join(collected).strip()

    ingredient_text = re.sub(
        r"^\s*(ingredients?|composition)\s*[:\-]?\s*",
        "",
        ingredient_text,
        count=1,
        flags=re.IGNORECASE
    )

    return ingredient_text.strip(" :;,-"), True


# ==========================================
# 5. OCR EXTRACTION ENDPOINT
# ==========================================

@app.route("/extract-ingredients", methods=["POST"])
def extract_ingredients():
    data = request.get_json(silent=True) or {}
    image_base64 = data.get("image", "")

    try:
        ocr_text, ocr_confidence = extract_text_from_image(image_base64)

        ingredients, heading_found = extract_ingredient_section(ocr_text)

        return jsonify({
            "status": "success",
            "ocr_text": ocr_text,
            "extracted_ingredients": ingredients,
            "ingredient_heading_found": heading_found,
            "ocr_confidence": (
                round(ocr_confidence, 1)
                if ocr_confidence is not None else None
            )
        }), 200

    except pytesseract.TesseractNotFoundError:
        return jsonify({
            "status": "error",
            "error": "Tesseract OCR was not found. Check that it is installed."
        }), 500

    except ValueError as error:
        return jsonify({
            "status": "error",
            "error": str(error)
        }), 400

    except Exception as error:
        print("OCR extraction error:", error)

        return jsonify({
            "status": "error",
            "error": "Could not extract text from this image."
        }), 500


# ==========================================
# 6. ALLERGY DETECTION
# ==========================================

def detect_allergies(ingredients, allergies):
    """
    Check declared allergies against ingredient text.

    Also handles common variations such as:
    sunflower -> sunflower oil
    sunflower oil -> sunflower
    almond -> almond oil
    milk -> milk powder
    """

    text = ingredients.lower()

    allergy_matches = []

    for allergy in allergies:
        allergy = str(allergy).strip().lower()

        if not allergy:
            continue

        # Normalize spaces and punctuation.
        normalized = re.sub(r"\s+", " ", allergy).strip()

        # Start with the complete allergy name.
        search_terms = [normalized]

        # Handle common ingredient variations.
        suffixes = [
            " oil",
            " seeds",
            " seed",
            " powder",
            " extract"
        ]

        for suffix in suffixes:
            if normalized.endswith(suffix):
                base_term = normalized[:-len(suffix)].strip()

                if base_term:
                    search_terms.append(base_term)

        # Remove duplicate search terms.
        search_terms = list(dict.fromkeys(search_terms))

        for term in search_terms:
            pattern = (
                r"(?<![a-z])"
                + re.escape(term)
                + r"(?![a-z])"
            )

            if re.search(pattern, text):
                allergy_matches.append(allergy)
                break

    return allergy_matches


# ==========================================
# 7. PYTHON-BASED FOOD SCORING
# ==========================================

def calculate_score(ingredients, profile):

    text = ingredients.lower()

    score = 100

    risk_flags = []
    positive_indicators = []

    conditions = " ".join(
        str(item) for item in profile["conditions"]
    ).lower()

    allergies = profile["allergies"]

    # --------------------------------------
    # RISK RULES
    # --------------------------------------

    risk_rules = {
        "trans fats": [
            "partially hydrogenated",
            "hydrogenated vegetable oil"
        ],

        "artificial sweeteners": [
            "aspartame",
            "sucralose",
            "saccharin",
            "acesulfame potassium"
        ],

        "preservatives": [
            "bha",
            "bht",
            "tbhq"
        ],

        "refined oils": [
            "palm oil",
            "refined soybean oil",
            "refined sunflower oil"
        ],

        "high-sodium additives": [
            "sodium nitrate",
            "sodium nitrite",
            "monosodium glutamate",
            "msg"
        ]
    }

    deductions = {
        "trans fats": 30,
        "artificial sweeteners": 20,
        "preservatives": 20,
        "refined oils": 10,
        "high-sodium additives": 15
    }

    for category, keywords in risk_rules.items():

        if any(word in text for word in keywords):
            score -= deductions[category]
            risk_flags.append(category)

    # --------------------------------------
    # SUGAR DETECTION
    # --------------------------------------

    sugar_words = [
        "sugar",
        "glucose syrup",
        "corn syrup",
        "fructose",
        "invert syrup",
        "sucrose"
    ]

    contains_sugar = any(
        word in text for word in sugar_words
    )

    if contains_sugar:
        risk_flags.append("added-sugar ingredient detected")

    # --------------------------------------
    # SODIUM DETECTION
    # --------------------------------------

    sodium_words = [
        "sodium",
        "salt",
        "sodium chloride"
    ]

    contains_sodium = any(
        word in text for word in sodium_words
    )

    if contains_sodium:
        risk_flags.append("sodium ingredient detected")

    # --------------------------------------
    # CONDITION-BASED RULES
    # --------------------------------------

    if "diabetes" in conditions and contains_sugar:
        score = min(score, 49)
        risk_flags.append("sugar may be relevant to diabetes")

    if "hypertension" in conditions and contains_sodium:
        score -= 15
        risk_flags.append("sodium may be relevant to hypertension")

    # --------------------------------------
    # ALLERGY DETECTION
    # --------------------------------------

    allergy_matches = detect_allergies(
        ingredients,
        allergies
    )

    if allergy_matches:
        risk_flags.append(
            "DECLARED ALLERGY INGREDIENT DETECTED"
        )

    # --------------------------------------
    # MULTIPLE RISK FLAGS
    # --------------------------------------

    if len(risk_flags) >= 3:
        score -= 10

    # --------------------------------------
    # POSITIVE INGREDIENTS
    # --------------------------------------

    positive_rules = {
        "fiber": [
            "fiber",
            "dietary fibre",
            "dietary fiber"
        ],

        "whole grains": [
            "whole grain",
            "whole wheat",
            "oats"
        ],

        "protein": [
            "protein",
            "whey protein"
        ],

        "nuts": [
            "almonds",
            "walnuts",
            "peanuts"
        ]
    }

    bonuses = {
        "fiber": 10,
        "whole grains": 10,
        "protein": 8,
        "nuts": 8
    }

    for category, keywords in positive_rules.items():

        if any(word in text for word in keywords):
            score += bonuses[category]
            positive_indicators.append(category)

    # --------------------------------------
    # FINAL SCORE PROTECTION
    # --------------------------------------

    # Diabetes + sugar rule.
    if "diabetes" in conditions and contains_sugar:
        score = min(score, 49)

    # Allergy rule: this must be applied AFTER all bonuses.
    # A declared allergy match cannot receive a GREEN rating.
    if allergy_matches:
        score = min(score, 20)

    score = max(0, min(100, score))

    rating = (
        "GREEN" if score >= 80
        else "YELLOW" if score >= 50
        else "RED"
    )

    return {
        "score": score,
        "rating": rating,
        "risk_flags": risk_flags,
        "positive_indicators": positive_indicators,
        "allergy_matches": allergy_matches
    }


# ==========================================
# 8. GEMINI AI ANALYSIS
# ==========================================

def analyze_with_gemini(ingredients, profile, score_data):

    if client is None:
        raise ValueError("Gemini API key is not configured.")

    prompt = f"""
You are ScanWise AI, a food ingredient and nutrition information assistant.

Analyze the supplied ingredient list in relation to the user's profile.

INGREDIENTS:
{ingredients}

USER PROFILE:
{json.dumps(profile)}

PYTHON PRELIMINARY ANALYSIS:
{json.dumps(score_data)}

Return ONLY valid JSON using these keys:

{{
    "why": "Explain the preliminary rating.",
    "benefits": ["Potential nutritional benefits"],
    "risks": ["Potential ingredient-related concerns"],
    "condition_impact": "Explain relevant considerations for the user's conditions.",
    "advice": "Give practical, balanced food guidance.",
    "ingredients_detected": ["Ingredients identified"],
    "nutrition_analysis": "Explain what can and cannot be inferred nutritionally.",
    "uncertainty_notes": ["Important limitations or missing information"]
}}

Rules:

1. Do not diagnose or claim to treat any medical condition.
2. Do not invent ingredient quantities or nutritional values.
3. Do not assume an ingredient is present if it is not listed.
4. Do not claim a food is completely safe.
5. Pay special attention to listed allergies.
6. If a declared allergy matches an ingredient, clearly advise the user
   not to consume the product until the allergen information is verified.
7. Explain that an ingredient list alone cannot establish exact
   nutritional quantities.
8. Use the Python preliminary rating and score. Do not change them.
9. Mention uncertainty when information is insufficient.
10. Give general nutrition information, not medical advice.
"""

    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
        config={"response_mime_type": "application/json"}
    )

    return json.loads(response.text)


# ==========================================
# 9. FOOD ANALYSIS ENDPOINT
# ==========================================

@app.route("/analyze", methods=["POST"])
def analyze():

    try:
        data = request.get_json(silent=True) or {}

        if not isinstance(data, dict):
            return jsonify({
                "status": "error",
                "error": "Invalid request data."
            }), 400

        ingredients = data.get("ingredients", "")

        if not isinstance(ingredients, str) or not ingredients.strip():
            return jsonify({
                "status": "error",
                "error": "Please review and enter the ingredient list before analysis."
            }), 400

        ingredients = ingredients.strip()

        profile = normalize_profile(
            data.get("profile", {})
        )

        # Calculate the score using Python.
        score_data = calculate_score(
            ingredients,
            profile
        )

        # Get the Gemini explanation.
        try:
            ai_result = analyze_with_gemini(
                ingredients,
                profile,
                score_data
            )

        except Exception as ai_error:
            print("Gemini error:", ai_error)

            ai_result = {
                "why": (
                    "The preliminary score was calculated, "
                    "but AI explanation is currently unavailable."
                ),
                "benefits": [],
                "risks": score_data["risk_flags"],
                "condition_impact": (
                    "AI condition-specific analysis is unavailable."
                ),
                "advice": (
                    "Review the ingredient list and consult a qualified "
                    "healthcare professional for personal dietary advice."
                ),
                "ingredients_detected": [],
                "nutrition_analysis": (
                    "Exact nutritional values cannot be determined "
                    "from the ingredient list alone."
                ),
                "uncertainty_notes": [
                    "Gemini analysis could not be completed."
                ]
            }

        # --------------------------------------
        # NORMALIZE AI RESPONSE
        # --------------------------------------

        benefits = ai_result.get("benefits", [])
        risks = ai_result.get("risks", [])
        uncertainty_notes = ai_result.get("uncertainty_notes", [])

        if not isinstance(benefits, list):
            benefits = [str(benefits)]

        if not isinstance(risks, list):
            risks = [str(risks)]

        if not isinstance(uncertainty_notes, list):
            uncertainty_notes = [str(uncertainty_notes)]

        # --------------------------------------
        # FORCE ALLERGY WARNING INTO RESULTS
        # --------------------------------------

        allergy_matches = score_data["allergy_matches"]

        if allergy_matches:

            allergy_warning = (
                "Declared allergy match: "
                + ", ".join(allergy_matches)
                + ". This ingredient appears in the supplied ingredient list. "
                "Do not consume the product until the allergen information "
                "has been verified with the manufacturer or a qualified "
                "healthcare professional."
            )

            if allergy_warning not in risks:
                risks.insert(0, allergy_warning)

            why = (
                "RED rating because one or more declared allergies "
                "match the supplied ingredient list. "
                "The allergy rule overrides other positive indicators."
            )

            advice = (
                "Avoid consuming this product until the allergen match "
                "has been verified. Check the complete packaging and "
                "contact the manufacturer if necessary."
            )

            condition_impact = (
                "A declared allergy appears to match an ingredient. "
                "This may present an allergic reaction risk. "
                "Do not rely on the numerical score to determine "
                "whether the product is safe."
            )

        else:

            why = ai_result.get("why", "")
            advice = ai_result.get("advice", "")
            condition_impact = ai_result.get("condition_impact", "")

        # --------------------------------------
        # FINAL RESPONSE
        # --------------------------------------

        result = {
            "status": "success",

            "rating": score_data["rating"],

            "score": score_data["score"],

            "compromise_level": score_data["rating"],

            "why": why,

            "benefits": benefits,

            "risks": risks,

            "condition_impact": condition_impact,

            "advice": advice,

            "ingredients_detected": ai_result.get(
                "ingredients_detected", []
            ),

            "extracted_ingredients": ingredients,

            "nutrition_analysis": ai_result.get(
                "nutrition_analysis", ""
            ),

            "uncertainty_notes": uncertainty_notes,

            "risk_flags": score_data["risk_flags"],

            "positive_indicators": score_data["positive_indicators"],

            "allergy_matches": allergy_matches,

            "confidence": "Not scientifically validated",

            "input_source": "user-reviewed",

            "disclaimer": (
                "ScanWise AI provides general food and nutrition information, "
                "not medical advice or a guarantee of food safety. "
                "Please verify the ingredient list and product packaging."
            )
        }

        return jsonify(result), 200

    except Exception as error:

        print("Backend error:", error)

        return jsonify({
            "status": "error",
            "error": "Something went wrong while analyzing the ingredients."
        }), 500


# ==========================================
# 10. START SERVER
# ==========================================

if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
