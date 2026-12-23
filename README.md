# WVMA Chatbot

A Flask chatbot for the [West Valley Muslim Association](https://wvmuslim.org). It answers questions about prayer times, Jumu'ah, campus locations, upcoming events, contact details, and donations.

Prayer times, Jumu'ah, events, and homepage facts are read from the live mosque website. General questions fall back to Gemini.

## Setup

1. Create a virtual environment and install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. Copy the example env file and add a Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey):

```bash
cp .env.example .env
```

3. Start the app:

```bash
python app.py
```

Open [http://127.0.0.1:5001](http://127.0.0.1:5001).

## Live data

The chatbot refreshes these sources from `wvmuslim.org` and caches them for 5 minutes:

- Daily prayer times and Jumu'ah from `/prayer/`
- Upcoming events from the Events Calendar API
- Phone number, donation link, and campus addresses from the homepage

Keep `.env` and `credentials.json` local. They are ignored by git.
