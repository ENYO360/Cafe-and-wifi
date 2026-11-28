# Desk & Brew: laptop-friendly cafés in London

A Flask website built on the Day 66 `cafes.db` data (21 cafés).

- Browse, search by name or area, filter by Wi-Fi / sockets / toilet / calls, and sort by price or seats
- A page for every café
- Anyone can add a café (checked, and limited to 5 per hour per visitor)
- Only an admin can delete a café
- A small JSON API: `/api/cafes` (same filters as the site) and `/api/cafes/<id>`

## Run it on your computer

```bash
python -m venv .venv
.venv\Scripts\activate            # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py                     # open http://127.0.0.1:5000
```

The first time you run it, the console prints a temporary **admin password**. To choose your own:

```bash
set ADMIN_PASSWORD=my-password    # Mac/Linux: export ADMIN_PASSWORD=my-password
```

Log in at `/admin` to see the Delete buttons.

## Deploy on Render

1. Push this folder to a GitHub repository (`app.py` must be at the top level).
2. On Render: **New +** > **Web Service** > pick the repository.
3. Build command `pip install -r requirements.txt`, start command `gunicorn app:app`, instance type Free.
4. Under **Environment**, add `ADMIN_PASSWORD` (your choice) and `SECRET_KEY` (any long random text).
   (Or use **New +** > **Blueprint**, which reads `render.yaml` and sets this up for you.)

### Important: free-plan changes are not permanent

Render's free web services reset their files when they restart or redeploy, so cafés added or deleted
on the live site go back to what is in `cafes.db`. To keep changes, create a Render Postgres database,
add `psycopg2-binary` to `requirements.txt`, and set the `DATABASE_URL` environment variable to its
connection string. The app creates the table and fills it from `cafes.db` on first start.
