import io
import csv
import json
import os
import base64
from datetime import datetime, timezone
import anthropic
import gspread
from google.oauth2.service_account import Credentials as SACredentials
from google.oauth2.credentials import Credentials as OAuthCredentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from flask import Flask, render_template, request, jsonify, send_file

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024  # 32MB

TOKEN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gmail_token.json")

client = anthropic.Anthropic()

ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "webp"}
MEDIA_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
}

EXTRACTION_PROMPT = """\
You are a mortgage data extraction specialist. Carefully analyze this rate sheet and extract every mortgage rate listed.

Return ONLY a valid JSON array. Each object must have exactly these fields:
- "lender_name": string — the lending institution name
- "rate_type": string — "Fixed" or "Variable"
- "term_length": string — e.g. "1 Year", "2 Year", "3 Year", "5 Year", "10 Year"
- "rate_percentage": number — e.g. 5.99

If a field is unclear, make your best inference. Do not include markdown, explanation, or any text outside the JSON array.

Example:
[
  {"lender_name": "TD Bank", "rate_type": "Fixed", "term_length": "5 Year", "rate_percentage": 5.99},
  {"lender_name": "TD Bank", "rate_type": "Variable", "term_length": "3 Year", "rate_percentage": 4.75}
]"""


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def build_content(file_data, ext):
    b64 = base64.standard_b64encode(file_data).decode("utf-8")
    media_type = MEDIA_TYPES[ext]

    if ext == "pdf":
        source_block = {
            "type": "document",
            "source": {"type": "base64", "media_type": media_type, "data": b64},
        }
    else:
        source_block = {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": b64},
        }

    return [source_block, {"type": "text", "text": EXTRACTION_PROMPT}]


def parse_claude_json(text):
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:-1] if lines[-1] == "```" else lines[1:])
    return json.loads(text)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/extract", methods=["POST"])
def extract():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded."}), 400

    file = request.files["file"]
    if not file.filename:
        return jsonify({"error": "No file selected."}), 400

    ext = file.filename.rsplit(".", 1)[-1].lower()
    if not allowed_file(file.filename):
        return jsonify({"error": f"Unsupported file type '.{ext}'. Use PDF, PNG, JPG, or WebP."}), 400

    file_data = file.read()
    content = build_content(file_data, ext)

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        messages=[{"role": "user", "content": content}],
    )

    raw = message.content[0].text
    rates = parse_claude_json(raw)

    if not isinstance(rates, list):
        return jsonify({"error": "Unexpected response format from Claude."}), 500

    return jsonify({"rates": rates, "filename": file.filename})


@app.route("/download", methods=["POST"])
def download():
    data = request.get_json()
    rates = data.get("rates", [])
    filename = data.get("filename", "rate_sheet").rsplit(".", 1)[0]

    output = io.StringIO()
    fieldnames = ["lender_name", "rate_type", "term_length", "rate_percentage"]
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rates)

    return send_file(
        io.BytesIO(output.getvalue().encode("utf-8")),
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"{filename}_rates.csv",
    )


SHEETS_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
GMAIL_SCOPES  = ["https://www.googleapis.com/auth/gmail.readonly"]
SHEET_COLUMNS = ["lender_name", "lendee", "rate_type", "term_length", "rate_percentage", "timestamp", "source"]
HEADER_ROW    = ["Lender", "Lendee", "Rate Type", "Term", "Rate (%)", "Timestamp", "Source"]
MIME_TO_EXT   = {
    "application/pdf": "pdf",
    "image/jpeg":      "jpg",
    "image/png":       "png",
    "image/webp":      "webp",
}
LENDER_PROMPT = (
    "Does this email contain mortgage rate information or a rate sheet? "
    "Answer only 'yes' or 'no'."
)


def get_sheet():
    creds_path = os.environ.get("GOOGLE_CREDENTIALS_FILE")
    sheet_id   = os.environ.get("GOOGLE_SHEET_ID")
    if not creds_path or not sheet_id:
        raise RuntimeError("GOOGLE_CREDENTIALS_FILE and GOOGLE_SHEET_ID must be set.")
    creds = SACredentials.from_service_account_file(creds_path, scopes=SHEETS_SCOPES)
    gc    = gspread.authorize(creds)
    return gc.open_by_key(sheet_id).sheet1


def next_customer_number(sheet):
    values = sheet.col_values(2)  # "Lendee" is column B
    highest = 0
    for cell in values[1:]:       # skip header
        if cell.lower().startswith("customer "):
            try:
                n = int(cell.split()[-1])
                if n > highest:
                    highest = n
            except ValueError:
                pass
    return highest + 1


def _save_token(creds):
    with open(TOKEN_PATH, "w") as fh:
        fh.write(creds.to_json())


def get_gmail_service():
    creds = None
    if os.path.exists(TOKEN_PATH):
        creds = OAuthCredentials.from_authorized_user_file(TOKEN_PATH, GMAIL_SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _save_token(creds)
        else:
            raise RuntimeError("Run python auth_setup.py first to authenticate Gmail.")

    return build("gmail", "v1", credentials=creds)


def is_lender_rate_sheet(subject, sender, snippet):
    resp = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=5,
        messages=[{
            "role": "user",
            "content": (
                f"{LENDER_PROMPT}\n\n"
                f"From: {sender}\n"
                f"Subject: {subject}\n"
                f"Preview: {snippet}"
            ),
        }],
    )
    return resp.content[0].text.strip().lower().startswith("yes")


def collect_media_parts(payload):
    """Recursively collect all PDF/image parts — attached or inline."""
    found = []
    for part in payload.get("parts", []):
        if part.get("mimeType", "") in MIME_TO_EXT:
            body = part.get("body", {})
            if body.get("attachmentId") or body.get("data"):
                found.append(part)
        found.extend(collect_media_parts(part))
    return found


def get_part_bytes(service, msg_id, part):
    body = part.get("body", {})
    if body.get("attachmentId"):
        att  = service.users().messages().attachments().get(
            userId="me", messageId=msg_id, id=body["attachmentId"]
        ).execute()
        raw = att["data"]
    else:
        raw = body.get("data", "")
    raw += "=" * (-len(raw) % 4)
    return base64.b64decode(raw.replace("-", "+").replace("_", "/"))


@app.route("/push-to-sheets", methods=["POST"])
def push_to_sheets():
    data  = request.get_json()
    rates = data.get("rates", [])
    if not rates:
        return jsonify({"error": "No rates to push."}), 400

    try:
        sheet      = get_sheet()
        if not sheet.row_values(1):
            sheet.append_row(HEADER_ROW)
        customer_n = next_customer_number(sheet)
        lendee     = f"Customer {customer_n}"
        timestamp  = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = [
            [
                r.get("lender_name", ""),
                lendee,
                r.get("rate_type", ""),
                r.get("term_length", ""),
                r.get("rate_percentage", ""),
                timestamp,
                "Manual Upload",
            ]
            for r in rates
        ]
        sheet.append_rows(rows, value_input_option="USER_ENTERED")
        return jsonify({"lendee": lendee, "rows_added": len(rows)})
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 500
    except Exception as e:
        return jsonify({"error": f"Google Sheets error: {e}"}), 500


@app.route("/scan-gmail", methods=["POST"])
def scan_gmail():
    try:
        gmail = get_gmail_service()
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 500

    try:
        result = gmail.users().messages().list(
            userId="me", labelIds=["UNREAD"], maxResults=50
        ).execute()
    except Exception as e:
        return jsonify({"error": f"Gmail API error: {e}"}), 500

    messages   = result.get("messages", [])
    scanned    = len(messages)
    checked    = 0
    identified = 0
    with_media = 0
    rows_added = 0

    try:
        sheet = get_sheet()
        if not sheet.row_values(1):
            sheet.append_row(HEADER_ROW)
        customer_n = next_customer_number(sheet)
    except Exception as e:
        return jsonify({"error": f"Google Sheets error: {e}"}), 500

    for msg_ref in messages:
        try:
            msg = gmail.users().messages().get(
                userId="me", id=msg_ref["id"], format="full"
            ).execute()
        except Exception:
            continue

        hdr_map = {h["name"]: h["value"] for h in msg["payload"].get("headers", [])}
        subject = hdr_map.get("Subject", "(no subject)")
        sender  = hdr_map.get("From", "")
        snippet = msg.get("snippet", "")

        checked += 1
        if not is_lender_rate_sheet(subject, sender, snippet):
            continue

        identified += 1
        media_parts = collect_media_parts(msg["payload"])
        if not media_parts:
            continue

        with_media += 1
        lendee     = f"Customer {customer_n}"
        timestamp  = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        for part in media_parts:
            ext = MIME_TO_EXT.get(part.get("mimeType", ""))
            if not ext:
                continue
            try:
                att_data = get_part_bytes(gmail, msg_ref["id"], part)
                content  = build_content(att_data, ext)
                response = client.messages.create(
                    model="claude-sonnet-4-6",
                    max_tokens=4096,
                    messages=[{"role": "user", "content": content}],
                )
                rates = parse_claude_json(response.content[0].text)
                if isinstance(rates, list) and rates:
                    new_rows = [
                        [
                            r.get("lender_name", ""),
                            lendee,
                            r.get("rate_type", ""),
                            r.get("term_length", ""),
                            r.get("rate_percentage", ""),
                            timestamp,
                            subject,
                        ]
                        for r in rates
                    ]
                    sheet.append_rows(new_rows, value_input_option="USER_ENTERED")
                    rows_added += len(new_rows)
            except Exception:
                continue

        customer_n += 1

    return jsonify({
        "scanned":    scanned,
        "checked":    checked,
        "identified": identified,
        "with_media": with_media,
        "rows_added": rows_added,
    })



@app.route("/auth/gmail/status")
def auth_gmail_status():
    if not os.path.exists(TOKEN_PATH):
        return jsonify({"connected": False})
    try:
        creds = OAuthCredentials.from_authorized_user_file(TOKEN_PATH, GMAIL_SCOPES)
        if creds.valid:
            return jsonify({"connected": True})
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _save_token(creds)
            return jsonify({"connected": True})
    except Exception:
        pass
    return jsonify({"connected": False})


if __name__ == "__main__":
    app.run(debug=True, port=5050)
