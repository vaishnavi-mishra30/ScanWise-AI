// =====================================
// SCANWISE AI - OCR REVIEW WORKFLOW
// =====================================

let imageBase64 = null;

const fileInput = document.getElementById("file-input");
const cameraInput = document.getElementById("camera-input");
const preview = document.getElementById("preview");

const cameraBtn = document.getElementById("camera-btn");
const galleryBtn = document.getElementById("gallery-btn");
const extractBtn = document.getElementById("extract-btn");
const analyzeBtn = document.getElementById("analyze-btn");

const extractStatus = document.getElementById("extract-status");
const reviewSection = document.getElementById("review-section");
const ingredientsReview = document.getElementById("ingredients-review");
const ocrConfidence = document.getElementById("ocr-confidence");

const resultSection = document.getElementById("result-section");
const verdict = document.getElementById("verdict");
const ingredientsBox = document.getElementById("ingredients-box");
const analysisCards = document.getElementById("analysis-cards");

const saveProfileBtn = document.getElementById("save-profile-btn");
const profileStatus = document.getElementById("profile-status");
const resetBtn = document.getElementById("reset-btn");

const API_BASE_URL = "http://127.0.0.1:5000";


// =====================================
// CAMERA AND GALLERY
// =====================================

cameraBtn.addEventListener("click", function() {
    cameraInput.click();
});

galleryBtn.addEventListener("click", function() {
    fileInput.click();
});

cameraInput.addEventListener("change", handleImageSelection);
fileInput.addEventListener("change", handleImageSelection);

function handleImageSelection(event) {
    const file = event.target.files[0];
    if (!file) return;

    if (!file.type.startsWith("image/")) {
        alert("Please select a valid image.");
        event.target.value = "";
        return;
    }

    if (file.size > 10 * 1024 * 1024) {
        alert("Image size must be less than 10 MB.");
        event.target.value = "";
        return;
    }

    imageBase64 = null;
    extractBtn.disabled = true;
    analyzeBtn.disabled = true;
    reviewSection.hidden = true;
    resultSection.style.display = "none";
    ingredientsReview.value = "";
    extractStatus.textContent = "Preparing your image...";
    ocrConfidence.textContent = "";

    if (preview.dataset.objectUrl) {
        URL.revokeObjectURL(preview.dataset.objectUrl);
    }

    const objectUrl = URL.createObjectURL(file);
    preview.src = objectUrl;
    preview.dataset.objectUrl = objectUrl;
    preview.style.display = "block";

    const reader = new FileReader();

    reader.onload = function(loadEvent) {
        imageBase64 = loadEvent.target.result.split(",")[1];
        extractBtn.disabled = false;
        extractStatus.textContent = "Image ready. Select Extract Ingredients.";
    };

    reader.onerror = function() {
        imageBase64 = null;
        extractBtn.disabled = true;
        extractStatus.textContent = "Unable to read this image. Please try again.";
    };

    reader.readAsDataURL(file);
}


// =====================================
// PROFILE
// =====================================

function getConditions() {
    const checkboxes = [
        { id: "diabetes", label: "Diabetes" },
        { id: "hypertension", label: "Hypertension" },
        { id: "thyroid", label: "Thyroid" },
        { id: "heart", label: "Heart Disease" },
        { id: "pcos", label: "PCOS" },
        { id: "pcod", label: "PCOD" }
    ];

    const selected = [];

    checkboxes.forEach(function(item) {
        const checkbox = document.getElementById(item.id);
        if (checkbox && checkbox.checked) selected.push(item.label);
    });

    return selected.length ? selected.join(", ") : "None";
}

function getProfile() {
    return {
        name: document.getElementById("name").value.trim(),
        age: document.getElementById("age").value,
        gender: document.getElementById("gender").value,
        conditions: getConditions(),
        otherConditions: document.getElementById("other-conditions").value.trim(),
        allergies: document.getElementById("allergies").value.trim(),
        goals: document.getElementById("goals").value.trim()
    };
}

saveProfileBtn.addEventListener("click", function() {
    profileStatus.textContent = "Profile details are ready to use for this scan.";
});


// =====================================
// SAFE HTML AND RESULT FORMATTING
// =====================================

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, function(char) {
        return {
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        }[char];
    });
}

function formatResult(value) {
    if (value === null || value === undefined || value === "") {
        return "<p>Not available</p>";
    }

    if (Array.isArray(value)) {
        if (value.length === 0) return "<p>None reported</p>";

        return "<ul>" + value.map(function(item) {
            return "<li>" + escapeHTML(item) + "</li>";
        }).join("") + "</ul>";
    }

    if (typeof value === "object") {
        return "<pre>" + escapeHTML(JSON.stringify(value, null, 2)) + "</pre>";
    }

    return "<p>" + escapeHTML(value) + "</p>";
}


// =====================================
// STEP 1: EXTRACT INGREDIENTS
// =====================================

extractBtn.addEventListener("click", async function() {
    if (!imageBase64) {
        extractStatus.textContent = "Please select a food-label image first.";
        return;
    }

    extractBtn.disabled = true;
    extractBtn.textContent = "Extracting...";
    extractStatus.textContent = "Reading the label. This may take a moment.";

    try {
        const response = await fetch(API_BASE_URL + "/extract-ingredients", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ image: imageBase64 })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Ingredient extraction failed.");
        }

        ingredientsReview.value = data.extracted_ingredients || "";
        reviewSection.hidden = false;
        analyzeBtn.disabled = !ingredientsReview.value.trim();

        if (data.ocr_confidence !== null && data.ocr_confidence !== undefined) {
            ocrConfidence.textContent =
                "Approximate OCR word confidence: " + data.ocr_confidence +
                "%. Please verify the text against the package.";
        } else {
            ocrConfidence.textContent =
                "OCR confidence could not be calculated. Please check the text carefully.";
        }

        if (!data.ingredient_heading_found) {
            extractStatus.textContent =
                "We could not clearly identify an Ingredients heading. Please carefully edit the text.";
        } else {
            extractStatus.textContent =
                "Ingredients extracted. Review and correct the text below.";
        }

        reviewSection.scrollIntoView({ behavior: "smooth" });

    } catch (error) {
        console.error("OCR error:", error);
        extractStatus.textContent = "Could not extract ingredients: " + error.message;
    } finally {
        extractBtn.disabled = !imageBase64;
        extractBtn.textContent = "Extract Ingredients";
    }
});

ingredientsReview.addEventListener("input", function() {
    analyzeBtn.disabled = !ingredientsReview.value.trim();
});


// =====================================
// STEP 2: ANALYZE REVIEWED INGREDIENTS
// =====================================

analyzeBtn.addEventListener("click", async function() {
    const ingredients = ingredientsReview.value.trim();

    if (!ingredients) {
        alert("Please enter or correct the ingredient list first.");
        return;
    }

    analyzeBtn.disabled = true;
    analyzeBtn.textContent = "Analyzing...";
    resultSection.style.display = "none";

    try {
        const response = await fetch(API_BASE_URL + "/analyze", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                profile: getProfile(),
                ingredients: ingredients
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Food analysis failed.");
        }

        renderAnalysis(data);

    } catch (error) {
        console.error("Analysis error:", error);
        resultSection.style.display = "block";
        verdict.innerHTML = "<h2>Analysis Error</h2><p>" +
            escapeHTML(error.message) + "</p>";
        ingredientsBox.innerHTML = "";
        analysisCards.innerHTML = "";
        resultSection.scrollIntoView({ behavior: "smooth" });

    } finally {
        analyzeBtn.disabled = !ingredientsReview.value.trim();
        analyzeBtn.textContent = "Analyze Food";
    }
});


// =====================================
// DISPLAY ANALYSIS
// =====================================

function renderAnalysis(data) {
    const ratingClass = String(data.rating || "").toLowerCase();

    verdict.innerHTML = `
        <div class="verdict-header">
            <h2>Food Analysis Results</h2>
            <span class="rating-badge ${escapeHTML(ratingClass)}">
                ${escapeHTML(data.rating || "Unavailable")}
            </span>
        </div>
        <p class="score-line"><strong>Score:</strong> ${escapeHTML(data.score ?? "N/A")}/100</p>
        <p><strong>Compromise Level:</strong> ${escapeHTML(data.compromise_level || "N/A")}</p>
    `;

    ingredientsBox.innerHTML = `
        <div class="result-block">
            <h3>Ingredients Analyzed</h3>
            <p>${escapeHTML(data.extracted_ingredients || ingredientsReview.value)}</p>
        </div>
    `;

    analysisCards.innerHTML = `
        <div class="result-block">
            <h3>Why this rating?</h3>
            ${formatResult(data.why)}
        </div>
        <div class="result-block">
            <h3>Potential Benefits</h3>
            ${formatResult(data.benefits)}
        </div>
        <div class="result-block">
            <h3>Potential Risks</h3>
            ${formatResult(data.risks)}
        </div>
        <div class="result-block">
            <h3>Impact on Health Conditions</h3>
            ${formatResult(data.condition_impact)}
        </div>
        <div class="result-block">
            <h3>Advice</h3>
            ${formatResult(data.advice)}
        </div>
        <div class="result-block">
            <h3>Nutrition Analysis</h3>
            ${formatResult(data.nutrition_analysis)}
        </div>
        <div class="result-block">
            <h3>Risk Flags</h3>
            ${formatResult(data.risk_flags)}
        </div>
        <div class="result-block">
            <h3>Positive Indicators</h3>
            ${formatResult(data.positive_indicators)}
        </div>
        <div class="result-block">
            <h3>Confidence</h3>
            ${formatResult(data.confidence)}
        </div>
        <div class="result-block">
            <h3>Uncertainty Notes</h3>
            ${formatResult(data.uncertainty_notes)}
        </div>
        <p class="disclaimer">${escapeHTML(data.disclaimer || "")}</p>
    `;

    resultSection.style.display = "block";
    resultSection.scrollIntoView({ behavior: "smooth" });
}


// =====================================
// RESET FOR ANOTHER PRODUCT
// =====================================

resetBtn.addEventListener("click", function() {
    imageBase64 = null;
    fileInput.value = "";
    cameraInput.value = "";
    ingredientsReview.value = "";

    if (preview.dataset.objectUrl) {
        URL.revokeObjectURL(preview.dataset.objectUrl);
        delete preview.dataset.objectUrl;
    }

    preview.removeAttribute("src");
    preview.style.display = "none";

    extractBtn.disabled = true;
    analyzeBtn.disabled = true;
    extractBtn.textContent = "Extract Ingredients";
    analyzeBtn.textContent = "Analyze Food";

    extractStatus.textContent = "";
    ocrConfidence.textContent = "";
    reviewSection.hidden = true;
    resultSection.style.display = "none";

    document.getElementById("upload-section").scrollIntoView({
        behavior: "smooth"
    });
});