# Jobs Listings + Skill Recommend API

Give this document to the frontend or backend developer who will call the API.

**Production base URL:** `http://74.208.184.175:517`

Local example: `http://127.0.0.1:9001`

Interactive try-out: [http://74.208.184.175:517/docs](http://74.208.184.175:517/docs)

Related APIs: `RESUME_API.md`, `ATS_API.md`, `CV_API.md`, `CONVERT_API.md`, `EVERIFY_API.md`

## What it does

1. **Listings** — return US job listings (title, company, skills, description, job_type, location, board, apply URL)
2. **Search** — find those listings by words in the job title and the job description
3. **Scrape** — refresh from public job boards and **upsert into MySQL** (JSON file is a backup)
4. **Recommend** — rank those listings against a job title and description, or against candidate skills (or a resume)
5. **Schedule** — scrape runs **twice a day** (default 08:00 and 20:00 IST) so the database stays fresh

Listings come from MySQL when `.env` has `MYSQL_*` set, otherwise from the last `data/jobs.json` scrape. If `count` is `0`, scrape first (or call recommend with `refresh= true`).

US jobs only. Remote + named US states. Foreign listings are dropped.

## Endpoints

| Method | Path | Use |
| --- | --- | --- |
| GET | `/api/health` | Liveness (`jobs_list` and `jobs_recommend`) |
| GET | `/api/filters` | States, boards, and day options for dropdowns |
| GET | `/api/filters/job-boards` | Every source for the Job boards dropdown |
| GET | `/api/jobs` | Cached listings, filterable |
| GET | `/api/jobs/search` | Search listings by title and description |
| POST | `/api/jobs/search` | Same search, for a long description |
| POST | `/api/scrape` | Scrape boards, save to MySQL, return this run |
| GET | `/api/scrape/status` | MySQL + last scrape + next schedule |
| GET | `/api/recommend` | Contract |
| GET | `/api/recommend/{candidate_id}` | Rank listings for a job title and description, or for the saved profile |
| PUT | `/api/candidates/{candidate_id}` | Save the registration profile under that API id |
| POST | `/api/candidates/{candidate_id}/resume` | Attach the master resume and extract skills |
| POST | `/api/recommend` | Rank listings from a candidate id, skill list, or resume |
| POST | `/api/recommend/file` | Upload a resume file, then rank listings |

Scrape can take **several minutes** on a full run. Recommend without `refresh` is fast (cache only).

## Dashboard filters

The Explore Jobs bar reads this once. `filters` is in menu order. Each menu's `options` are the distinct values stored on saved jobs. A state, board, or choice with no listing is absent. Render `label` and send `value` on the query named by that menu. Multi-select menus are comma-separated. A radio sends one value. Leave a menu off the query when nothing is selected. `years.max` is the highest `years_experience` on a saved job (`0` when none are stored). "Open to all" omits `years`.

```bash
curl "{BASE_URL}/api/filters"
```

```js
const res = await fetch(`${BASE_URL}/api/filters`);
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Filters failed");
// data.filters is Location, Job boards, Work model, Job type,
// Experience level, H-1B sponsorship, E-Verified, Clearance required, Years of experience
const work = data.filters.find((menu) => menu.id === "work_model");
// work.options[0] is { value: "onsite", label: "Onsite" }
// checked boxes: work_model=onsite,remote
```

| Menu | `id` | Control | Jobs query | Selected value |
| --- | --- | --- | --- | --- |
| Location | `location` | location | `state`, `city` | State name, `Remote`, or `All` for "All locations within the US". City text goes in `city` |
| Job boards | `job_boards` | multi | `platform` | `value` (id) or `platform`. `All` is "All job boards" |
| Work model | `work_model` | multi | `work_model` | `onsite`, `hybrid`, `remote` |
| Job type | `job_type` | multi | `job_type` | `fulltime`, `contract`, `parttime`, `internship` |
| Experience level | `experience_level` | multi | `experience_level` | The label, for example `Senior Level` |
| H-1B sponsorship | `h1b_sponsorship` | single | `h1b_sponsorship` | `yes` or `no` |
| E-Verified | `e_verified` | single | `e_verified` | `true` or `false` |
| Clearance required | `clearance_required` | single | `clearance_required` | `yes` or `no` |
| Years of experience | `years` | range | `years` | Slider number from `0` through `years.max`. "Open to all" omits `years` |

`GET /api/filters/job-boards?q=` is the search box inside Job boards. The same boards are `filters` → `job_boards.options`.

## Job boards filter

The Job boards dropdown calls this. The list is every platform stored on a saved job. Known platforms keep their id and display name. `q` searches that saved list. An empty `q` returns every board that has a job.

```bash
curl "{BASE_URL}/api/filters/job-boards"
curl "{BASE_URL}/api/filters/job-boards?q=green"
```

```js
const res = await fetch(`${BASE_URL}/api/filters/job-boards`);
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Job boards failed");
// data.job_boards[0] is { id: "ezyjobs", name: "ezyjobs Platform", platform: "ezyjobs Platform" }
// data.count is the number of sources
// Pass data.job_boards[i].platform (or .id) as the jobs `platform` query
```

`GET /api/filters` also includes `job_boards` (platforms that have a saved job) and `platforms` (`All` plus those board names).

A checked board is sent on the jobs call. Several checks are comma-separated. `All` (or omitting `platform`) is "All job boards".

```bash
curl "{BASE_URL}/api/jobs?platform=Greenhouse&state=All&days=30&limit=20&page=1"
curl "{BASE_URL}/api/jobs?platform=greenhouse,linkedin&state=All&days=30&limit=20&page=1"
```

## List cached jobs

```bash
curl "{BASE_URL}/api/jobs?keywords=python,fastapi&state=All&platform=All&days=7&limit=20&page=1"
```

JavaScript:

```js
const params = new URLSearchParams({
  keywords: "python,fastapi",
  state: "All",          // All | Remote | California | ...
  platform: "All",       // All | Greenhouse | greenhouse,linkedin | ...
  days: "30",
  city: "",
  limit: "20",
  page: "1",
});
const res = await fetch(`${BASE_URL}/api/jobs?${params}`);
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Jobs list failed");
// data.jobs, data.pagination.page, data.pagination.total_pages, data.pagination.has_next
```

Query flags:

| Query | Default | Notes |
| --- | --- | --- |
| `keywords` | `""` | Comma-separated. **All** tokens must appear in title, company, location, or skills |
| `state` | `All` | `All`, `Remote`, or a US state name |
| `platform` | `All` | `All`, one board, or a comma-separated list. Use `id` or `platform` from `/api/filters/job-boards` (`greenhouse` and `Greenhouse` are the same) |
| `days` | `30` | `1`, `3`, `7`, or `30` |
| `city` | `""` | Optional city substring |
| `work_model` | `""` | Comma-separated: `remote`, `hybrid`, `onsite` |
| `job_type` | `""` | Comma-separated: `fulltime`, `contract`, `parttime`, `internship` |
| `experience_level` | `""` | Comma-separated: `Intern/New Grad`, `Entry Level`, `Mid Level`, `Senior Level`, `Lead/Staff`, `Director/Executive` |
| `h1b_sponsorship` | `""` | `yes` or `no`. `yes` means the posting offers sponsorship, or the company has a USCIS H-1B approval (FY2009–FY2023). `no` means the posting says it will not sponsor. `unknown` means neither source says |
| `clearance_required` | `""` | `yes` or `no` |
| `us_citizen_required` | `""` | `yes` or `no`. `yes` = posting demands US citizenship |
| `years` | omit | Candidate years. Drops jobs that require more. Jobs with no stated years stay |
| `e_verified` | `""` | `true`, `false`, or `unknown` |
| `limit` | omit | Page size, max **200**. Omit to return every match, unless `page` is set |
| `page` | omit | 1-based page. Overrides `offset`. With no `limit`, page size is **20** |
| `offset` | `0` | Skip this many matches. Ignored when `page` is set |

Next page: raise `page` by 1, or add `limit` to `offset`. `pagination.has_next` is false on the last page.

## Search by title and description

The dashboard search box calls this. `/api/jobs?keywords=` still searches title, company, location, and skills. This endpoint searches the job title and the job description.

```bash
curl "{BASE_URL}/api/jobs/search?q=Graphic%20Designer&state=All&platform=All&days=30&limit=20&page=1"
```

```js
const params = new URLSearchParams({
  q: "Graphic Designer",
  state: "All",
  platform: "All",
  days: "30",
  limit: "20",
  page: "1",
});
const res = await fetch(`${BASE_URL}/api/jobs/search?${params}`);
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Job search failed");
// data.matched_on is "title_and_description"
// data.jobs[0].match.in_title is true when a search word is in the title
// data.jobs[0].match.in_description is true when a search word is in the description
// Title hits are listed first
```

Send `title` and `description` when the screen has both fields. A job is kept only when every title word is in the job title and every description word is in the job description.

```bash
curl "{BASE_URL}/api/jobs/search?title=Graphic%20Designer&description=Photoshop%20Canva&limit=20&page=1"
```

A long description belongs in the POST body:

```json
{
  "title": "Graphic Designer",
  "description": "Photoshop, Canva, social graphics",
  "state": "All",
  "platform": "All",
  "days": 30,
  "limit": 20,
  "page": 1
}
```

| Query | Default | Notes |
| --- | --- | --- |
| `q` | `""` | Search box. Every word must appear in the title or the description |
| `title` | `""` | Every word must appear in the job title |
| `description` | `""` | Every word must appear in the job description |
| other filters | same as `/api/jobs` | `state`, `platform`, `days`, `city`, `work_model`, `job_type`, `experience_level`, `h1b_sponsorship`, `clearance_required`, `us_citizen_required`, `years`, `e_verified`, `limit`, `page`, `offset` |

At least one of `q`, `title`, or `description` is required. `400` when all three are blank. Words are matched whole, so `Java` does not match `JavaScript`. `Front-End` matches `frontend`. Jobs with the words in the title are returned before jobs that only have them in the description.

## Refresh listings (scrape)

```bash
curl -X POST "{BASE_URL}/api/scrape?keywords=&state=All&platform=All&days=7"
```

The response is immediate (`202`, `"started": true`). The scrape keeps running after that, so the IIS proxy does not return 502 while boards are still loading. Poll until `running` is false:

```bash
curl "{BASE_URL}/api/scrape/status"
```

`last_scrape.db_total` is the number of rows in `ezyjob.jobs`. `409` if another scrape is already running.

This run is upserted into MySQL database `ezyjob`, table `jobs`, when `.env` has `MYSQL_DATABASE=ezyjob`. Duplicate URL/id rows are updated (`last_seen_at`), not inserted twice.

Omit `keywords` (or send empty) to scrape **all fields**. If you pass `python,react`, a job matching **either** token is kept.

A background scheduler also calls the same scrape at **08:00 and 20:00** `Asia/Kolkata` (override with `SCRAPE_HOURS` / `SCRAPE_TZ` in `.env`). Empty `SCRAPE_KEYWORDS` pulls **all job fields** (engineering, marketing, sales, HR, healthcare, finance, …). Comma-separated scrape keywords match **any** token (OR).

Use this when the cache is empty or stale. Then call `/api/jobs` or `/api/recommend`.

## E-Verify flag

Each listing includes `e_verified`: `true`, `false`, or `unknown`. The employer list is saved in MySQL from `data/everify_employers.csv`. A job stays `unknown` until that table has rows. Then the company name is checked against the table: `true` if the name is there, `false` if it is not. Names often differ (legal vs DBA), so `false` is not proof the employer is unenrolled.

Export the employer table from that page (Download → Crosstab/Data), save as `data/everify_employers.csv`, then:

```bash
curl -X POST "{BASE_URL}/api/everify/refresh"
curl "{BASE_URL}/api/jobs?e_verified=true&limit=20"
curl "{BASE_URL}/api/everify/lookup?company=Microsoft"
```

The E-Verify Checker screen (company, state, industry, STEM OPT) is `EVERIFY_API.md`. Give that file to the frontend engineer.

| Method | Path | Use |
| --- | --- | --- |
| GET | `/api/everify/status` | CSV path + loaded employer count |
| GET | `/api/everify/lookup` | Check one company name |
| POST | `/api/everify/refresh` | Reload CSV and rematch all saved jobs |

## Recommend by candidate API id

Registration creates the candidate in ezyjob. Pass that same id here. Do not send the password or EEO answers (gender, race, veteran, disability). Those are ignored and are not used to rank jobs.

Save the profile once, when the user finishes registration:

```bash
curl -X PUT "{BASE_URL}/api/candidates/123" ^
  -H "Content-Type: application/json" ^
  -d "{\"first_name\":\"Zain\",\"last_name\":\"Mohammed\",\"email\":\"name@company.com\",\"phone_code\":\"+1\",\"phone\":\"5552345678\",\"city\":\"San Francisco\",\"state\":\"CA\",\"zip_code\":\"94105\",\"country\":\"United States\",\"linkedin_url\":\"https://linkedin.com/in/username\",\"github_url\":\"https://github.com/username\",\"work_history\":[{\"company\":\"Google\",\"job_title\":\"Software Engineer\",\"start_date\":\"2022-01\",\"end_date\":\"Present\",\"description\":\"Python, FastAPI, AWS\"}],\"education\":[{\"school\":\"Stanford University\",\"degree\":\"B.S.\",\"field_of_study\":\"Computer Science\",\"graduation_year\":\"2021\"}],\"authorized_to_work\":\"yes\",\"need_visa_sponsorship\":\"no\",\"willing_to_relocate\":\"no\",\"open_to_remote\":\"yes\",\"desired_salary\":\"130000\"}"
```

`state` can be `CA` or `California`. Skills are read from `skills`, `resume_text`, work history, and education.

Master resume from step 4:

```bash
curl -X POST "{BASE_URL}/api/candidates/123/resume" -F "file=@C:\path\to\resume.pdf"
```

The same URL, with no `job_title` and no `description`, ranks listings from that user's saved Target job titles and Executive Summary. The frontend does not send those fields. Saved skills are not used. If neither field is saved, the response is every listing for `state`, `platform`, and `days`.

```bash
curl "{BASE_URL}/api/recommend/117?state=All&platform=All&days=30&limit=10&page=1"
```

```js
const params = new URLSearchParams({
  state: "All",
  platform: "All",
  days: "30",
  limit: "10",
  page: "1",
});
const res = await fetch(`${BASE_URL}/api/recommend/${candidateId}?${params}`);
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Recommend failed");
// data.skills is []
// data.jobs is every listing for those filters, this page only
// data.total is the full match count
// data.jobs[0].job_id is ezyjob.jobs.id — use this in the app
```

`POST /api/recommend` with only `{ "candidate_id": "117" }` does the same thing. Skills on that body are ignored unless you also send `job_title` or `description`.

## Recommend by job title and description

Add `job_title` and `description` to the same URL when the frontend has them. Listings are then ranked against that text. Saved profile skills are not used. Location, remote, visa, and years filters from the saved user still apply.

`job_title` and `description` are both optional, but at least one is required for this mode. A long description belongs in the POST body. The GET query is the same call the dashboard already makes, with the two fields added.

```bash
curl "{BASE_URL}/api/recommend/117?job_title=Frontend%20Developer&description=React%2C%20TypeScript%2C%20CSS&state=All&platform=All&days=30&limit=10&page=1"
```

```js
const params = new URLSearchParams({
  job_title: "Frontend Developer",
  description: "React, TypeScript, CSS, responsive UI",
  state: "All",
  platform: "All",
  days: "30",
  limit: "10",
  page: "1",
});
const res = await fetch(`${BASE_URL}/api/recommend/${candidateId}?${params}`);
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Recommend failed");
// data.matched_on is "job_title_and_description", "job_title", or "description"
// data.job_title echoes the title that was sent
// data.jobs[0].match.score is 0-100
// data.jobs[0].match.title_match is true when the listing title fits the role
// data.jobs[0].match.matched_skills are skills from the description that the listing has
```

The same fields work on `POST /api/recommend` when the description is long:

```json
{
  "candidate_id": "117",
  "job_title": "Frontend Developer",
  "description": "Build responsive interfaces with React, TypeScript, and CSS.",
  "state": "All",
  "platform": "All",
  "days": 30,
  "limit": 10
}
```

Omit `candidate_id` to rank the cached listings with no profile filters. When `job_title` or `description` is present, `skills` on that body are ignored.

Preferences from registration:

| Field | Effect |
| --- | --- |
| `willing_to_relocate` `no` | Keep the candidate's state, plus remote jobs when `open_to_remote` is not `no` |
| `willing_to_relocate` `yes` | Any US state |
| `open_to_remote` `no` | Drop remote listings |
| `need_visa_sponsorship` `yes`, or `authorized_to_work` `no` | Drop listings that say no sponsorship or require US citizenship |
| Work history dates | Drop listings that ask for more years than the candidate has |

`404` if that id was never saved. `GET /api/recommend/{candidate_id}` without `job_title` and `description` returns the filtered listings and does not return `400` for a missing skill list.

## Recommend from skills

```bash
curl -X POST "{BASE_URL}/api/recommend" ^
  -H "Content-Type: application/json" ^
  -d "{\"skills\": [\"Python\", \"FastAPI\", \"AWS\", \"Docker\"], \"limit\": 20}"
```

JavaScript:

```js
const res = await fetch(`${BASE_URL}/api/recommend`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    skills: ["Python", "FastAPI", "PostgreSQL", "AWS", "Docker"],
    state: "All",
    platform: "All",
    days: 30,
    limit: 20,
    refresh: false, // true = scrape boards with these skills first (slow)
  }),
});
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Recommend failed");
// data.jobs[0].match.score is 0-100
```

If the resume was already parsed with `/api/resume/parse`, send that JSON instead of a skill list:

```js
body: JSON.stringify({
  resume: {
    skills: parsed.skills,
  },
  limit: 20,
})
```

Or send raw resume text; skills are extracted the same way as `/api/resume/parse-text`:

```json
{ "resume_text": "Jane Doe\nSkills: Python, FastAPI, AWS, Docker\n..." }
```

`skills` wins if it is non-empty. Otherwise `resume.skills`, then `resume_text`.

## Recommend from a resume file

```bash
curl -X POST "{BASE_URL}/api/recommend/file" ^
  -F "file=@C:\path\to\resume.pdf" ^
  -F "limit=20"
```

JavaScript:

```js
const form = new FormData();
form.append("file", fileInput.files[0]);
form.append("limit", "20");
form.append("refresh", "false");

const res = await fetch(`${BASE_URL}/api/recommend/file`, {
  method: "POST",
  body: form,
});
const data = await res.json();
if (!res.ok) throw new Error(data.detail || "Recommend failed");
```

You can also send `skills` as form text (`Python, FastAPI, AWS`) without a file.

## Success response (listings)

HTTP `200`:

```json
{
  "jobs": [
    {
      "id": "remotive-1680495",
      "job_id": 1842,
      "title": "Senior Backend Engineer",
      "company": "Northwind Labs",
      "skills": ["Python", "FastAPI", "AWS"],
      "state": "Remote",
      "location": "United States",
      "platform": "Remotive",
      "daysAgo": "2 days ago",
      "url": "https://...",
      "description": "Senior backend role. 5+ years of experience. Visa sponsorship available.",
      "job_type": "fulltime",
      "work_model": "remote",
      "experience_level": "Senior Level",
      "years_experience": 5,
      "h1b_sponsorship": "yes",
      "clearance_required": "unknown",
      "us_citizen_required": "no",
      "posted_at": "2026-09-15",
      "e_verified": "unknown",
      "e_verify_name": null,
      "raw_description": {
        "salary": "$140,000 - $180,000",
        "categories": ["Engineering"],
        "applicationLink": "https://boards.example/apply/1680495"
      }
    }
  ],
  "count": 1,
  "total": 1,
  "limit": 20,
  "offset": 0,
  "pagination": {
    "page": 1,
    "page_size": 20,
    "total": 1,
    "total_pages": 1,
    "has_next": false,
    "has_previous": false
  },
  "scraped_at": "2026-09-17T05:00:00+00:00",
  "age_seconds": 120
}
```

`count` is the jobs in this page. `total` is every match for the filters. `pagination.page` starts at 1. Request `page=2` (or `offset=20` with the same `limit`) for the next page.

`job_id` is the numeric `jobs.id` primary key. Use that in the app. `id` stays the board source id (`remotive-1680495`). `/api/cv/from-job` accepts that source id or this numeric id.

`raw_description` is always an object. It holds the scraped fields that are not already saved in our columns (`title`, `company`, `description`, `url`, and the other listing fields). Board fields such as `summary`, `companyName`, `salary`, and `categories` stay here. `{}` means the board sent nothing beyond those columns. `/api/jobs` loads it for the current page only, up to 200 jobs.

Missing fields may be `null` or `[]`. `url` is the apply / posting link. `daysAgo` is a label such as `just now`, `2 min ago`, `1 hour ago`, `7 days ago`, or `1 month ago`. Show that string as-is. The `days` query still filters by whole days.

`work_model`, `job_type`, `experience_level`, `years_experience`, `h1b_sponsorship`, `clearance_required`, and `us_citizen_required` are saved on each row. Work model, job type, experience, clearance, and citizenship are read from the posting. `h1b_sponsorship` is `yes` when the posting offers sponsorship, or when USCIS shows that company had at least one H-1B approval in fiscal years 2009–2023. A posting that says it will not sponsor stays `no`. `unknown` means the posting is silent and the company is not in that USCIS file. `years_experience` is `null` when no minimum is stated. Recommended jobs include the same fields.

`us_citizen_required` is always `yes` or `no`, never `unknown`. It is `yes` when the posting says so ("must be a U.S. citizen", "US citizenship required", "U.S. citizens only") or asks for a Secret / Top Secret / TS/SCI clearance, which only citizens can hold. Everything else is `no`: citizen **or** green card / permanent resident, "U.S. person" (ITAR), visa sponsorship offered, H1B/OPT welcome, or no mention of citizenship at all.

## Success response (recommend)

HTTP `200`:

```json
{
  "ok": true,
  "count": 1,
  "skills": ["Python", "FastAPI", "AWS", "Docker"],
  "jobs": [
    {
      "id": "remotive-1680495",
      "job_id": 1842,
      "title": "Senior Backend Engineer",
      "company": "Northwind Labs",
      "skills": ["Python", "FastAPI", "AWS"],
      "state": "Remote",
      "location": "United States",
      "platform": "Remotive",
      "daysAgo": "2 days ago",
      "url": "https://...",
      "match": {
        "score": 75,
        "matched_skills": ["Python", "FastAPI", "AWS"],
        "missing_skills": ["Docker"]
      }
    }
  ],
  "hint": null,
  "scraped_at": "2026-09-17T05:00:00+00:00",
  "age_seconds": 120
}
```

Jobs are sorted by `match.score` (high first), then newest. `limit` is the page size: max **100**, default **25**. A title or description match returns every related listing in `total`; use `page` to read the rest.

`title_match` is present when the call sent `job_title` or `description`. It is `true` when the listing title fits that role (`Front-End Engineer` counts as `Frontend Developer`). Skill-only calls omit it.

`hint` is a string when the cache is empty, nothing overlapped the skills, or nothing matched the job title and description. Otherwise `null`.

Use `job.id` with `POST /api/cv/from-job` as `job_id` to tailor a CV to that listing.

## Error responses

JSON `{ "detail": "..." }`.

| Status | When |
| --- | --- |
| 400 | `POST /api/recommend` had no candidate, no job title, no description, and no skills or resume |
| 404 | `candidate_id` was never saved with PUT `/api/candidates/{candidate_id}` |
| 409 | A scrape is already running (`refresh=true` or `/api/scrape`) |
| 413 | Resume file larger than 8 MB |
| 415 | Unsupported resume file type |
| 422 | Resume file had no extractable text |
| 504 | Scrape timed out |

Example: `{ "detail": "Send at least one skill, or a resume / resume_text that contains a skills section." }`

## CORS

CORS is open (`allow_origins=["*"]`), so a browser app on another origin can call this API directly.
