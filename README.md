# Remote Job Application Bot — version 2

Private, self-hosted personal job monitor for fully remote opportunities in Canada and the USA. Python 3.12+. The scheduled job finder uses only the standard library; the optional local application assistant uses Playwright. Finds and ranks listings, sends Telegram notifications, generates an application review dashboard, prepares short review drafts and tracks submitted or skipped jobs. The optional local browser assistant can fill supported forms, upload your resume, assist account registration and submit applications **after you review and authorize each action**. It is not an unattended mass-application service. It is not an exhaustive search of every employer or job board.

## Quick start (local)

1. Extract this ZIP into a new folder.
2. Install Python 3.12 or newer.
3. Edit `config.json` with your preferred roles and skills. The sample targets Java/backend roles. No personal resume or authorization answers are embedded. Keep your applicant details in the ignored local profile.
4. Open a terminal in the extracted folder and run:

```
python -m unittest -v
python monitor.py scan --dry-run
```

The dry run performs public GET requests but does not send Telegram messages or persist state. A report is generated with that run's matches. Open `output/jobs.html` directly in your browser; `open-report` would regenerate it from persisted state. Run `python monitor.py scan` without `--dry-run` to preserve the application queue before using `open-report`. A job's score is a keyword-based ranking, **not an ATS match probability**. Unknown location/remote status is excluded rather than guessed. Salary is displayed only when supplied; there is no salary cutoff yet. Some valid jobs may be missed by strict filters.

## GitHub automation (separate private repo)

1. Create a new **private** GitHub repository named `remote-job-application-bot`. Do not use the existing gold monitor repository. Upload all files including `.github/workflows/` (Git CLI recommended). Do not upload account passwords, real tokens or resumes.
2. Actions secrets: add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Obtain a new bot token securely if appropriate, and never share it in chat or code. Existing bot can be configured too.
3. Allow the production workflow to commit `state.json`. A serialized concurrency group prevents overlapping runs. Unit Tests runs only offline tests and uses read-only access.
4. Run the **Unit Tests** workflow, then **Remote Job Monitor** manually. Its schedule is every 30 minutes at :17/:47 UTC (GitHub may delay scheduled runs). The Jobicy source starts a new pass at least 65 minutes after the previous pass was attempted; an effective 60–90+ minute cadence depending on executions. The other employer boards are checked each run. Be considerate of source limits and disable boards that deny access.
5. Open the generated report artifact on your computer after download/extraction. Telegram alerts link to employer forms or the original Jobicy listing. The workflow logs and status show failed providers separately; a failed Telegram delivery stays eligible for retry. Alerts are spaced two seconds apart. HTTP 429 is retried up to twice using the server-requested cooldown (long cooldowns defer to the next run); other errors are logged with safe status codes, without tokens or response bodies. The job dashboard is generated even if a notification fails. For local operation use `python monitor.py scan --notify` with the two secrets in local environment variables.

## Resume-based matching and fresh runs

The default search uses the sample skills and roles in `config.json`. To use your own resume, keep the raw document **on your computer**, not in the repository. A local extractor recognizes skill keywords in the document and retains configurable desired job titles. It is a keyword-based starting point, not a complete assessment of experience or an ATS probability.

On Windows:

```powershell
python -m pip install -r requirements-resume.txt
python resume_profile.py "C:/Users/YourName/Documents/Resume.pdf"
```

For DOCX and UTF-8 TXT files, the extractor uses the Python standard library. PDF extraction requires a readable, text-based, unencrypted PDF and the optional pypdf package. For a scanned resume, use a text-based document. You can specify desired roles with repeated `--role` arguments and accurate unrecognized skills with repeated `--skill` arguments. If the output already exists, retain a backup or rename it before generating a new one.

The extractor writes `profile.match.private.json`, which is ignored by Git. Open the file locally and review the roles, extracted skills, minimum skill count, and selected countries. It contains only matching preferences; the original resume, email, name, address, and phone are not uploaded.

You can also copy `profile.match.example.json` to `profile.match.private.json` and edit the sample roles and skills to reflect your actual preferences; the sample contains no personal information. For manual local scans, the ignored file is read automatically. For GitHub Actions, create a repository secret named **JOB_PROFILE_JSON** and paste the reviewed JSON content into the secret. The secret takes precedence over the local profile, and the default config is used if neither exists. Do not paste passwords, identity information, or raw resume text into the secret. Invalid profile JSON stops the run rather than reverting silently to a different search.

**Normal vs fresh runs**

- Scheduled runs and manual runs with `fresh_run` unchecked only notify previously unsent matches.
- To receive matching jobs again, go to **Actions → Remote Job Monitor → Run workflow**, check **fresh_run**, and run it. This resets the notification flags for pending jobs only; it never clears the tracker or resets applied/skipped/review status. A retry of the same GitHub run ID does not reset them again.
- After updating your resume profile, select `fresh_run` if you want prior matching jobs sent again. Jobs from an earlier profile must match the current profile before receiving alerts. Historical jobs remain in the tracker; the Pending dashboard and application assistant filter by the current profile.
- The 12-notification limit per execution, Telegram rate-limit handling, and source polling intervals still apply. Remaining valid pending matches continue over subsequent normal scheduled runs. A source that cannot be checked or is not due may supply its matches on a later scan; closed jobs and nonmatches are not guaranteed to be resent.
- For a fresh local run (using Telegram environment variables), run `python monitor.py scan --notify --fresh-run`. Each new local invocation of this flag starts a new round. Use `python monitor.py scan --notify` for the remaining notifications; do not repeatedly use the fresh flag.

The matching secret itself is not logged or committed, but job-match skill keywords and tracked listings are persisted and included in the dashboard. Anyone may read those records if the repository is public. A private repository is recommended; never upload the raw resume or personal credentials.

## Apply and track

### Local signup and application assistant (Windows)

In your project folder, open PowerShell and run:

```powershell
python -m pip install -r requirements-apply.txt
python -m playwright install chromium
Copy-Item profile.example.json profile.private.json
```

Edit `profile.private.json` with your real first and last name, email, optional contact details, and actual resume file path. For Windows JSON paths use forward slashes (e.g. `C:/Users/YourName/Documents/Resume.pdf`) or double backslashes. Empty optional fields are skipped. Keep your resume outside the repository. Never add a password, OTP, token or other credential to this file. The three authorization fields in `profile.private.json` are initially null. Enter true or false only for answers you have verified for the intended job; null leaves the question for your manual review. Do not commit these answers to GitHub. Combined current/future sponsorship questions and special immigration categories require manual review.

Populate the queue locally, or pull the latest tracker state from your private repository, then start the assistant:

```powershell
python monitor.py scan
python apply_assistant.py --batch 10
```

For one specific job, use `python apply_assistant.py --job JOB_ID`. A visible Chromium window opens. The assistant takes pending jobs in score order, not jobs marked applied, skipped, or needing confirmation.

- Open the employer's official application form in that window. If you need an account, navigate to its signup form and enter **A** in the terminal. After confirming the actual site, enter the displayed `FILL SIGNUP hostname` command to fill your name and email. Generate and enter a unique password yourself with your password manager. Review account terms and complete required fields, then enter the displayed `CREATE ACCOUNT hostname` command to click the recognized registration button. Complete email verification, OTP, CAPTCHA and login yourself. The assistant cannot guarantee that account creation succeeded.
- When the application form is ready, press Enter. Verify the employer and destination, then type the displayed `FILL hostname` command. The assistant fills recognized empty contact fields and straightforward country-specific authorization fields, and attaches your resume when a recognized file input is available. Review all answers, ambiguous questions, any consents, and the attached resume yourself; it does not invent experience or fill legal attestations.
- To submit, type the displayed `SUBMIT JOB_ID` command only after reviewing. It clicks a unique, explicitly labeled submission button when available. Otherwise submit in the visible browser yourself. It records an application as applied when it detects a new confirmation, or when you personally confirm the receipt. Attempted but unconfirmed submissions remain in **review** status and are excluded from further batches. Resolve the status manually using `monitor.py mark JOB_ID applied` or, only if no submission occurred, `monitor.py mark JOB_ID pending`.
- Different employer websites use different forms, multi-step pages and controls. Unrecognized fields/buttons, embedded forms, signups and verification require manual steps. No automatic workaround for access restrictions.

The private local `.browser-profile/` directory may retain session cookies. Never share it or commit it, your private profile, or your resume to GitHub. Keep the application assistant local; GitHub workflows only search and alert. For safe testing, `python -m unittest -v` runs offline unit tests. To try the optional synthetic browser integration test after installing Chromium, use PowerShell: `$env:RUN_BROWSER_FIXTURE="1"; python -m unittest -v test_browser_fixture`. This uses a mock form, not a real employer.

### Manual tracking

Review the official application page and its eligibility, terms, required questions and genuine salary before applying. Some listings close or change between scans. Company ATS API endpoints do not imply permission to submit applications. For Greenhouse and other ATS systems, employer-issued integration credentials may be required for API submissions. Use the local browser assistant only on employers’ sites that permit such assistance. It does not bypass account security, sign in by storing your password, solve CAPTCHA, or automatically agree to terms.

To open a job from a local persisted queue:

```
python monitor.py open JOB_ID
python monitor.py prepare JOB_ID
python monitor.py mark JOB_ID applied
python monitor.py mark JOB_ID skipped
python monitor.py report
```

For application statuses, retain a private local tracker or use a private repository. In a public repository the scheduled workflow commits discovered jobs, and any applicant statuses you push would also be public; do not push personal application status or identifying information. To keep a separate private local queue, clone once for scanning and maintain your own local copy of state.json; avoid overwriting that copy when syncing. The status is user-confirmed, not a claim of application success. Do not mark `applied` until the employer form confirms submission. Never expose your resume, password, or personal documents publicly. The `prepare` command is a generic text draft derived from profile keywords, and requires your review; it does not use a language model or invent credentials. No new external account or API wallet is necessary for searching.

## Data sources

- Greenhouse Job Board API: https://docs.greenhouse.io/job-board.html
- Lever Postings API: https://github.com/lever/postings-api
- Ashby Public Job Posting API: https://developers.ashbyhq.com/docs/public-job-posting-api
- Jobicy public jobs API: https://jobicy.com/jobs-rss-feed (source credited; public listing links only, approximately three-hour feed delay and seven-day listing window; no paid API key). The implementation checks Canada/USA and broader worldwide listings with engineering keywords. Cursor page cap of 10 per query; more may exist. Jobicy runs at most once per hour as required. A listing leaving the feed does not establish closure.

The initial seven employers have publicly indexed ATS job pages; board identities are configured in `config.json`. Add more employer board slugs after verifying the official careers page and permitted polling. A provider may change its response, jobs, URL or access policies. Live APIs need to be verified from your network; a failed source does not erase prior tracked jobs. The app is intentionally not connected to LinkedIn/Indeed private accounts.

## Reliability limitations

A fingerprint groups exact normalized employer, job title and country group; separate requisitions with identical titles/regions may be grouped, and differing job titles may appear separately. Review matching results before applying. The queue is historical; `last_seen` is shown, not a claim a vacancy is still open. Closed vacancies are not automatically removed. A failure after Telegram succeeds but before a Git commit can create a duplicate alert; delivery is at-least-once, not exactly-once. No actual Telegram messages, employer applications or account registrations were submitted during development. The offline unit tests passed; the optional browser integration test has not been verified because the development environment lacks a working Chromium binary. Real employer forms and live APIs still need verification. Scheduled Actions can be delayed and private repository usage/billing limits depend on your GitHub plan. No account was created. Passwords and real secrets are absent from this project.
