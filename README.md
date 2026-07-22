# Mortgage Rate Scanner

A web app that extracts mortgage rates from uploaded rate sheets and a Gmail inbox, then logs them to Google Sheets.

## Features

- Upload a PDF or image of a rate sheet — Claude extracts every rate automatically
- Scan your Gmail inbox for unread rate sheet emails (attachments + inline images)
- Send extracted rates to a Google Sheet with one click
- Download results as CSV
- Filter and sort the extracted rate table by lender, type, term, or rate

## Setup

### 1. Install dependencies

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Get an Anthropic API key

Sign up at [console.anthropic.com](https://console.anthropic.com) and create an API key.

### 3. Set up Google Sheets (service account)

1. Go to [Google Cloud Console](https://console.cloud.google.com) and create a project
2. Enable the **Google Sheets API**
3. Create a **Service Account** and download its JSON key — save it as `credentials.json`
4. Share your Google Sheet with the service account email (Editor access)
5. Copy the Sheet ID from its URL: `https://docs.google.com/spreadsheets/d/SHEET_ID/edit`

### 4. Set up Gmail scanning (OAuth)

1. In the same Google Cloud project, enable the **Gmail API**
2. Go to **Credentials → Create Credentials → OAuth 2.0 Client ID**, choose **Desktop app**
3. Download the JSON and save it as `gmail_oauth_credentials.json`
4. Authenticate once:

```bash
python auth_setup.py
```

This opens a browser sign-in and saves `gmail_token.json` locally. You only need to do this once.

### 5. Configure environment variables

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export GOOGLE_CREDENTIALS_FILE=/path/to/credentials.json
export GOOGLE_SHEET_ID=your_sheet_id
```

### 6. Run

```bash
source venv/bin/activate
python app.py
```

Open [http://localhost:5050](http://localhost:5050).

## Google Sheet columns

| Column | Description |
|--------|-------------|
| Lender | Lending institution name |
| Lendee | Customer 1, Customer 2, … (increments per upload session) |
| Rate Type | Fixed or Variable |
| Term | e.g. 5 Year |
| Rate (%) | e.g. 5.99 |
| Timestamp | UTC time the row was written |
| Source | Filename, email subject, or "Manual Upload" |

## File overview

| File | Purpose |
|------|---------|
| `app.py` | Flask app — upload, extract, Sheets, Gmail scan routes |
| `auth_setup.py` | One-time Gmail OAuth setup |
| `templates/index.html` | Frontend UI |
| `requirements.txt` | Python dependencies |

## Security notes

`credentials.json`, `gmail_oauth_credentials.json`, and `gmail_token.json` are excluded from version control via `.gitignore`. Never commit them.
