# TreadTrackr v2 — Dually + optional 3rd axle + optional 3‑zone measurements

A small Streamlit app designed for **fast tread entry** and **at‑a‑glance** status.

## Key features
- Dually layout on axles 2+ (LI/LO/RI/RO)
- Configurable **2 or 3 axles**
- Optional measurement zones: **Center only** OR **Inner/Center/Outer**
- Dashboard sorts **most urgent vans first**
- Stores data in:
  - SQLite by default (`tread_tracker.db`)
  - OR Postgres (Supabase) if you set `DATABASE_URL`

## Run (local SQLite)
```bash
python -m venv .venv
# mac/linux:
source .venv/bin/activate
# windows:
# .venv\Scripts\activate

pip install -r requirements.txt
streamlit run app.py
```

## Run with Supabase (Postgres)
Set `DATABASE_URL` to your Supabase Postgres connection string.

### Mac/Linux
```bash
export DATABASE_URL="postgresql://..."
streamlit run app.py
```

### Windows (PowerShell)
```powershell
$env:DATABASE_URL="postgresql://..."
streamlit run app.py
```

Then the app will use Postgres automatically.
