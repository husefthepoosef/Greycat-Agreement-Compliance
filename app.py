import os
import json
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import Flask, request, jsonify, render_template, redirect, url_for, session

import anthropic

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50MB max upload
app.secret_key = os.environ.get("SECRET_KEY", "change-this-in-production")

# On Railway, store files in /data (persistent volume). Locally, use ./policies
POLICIES_DIR = Path(os.environ.get("STORAGE_PATH", "./policies"))
METADATA_FILE = POLICIES_DIR / "metadata.json"
POLICIES_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {".pdf", ".txt", ".docx"}


# ── Password protection ───────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        app_password = os.environ.get("APP_PASSWORD", "")
        if not app_password:
            error = "APP_PASSWORD is not configured. Please contact your administrator."
        elif password == app_password:
            session["logged_in"] = True
            return redirect(url_for("index"))
        else:
            error = "Incorrect password. Please try again."
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Helpers ───────────────────────────────────────────────────────────────────

def load_metadata() -> dict:
    if METADATA_FILE.exists():
        with open(METADATA_FILE) as f:
            return json.load(f)
    return {}


def save_metadata(metadata: dict):
    with open(METADATA_FILE, "w") as f:
        json.dump(metadata, f, indent=2)


def allowed_file(filename: str) -> bool:
    return Path(filename).suffix.lower() in ALLOWED_EXTENSIONS


def read_file_content(file_path: Path) -> tuple[str, str]:
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        import base64
        with open(file_path, "rb") as f:
            return "application/pdf", base64.standard_b64encode(f.read()).decode()
    else:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            return "text/plain", f.read()


def build_document_block(media_type: str, content: str, title: str) -> dict:
    if media_type == "application/pdf":
        return {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": content},
            "title": title,
        }
    else:
        return {
            "type": "document",
            "source": {"type": "text", "media_type": "text/plain", "data": content},
            "title": title,
        }


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
@login_required
def index():
    metadata = load_metadata()
    policies = list(metadata.values())
    policies.sort(key=lambda p: p["uploaded_at"], reverse=True)
    return render_template("index.html", policies=policies)


@app.route("/policies/upload", methods=["POST"])
@login_required
def upload_policy():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    name = request.form.get("name", "").strip()

    if not file.filename:
        return jsonify({"error": "No file selected"}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": "Unsupported file type. Use PDF, TXT, or DOCX."}), 400

    policy_id = str(uuid.uuid4())[:8]
    original_name = Path(file.filename).name
    suffix = Path(file.filename).suffix.lower()
    stored_name = f"{policy_id}{suffix}"
    file_path = POLICIES_DIR / stored_name

    file.save(file_path)

    metadata = load_metadata()
    metadata[policy_id] = {
        "id": policy_id,
        "name": name or original_name,
        "original_filename": original_name,
        "stored_filename": stored_name,
        "uploaded_at": datetime.now().isoformat(),
        "size_bytes": file_path.stat().st_size,
    }
    save_metadata(metadata)

    return jsonify({"success": True, "policy": metadata[policy_id]})


@app.route("/policies/<policy_id>", methods=["DELETE"])
@login_required
def delete_policy(policy_id):
    metadata = load_metadata()
    if policy_id not in metadata:
        return jsonify({"error": "Policy not found"}), 404

    file_path = POLICIES_DIR / metadata[policy_id]["stored_filename"]
    if file_path.exists():
        file_path.unlink()

    del metadata[policy_id]
    save_metadata(metadata)

    return jsonify({"success": True})


@app.route("/compare", methods=["POST"])
@login_required
def compare():
    if "agreement" not in request.files:
        return jsonify({"error": "No consultancy agreement provided"}), 400

    agreement_file = request.files["agreement"]
    if not agreement_file.filename:
        return jsonify({"error": "No file selected"}), 400
    if not allowed_file(agreement_file.filename):
        return jsonify({"error": "Unsupported file type. Use PDF, TXT, or DOCX."}), 400

    metadata = load_metadata()
    if not metadata:
        return jsonify({"error": "No insurance policies stored. Please upload at least one policy first."}), 400

    temp_id = str(uuid.uuid4())[:8]
    suffix = Path(agreement_file.filename).suffix.lower()
    temp_path = POLICIES_DIR / f"temp_{temp_id}{suffix}"
    agreement_file.save(temp_path)

    try:
        content_blocks = []

        for policy in metadata.values():
            policy_path = POLICIES_DIR / policy["stored_filename"]
            if not policy_path.exists():
                continue
            media_type, content = read_file_content(policy_path)
            content_blocks.append(build_document_block(media_type, content, f"INSURANCE POLICY: {policy['name']}"))

        agreement_media_type, agreement_content = read_file_content(temp_path)
        content_blocks.append(build_document_block(
            agreement_media_type, agreement_content,
            f"CONSULTANCY AGREEMENT: {agreement_file.filename}"
        ))

        policy_names = [p["name"] for p in metadata.values()]
        content_blocks.append({
            "type": "text",
            "text": f"""You are an expert insurance and legal analyst specialising in consultancy agreements.

I have provided you with the following insurance policies:
{chr(10).join(f"- {name}" for name in policy_names)}

And a consultancy agreement to review.

Please analyse the consultancy agreement against the insurance policies and provide a comprehensive coverage report structured as follows:

## COVERAGE ANALYSIS REPORT

### 1. CONSULTANCY AGREEMENT SUMMARY
Briefly summarise the key obligations, liabilities, and risk areas in the consultancy agreement.

### 2. INSURANCE POLICIES SUMMARY
Briefly summarise what each policy covers.

### 3. COVERAGE MATCHES ✅
List the specific risks, liabilities, and obligations in the agreement that ARE covered by the insurance policies. For each match, specify:
- The risk/obligation from the agreement
- Which policy covers it
- Any relevant coverage limits or conditions

### 4. COVERAGE GAPS ⚠️
List the specific risks, liabilities, and obligations in the agreement that are NOT adequately covered. For each gap, specify:
- The risk/obligation from the agreement
- Why it's not covered
- Recommended action (e.g., additional policy needed, negotiate clause removal)

### 5. PARTIAL COVERAGE / CONDITIONS 🔶
List areas where coverage exists but may be insufficient or conditional:
- What's partially covered
- What conditions or limitations apply
- Recommended action

### 6. KEY RISKS SUMMARY
A brief executive summary of the top 3-5 risks posed by this agreement given the current insurance coverage, ranked by severity.

### 7. RECOMMENDATIONS
Specific, actionable recommendations before signing this agreement.

Be precise, reference specific clauses from the agreement and specific policy terms where relevant. Flag any indemnification clauses, liability caps, IP ownership clauses, data protection obligations, or professional liability requirements."""
        })

        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            return jsonify({"error": "ANTHROPIC_API_KEY is not configured."}), 500

        client = anthropic.Anthropic(api_key=api_key)

        with client.messages.stream(
            model="claude-opus-4-6",
            max_tokens=8000,
            thinking={"type": "adaptive"},
            messages=[{"role": "user", "content": content_blocks}],
        ) as stream:
            result_text = stream.get_final_message()

        analysis = ""
        for block in result_text.content:
            if block.type == "text":
                analysis = block.text
                break

        return jsonify({
            "success": True,
            "analysis": analysis,
            "agreement_name": agreement_file.filename,
            "policies_compared": policy_names,
        })

    finally:
        if temp_path.exists():
            temp_path.unlink()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
