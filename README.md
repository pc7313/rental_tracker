[assets/rental_tracker_home_word_map.jpg]
# Denso Rental Tracker (Southfield & Metro West MI)

A zero-build, static **GitHub Pages** rental tracker anchored to **24777 Denso Drive, Southfield, MI 48033**, preloaded with 28 verified 2BR apartment & condo listings (researched **December 20, 2026**) across Southfield, Novi, Northville, Farmington Hills, Livonia, and border communities.

## Files in This Repository

| File | Purpose |
| :--- | :--- |
| `index.html` | Single-file frontend app that loads `./listings.json` (with embedded `file://` fallback). Includes filters, drive-time badges, status tracking, quick feedback, post-visit reviews, adaptive scoring, **Add Listing**, and CSV/JSON export/import. |
| `listings.json` | Verified listings catalog (`lastUpdated`, `commuteAnchor`, `listings`). |
| `incoming_listings.json` | Queue (`[]`) for new candidate listings from email alerts or manual commits. |
| `scripts/update_listings.py` | Python 3 stdlib script (no `pip install` needed) that deduplicates `incoming_listings.json`, optionally geocodes & calculates off-peak drive times to Denso Dr via Nominatim + OSRM, validates JSON integrity, and merges into `listings.json`. |
| `.github/workflows/update-listings.yml` | GitHub Actions workflow (daily cron, manual button, and push on `incoming_listings.json`) that runs the updater and commits changes back to `main`. |
| `apps_script/gmail_alert_parser.gs` | Optional Google Apps Script to parse unread Zillow, Apartments.com, and Realtor.com alert emails into `incoming_listings.json`. |

---

## 1. Create a GitHub Repo & Upload

### Option A: Web Upload (Fastest)
1. Go to [github.com/new](https://github.com/new) and create a repository (e.g., `denso-rental-tracker`).
2. Extract `denso-rental-tracker-repo.zip` on your computer.
3. Click **uploading an existing file** and drag the **contents** inside `denso-rental-tracker/` (including the hidden `.github` folder!) into the repo, then commit to `main`.

### Option B: Git CLI
```bash
cd denso-rental-tracker
git init
git branch -M main
git add .
git commit -m "Initial commit: Denso rental tracker"
git remote add origin https://github.com/<YOUR_USERNAME>/denso-rental-tracker.git
git push -u origin main
```

---

## 2. Enable GitHub Pages

1. In your repo, open **Settings → Pages**.
2. Under **Build and deployment → Source**, choose **Deploy from a branch**.
3. Set **Branch** to `main` and folder to `/ (root)`, then click **Save**.
4. After ~30–60 seconds, your live tracker will be available at:
   `https://<YOUR_USERNAME>.github.io/denso-rental-tracker/`

---

## 3. Test the Automated Updater (GitHub Actions)

1. Open the **Actions** tab in your repo.
2. Select **Update Rental Listings** in the left sidebar.
3. Click **Run workflow → Run workflow** to verify it runs cleanly.
4. Any time you add items to `incoming_listings.json` and push (or when the daily 12:00 UTC cron fires), the action deduplicates them, estimates drive times to 24777 Denso Dr, flags them `"isNew": true`, updates `lastUpdated`, and clears `incoming_listings.json`.

You can also run it locally with Python 3:
```bash
python3 scripts/update_listings.py --dry-run
```

---

## 4. (Optional) Connect Gmail Saved-Search Alerts

1. Open [script.google.com](https://script.google.com) → **New project**.
2. Paste `apps_script/gmail_alert_parser.gs` into `Code.gs` and save.
3. Create a **Fine-grained Personal Access Token** on GitHub with **Contents: Read and write** permission for only this repo.
4. In Apps Script, go to **Project Settings → Script Properties** and add:
   - `GITHUB_TOKEN`: your token
   - `GITHUB_OWNER`: your GitHub username
   - `GITHUB_REPO`: `denso-rental-tracker`
5. Run `processRentalAlertEmails()` once manually to grant permissions.
6. Open **Triggers → Add Trigger** to run `processRentalAlertEmails` every 1–6 hours.

Unread alert emails from Zillow, Apartments.com, and Realtor.com will be labeled `RentalTracker/Processed`, marked read, and queued in `incoming_listings.json` — automatically triggering the GitHub Action!

---

## 5. Privacy & Browser Data (`localStorage`)

Your personal choices (**Save**, **Want to Tour**, **Visited**, **Skip**), quick feedback tags, post-visit tour reviews, confirmed rent/fee overrides, and manually added listings are stored **privately in your browser's `localStorage`** — nothing personal is ever pushed to GitHub.

Use **Export JSON** regularly to back up your data or move it between devices (phone/laptop) with **Import JSON**.
