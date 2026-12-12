# Start here: from zero to submitted

Total time: about 1–2 hours if nothing goes wrong. Do the steps in order.

## Step 1 — Create the database (Supabase, 10 min)
1. Go to supabase.com → sign in with GitHub → **New project**.
2. Name it `prosperity-vs-planet`, set a database password **(save it!)**,
   pick a US East region, Free plan. Wait ~2 minutes.
3. Click **Connect** (top of the dashboard) → choose **Session pooler**.
   Copy the URI. It looks like
   `postgresql://postgres.xxxx:[YOUR-PASSWORD]@aws-0-us-east-1.pooler.supabase.com:5432/postgres`
   Replace `[YOUR-PASSWORD]` with your password and add `?sslmode=require` at the end.
   (Use the *pooler*, not "Direct connection": Streamlit Cloud cannot reach the direct one.)
   If your password has symbols like `@ # / ?`, choose a new password made only of letters and numbers.

## Step 2 — Run it on your computer (20 min)
Needs Python 3.11 or newer (`python --version`).
```bash
cd prosperity-vs-planet
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```
Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and paste your URI inside the quotes.
```bash
python etl.py            # loads everything; should end with "Done in ..."
python etl.py            # run it AGAIN: it should say 0 inserted, 0 updated (proves it is rerunnable)
streamlit run app.py     # opens the app in your browser
```
If anything errors, copy the full error message to Claude.

## Step 3 — Put it on GitHub (10 min)
Create a **public** repo named `prosperity-vs-planet` on github.com, then:
```bash
git init
git add .
git commit -m "Prosperity vs. Planet final project"
git branch -M main
git remote add origin https://github.com/YOUR-USER/prosperity-vs-planet.git
git push -u origin main
```
Check on GitHub that `secrets.toml` is **not** there (only the `.example` file).

## Step 4 — Deploy the app (10 min)
1. Go to share.streamlit.io → sign in with GitHub → **Create app** → from your repo.
2. Main file: `app.py`. Under **Advanced settings** pick Python 3.12 and paste into Secrets:
   `DATABASE_URL = "your-uri-here"`
3. Deploy. You now have a `https://….streamlit.app` link.

## Step 5 — Finish the write-up (20 min)
In `README.md`: replace `YOUR-APP`, `YOUR NAME` and `YOUR-USER`. Then open the app and
add 3–4 sentences under "What I built" about what you found (for example, how many
countries absolutely decoupled from 2005 to the latest year, and which big ones).

## Step 6 — Submit
Submit your GitHub repo URL (the README links to the live app and contains the written explanation).

## Also overdue — handle today
- **Presentation video (was due Dec 8):** email your instructor now. Ask if you can still submit one.
- **Database selection Excel (was due Nov 3, 5% of the grade):** use `DATABASE_SELECTION.md` to fill in the template.
