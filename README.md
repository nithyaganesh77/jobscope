# JobScope v2

**Worldwide Job Finder + Eligibility & Requirements Extractor** across 210 global job boards (`config/sites.yaml`) and any custom employer ATS or careers URL.

> **Safety Notice:** Confirm on the employer's official careers page. Never pay a fee for a job.

---

## What It Does

1. **Multi-Site Job Discovery**: Searches selected sites from the 210-site registry (`api`, `rss`, polite `auto` crawling, and `manual` deep links) plus custom company careers URLs (auto-detecting **Greenhouse, Lever, Ashby, SmartRecruiters, Workday**, or falling back to Playwright).
2. **Official Employer Verification**: Follows aggregator links to the employer's official posting when permitted and parses `schema.org/JobPosting` JSON-LD before LLM extraction.
3. **Strict Requirements Extraction**: Extracts experience, education/batch/CGPA/10th/12th rules, required vs. preferred skills, visa sponsorship, language levels, compensation, selection process, and verbatim evidence quotes (with English translations for non-English postings).
4. **Eligibility & Resume Gap Analysis**: Compares every posting against `profile.yaml`, producing `Eligible` / `Partially eligible` / `Not eligible` / `Unknown`, hard-check breakdowns, resume keywords to add, learn-first skill gaps, prep tips, and scam/caution warnings.
5. **Deduplication & Exports**: Deduplicates cross-site postings (preferring employer-verified listings), tags unseen jobs as `NEW` in SQLite, and exports to **CSV (Excel-ready), JSON, TXT, and Markdown**.

---

## Setup (Windows 11 PowerShell)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium
copy .env.example .env
copy profile.example.yaml profile.yaml
python -m jobscope serve
```

This opens `http://127.0.0.1:8000` in your browser. `HOST` and `PORT` in `.env` change the address. Run the tests with `pytest -q`.

> Don't use `uvicorn --reload` for searches on Windows. Reload mode uses an event loop that can't start the crawler's browser, so sites that need JavaScript return few or no jobs.

---

## API Keys

Add at least one LLM key (`GEMINI_API_KEY` or `GROQ_API_KEY`) to `.env`. Job-site API keys are optional — any site missing its key is cleanly skipped with `"needs API key (<ENV NAME>)"` while the rest of the run continues.

| Env Variable(s) | Site Unlocked | Signup / Docs URL | Notes |
| :--- | :--- | :--- | :--- |
| `GEMINI_API_KEY` | Primary LLM (`gemini-2.5-flash`) | https://aistudio.google.com/ | Free tier available |
| `GROQ_API_KEY` | Fallback LLM (`openai/gpt-oss-120b`) | https://console.groq.com/ | Free tier available |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Adzuna (IN, GB, US, DE, AU, CA, SG) | https://developer.adzuna.com/ | Free developer tier |
| `JOOBLE_API_KEY` | Jooble (Global) | https://jooble.org/api/about | Free partner key |
| `CAREERJET_AFFID` | Careerjet (Global) | https://www.careerjet.com/partners/api/ | Free affiliate ID |
| `USAJOBS_API_KEY`, `USAJOBS_EMAIL` | USAJOBS (US Federal) | https://developer.usajobs.gov/ | Free API key |
| `REED_API_KEY` | Reed (UK) | https://www.reed.co.uk/developers/jobseeker | Free API key |
| `FRANCETRAVAIL_CLIENT_ID`, `FRANCETRAVAIL_CLIENT_SECRET` | France Travail (France) | https://francetravail.io/ | Free OAuth2 app |
| `RELIEFWEB_APPNAME` | ReliefWeb (UN / NGOs) | https://apidoc.reliefweb.int/ | Free registered appname |

**No-key API/RSS sites** (work out of the box): Remote OK, We Work Remotely RSS, Remotive, Working Nomads, Himalayas, Arbeitsagentur (DE), JobTech Arbetsförmedlingen (SE), NAV Norway.

---

## Usage (UI & CLI)

### Web UI
- **Jobs**: Pick where to search, add company careers pages, set roles and filters, and watch progress. Each result says why you do or don't qualify. Save, mark as applied, hide or export jobs. Jobs the AI could not read are listed as "Not analysed" with the reason and a **Try again** button.
- **Check a job**: Paste any job description text or single job URL for instant extraction + eligibility check.
- **Sites**: Filter all 210 sites, see how each last search went, and save `access`/`notes` overrides to `config/sites.overrides.yaml`.
- **History** and **Profile**: Repeat past searches, and edit `profile.yaml`.

### CLI
```powershell
python -m jobscope serve
python -m jobscope sites --region India --access api,rss,auto
python -m jobscope search --preset india --roles "AI Engineer,ML Engineer" --exp fresher --job-type full-time,internship --max-jobs 40 --out results
python -m jobscope search --sites 8,15,16,167,169,177 --roles "AI Engineer" --remote --visa
python -m jobscope search --url "https://boards.greenhouse.io/<company>" --roles "AI Engineer"
python -m jobscope extract --url "<job URL>"
python -m jobscope extract --file jd.txt
```

---

## Presets

- **India** (`india`): Region `India` + global aggregators supporting India.
- **Remote worldwide** (`remote_worldwide`): `remote_startup` boards.
- **Visa sponsorship** (`visa_sponsorship`): `visa_relocation` boards + selected target countries.
- **AI / Robotics boards** (`ai_robotics`): `ai_robotics_engineering` sites.
- **Research & UN** (`research_un`): `research_intl_org` boards.
- **API sites only** (`api_only`): Official `api` and `rss` endpoints only.

---

## How to Add a Site Adapter

1. Add a subclass of `BaseSource` in `app/sources/<site_name>.py` implementing `_search(...)`.
2. Register an instance in `SOURCE_REGISTRY` inside `app/sources/__init__.py` mapped to the site's numeric `id` from `config/sites.yaml`.
3. Add a fixture in `tests/fixtures/` and an offline parser test in `tests/test_sources.py`.

---

## Site Access Policy & Limitations

- **Respects `robots.txt` and Terms of Service**: Sites marked `manual` in `config/sites.yaml` (e.g., LinkedIn, Indeed, Glassdoor, Naukri, Instahyre, Foundit) are **never** fetched automatically — JobScope generates pre-filled search links (`Open search on <site>`) and pairs them with **Paste JD**.
- **No Anti-Bot Evasion**: JobScope uses an honest User-Agent (`JobScope/1.0`), enforces per-domain delays (`2s`), and immediately stops and falls back to manual on HTTP `401`/`403`/`429`, login walls, or CAPTCHAs.
- **Search limits**: API sites are searched for your first 5 roles and 3 cities. Sites that have to be opened in a browser are searched for your first 2 roles.
- **AI limits**: When a provider is rate limited, JobScope waits and tries the other one. A provider with a retired model, a rejected key or a used-up daily limit is skipped for 10 minutes.
- **Limitations**: Unauthenticated public APIs (e.g., Remotive, Remote OK) have rate limits and are cached for 6 hours in SQLite. Eligibility accuracy depends on fields explicitly present in the posting and your `profile.yaml`.

---

## Push to GitHub

```powershell
git init
git add .
git commit -m "JobScope v2: worldwide job finder and eligibility extractor"
git branch -M main
git remote add origin https://github.com/nithyaganesh77/jobscope.git
git push -u origin main
```
