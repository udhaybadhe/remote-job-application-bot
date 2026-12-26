"""Remote CA/US job finder. Read-only job sources; no automatic submissions."""
import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import uuid
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'config.json'
STATE = ROOT / 'state.json'
REPORT = ROOT / 'output' / 'jobs.html'
MATCH_PROFILE = ROOT / 'profile.match.private.json'

class TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0
    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1
    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)
    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)

def plain(value):
    parser = TextParser()
    parser.feed(html.unescape(str(value or '')))
    return ' '.join(' '.join(parser.parts).split())

def utc_now():
    return datetime.now(timezone.utc)

def read_json(path):
    with path.open(encoding='utf-8') as f:
        return json.load(f)

class MatchingProfileError(ValueError):
    """A safe profile-validation error, without private input values."""


def validate_matching_profile(profile):
    if not isinstance(profile, dict) or set(profile) != {'roles','skills','minimum_skill_matches','countries'}:
        raise MatchingProfileError('Matching profile must contain only roles, skills, minimum_skill_matches and countries')
    clean = {}
    for key in ('roles','skills','countries'):
        values = profile[key]
        if not isinstance(values,list) or not 1 <= len(values) <= 100:
            raise MatchingProfileError(f'Matching profile {key} must be a nonempty list')
        if any(not isinstance(v,str) or not v.strip() or len(v) > 100 or any(ord(c) < 32 for c in v) for v in values):
            raise MatchingProfileError(f'Matching profile {key} must contain short, nonempty strings')
        # Ignore duplicate keywords without inflating match scores.
        seen = set()
        clean[key] = [v.strip() for v in values if not (v.strip().casefold() in seen or seen.add(v.strip().casefold()))]
    if any(v not in ('Canada','USA') for v in clean['countries']):
        raise MatchingProfileError('Matching profile countries must be Canada and/or USA')
    minimum = profile['minimum_skill_matches']
    if type(minimum) is not int or not 1 <= minimum <= len(clean['skills']):
        raise MatchingProfileError('minimum_skill_matches must be between 1 and the number of distinct skills')
    clean['minimum_skill_matches'] = minimum
    return clean


def load_matching_profile(default, private_path=MATCH_PROFILE):
    # A GitHub repository secret wins; local private profile is next.
    # Never print private JSON or raw resume content. Invalid overrides fail
    # closed instead of silently running the wrong search.
    raw = os.getenv('JOB_PROFILE_JSON','').strip()
    if raw:
        try: profile=json.loads(raw)
        except ValueError: raise MatchingProfileError('JOB_PROFILE_JSON is not valid JSON') from None
        source='configured private matching profile'
    elif private_path.is_file():
        try: profile=read_json(private_path)
        except (ValueError,OSError): raise MatchingProfileError('Local matching profile could not be read') from None
        source='configured local matching profile'
    else:
        profile=default
        source='default matching profile'
    validated=validate_matching_profile(profile)
    print(f'Using {source} ({len(validated["roles"])} roles, {len(validated["skills"])} skills).')
    return validated


def matching_profile_id(profile):
    # Detect profile edits without persisting the private profile itself.
    return hashlib.sha256(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def begin_fresh_run(state, request_id):
    if not request_id:
        return False
    ids = state.setdefault('fresh_run_ids',[])
    if request_id in ids:
        print('Fresh run already initialized; continuing pending notifications.')
        return False
    # Resend pending jobs only; never reset applied/skipped/review status.
    for job in state['jobs'].values():
        if job.get('status') == 'pending':
            job['alerted'] = False
    ids.append(request_id)
    state['fresh_run_ids'] = ids[-100:]
    print('Fresh run initialized: pending notification flags reset; application history preserved.')
    return True


def load_state(path=STATE):
    # Fail closed rather than losing deduplication history.
    state = read_json(path)
    if not isinstance(state, dict) or state.get('version') != 1 or not isinstance(state.get('jobs'), dict):
        raise ValueError('Invalid state file; restore a valid state.json from history')
    for job in state['jobs'].values():
        if not isinstance(job, dict) or job.get('status') not in ('pending', 'applied', 'skipped', 'review'):
            raise ValueError('Invalid job state; restore a valid state.json')
    if 'fresh_run_ids' in state and (not isinstance(state['fresh_run_ids'],list) or any(not isinstance(v,str) for v in state['fresh_run_ids'])):
        raise ValueError('Invalid fresh run history; restore a valid state.json')
    if state.get('last_jobicy_attempt'):
        datetime.fromisoformat(state['last_jobicy_attempt'])
    return state

def save_state(state, path=STATE):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)

def get_json(url):
    request = urllib.request.Request(url, headers={'Accept':'application/json', 'User-Agent':'PersonalRemoteJobMonitor/1.0'})
    with urllib.request.urlopen(request, timeout=25) as response:
        return json.load(response)

def checked_url(value, provider):
    allowed = {'greenhouse':('greenhouse.io',), 'lever':('lever.co',), 'ashby':('ashbyhq.com',), 'jobicy':('jobicy.com',)}[provider]
    parsed = urllib.parse.urlparse(str(value or ''))
    hostname = parsed.hostname or ''
    if parsed.scheme != 'https' or parsed.username or parsed.password or not any(hostname == suffix or hostname.endswith('.'+suffix) for suffix in allowed):
        raise ValueError('Unrecognized posting URL host')
    return urllib.parse.urlunparse(parsed._replace(fragment='', query=''))

def keywords(value, phrase):
    return bool(re.search(r'(?<!\w)' + re.escape(phrase).replace(r'\ ', r'\s+') + r'(?!\w)', value, re.I))

def location_regions(location):
    # Infer only from explicit location metadata, never from company HQ or description.
    ca = r'\b(?:canada|canadian|ontario|toronto|vancouver|montreal|montréal|ottawa|quebec|québec|calgary|alberta|british columbia|manitoba|saskatchewan|nova scotia|new brunswick|newfoundland|prince edward island|can)\b'
    us = r'\b(?:united states(?: of america)?|u\.?s\.?a?\.?|new york|california|texas|seattle|san francisco|boston|chicago|washington|florida|colorado|virginia|austin|los angeles|massachusetts)\b'
    if re.search(r'\b(?:anywhere|worldwide|global|north america|us and canada|u\.s\. and canada)\b', location, re.I):
        return ['Canada', 'USA']
    result = []
    if re.search(ca, location, re.I): result.append('Canada')
    if re.search(us, location, re.I): result.append('USA')
    return result

def make_job(provider, board, raw):
    if provider == 'greenhouse':
        job_id, title, url = raw.get('id'), raw.get('title'), raw.get('absolute_url')
        location = (raw.get('location') or {}).get('name', '')
        desc = plain(raw.get('content'))
        work = 'remote' if re.search(r'\bremote\b', location, re.I) else ''
        kind = ''
        posted = raw.get('updated_at', '')
        salary = ''
        company = board['company']
    elif provider == 'lever':
        job_id, title, url = raw.get('id'), raw.get('text'), raw.get('applyUrl') or raw.get('hostedUrl')
        cats = raw.get('categories') or {}
        locations = cats.get('allLocations') or [cats.get('location','')]
        location = '; '.join(str(x) for x in locations)
        desc = plain(raw.get('descriptionPlain') or raw.get('description')) + ' ' + ' '.join(plain(x.get('content')) for x in raw.get('lists', []))
        work = raw.get('workplaceType') or ('remote' if re.search(r'\bremote\b', location, re.I) else '')
        kind = cats.get('commitment', '')
        posted = ''
        salary = ''
        company = board['company']
    elif provider == 'ashby':
        if raw.get('isListed') is False: return None
        job_id, title, url = raw.get('jobUrl'), raw.get('title'), raw.get('applyUrl') or raw.get('jobUrl')
        location = str(raw.get('location') or '')
        location += '; ' + '; '.join(str(x.get('location') or '') for x in raw.get('secondaryLocations', []) if isinstance(x, dict))
        addr = (raw.get('address') or {}).get('postalAddress') or {}
        location += '; ' + str(addr.get('addressCountry') or '')
        desc = plain(raw.get('descriptionPlain') or raw.get('descriptionHtml'))
        work = raw.get('workplaceType') or ('remote' if raw.get('isRemote') else '')
        kind = raw.get('employmentType', '')
        posted = raw.get('publishedAt', '')
        salary = (raw.get('compensation') or {}).get('compensationTierSummary', '')
        company = board['company']
    else:
        job_id, title, url = raw.get('id'), raw.get('jobTitle'), raw.get('url')
        location = str(raw.get('jobGeo') or '')
        desc = plain(raw.get('jobDescription'))
        work = 'remote'
        kind = ' '.join(raw.get('jobType') or [])
        posted = raw.get('pubDate', '')
        low, high, currency = raw.get('salaryMin'), raw.get('salaryMax'), raw.get('salaryCurrency')
        salary = f'{currency or "Currency unspecified"} {low:,}–{high:,} / {raw.get("salaryPeriod") or "period unspecified"}' if isinstance(low,(int,float)) and isinstance(high,(int,float)) and low > 0 and high >= low else ''
        company = raw.get('companyName') or ''
    if not job_id or not title or not company or not url: return None
    try: url = checked_url(url, provider)
    except ValueError: return None
    return dict(id=f'{provider}:{board["board"]}:{job_id}', company=plain(company), title=plain(title), location=plain(location).strip('; '), work=str(work), type=str(kind), description=desc, source=provider, url=url, posted=str(posted), salary=plain(salary))

def match(job, profile):
    loc, work, title, desc = job['location'], job['work'].lower(), job['title'], job['description']
    if work != 'remote' or re.search(r'\b(?:hybrid|on[- ]?site)\b', loc, re.I): return None
    if re.search(r'\b(?:intern|internship|junior|entry[- ]level|new grad|sales engineer|recruiter)\b', title, re.I): return None
    if not any(keywords(title, role) for role in profile['roles']): return None
    regions = [x for x in location_regions(loc) if x in profile['countries']]
    if not regions: return None
    if re.search(r'\b(?:U\.?S\.? citizenship (?:is )?required|must be (?:a )?U\.?S\.? citizen|US citizens only)\b', desc, re.I): return None
    # A posting with a known on-site requirement in the description is not safe to classify automatically.
    if re.search(r'\b(?:not (?:a )?remote (?:role|position)|required to (?:work|be) on[- ]?site|hybrid (?:role|position) required)\b', desc, re.I): return None
    matches = [skill for skill in profile['skills'] if keywords(title + ' ' + desc, skill)]
    if len(matches) < profile['minimum_skill_matches']: return None
    score = min(100, 40 + min(len(matches),10)*5 + (10 if re.search(r'\b(senior|staff|lead|principal|architect)\b',title,re.I) else 0))
    record = {k:v for k,v in job.items() if k != 'description'}
    record.update(regions=regions, skills=matches, score=score)
    return record

def fingerprint(job):
    norm = lambda v: re.sub(r'[^a-z0-9]+','',v.lower())
    # Conservative cross-source grouping: employer + exact normalized title + region set.
    return hashlib.sha256('|'.join([norm(job['company']),norm(job['title']),','.join(sorted(job['regions']))]).encode()).hexdigest()[:16]

def jobicy_due(state, config, now):
    old = state.get('last_jobicy_attempt')
    return not old or now - datetime.fromisoformat(old) >= timedelta(minutes=max(60,config['jobicy_min_interval_minutes']))

def fetch_board(board):
    provider = board['provider']
    name = urllib.parse.quote(board['board'], safe='')
    if provider == 'greenhouse':
        raw = get_json(f'https://boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true')['jobs']
    elif provider == 'lever':
        raw = get_json(f'https://api.lever.co/v0/postings/{name}?mode=json')
    elif provider == 'ashby':
        raw = get_json(f'https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true')['jobs']
    elif provider == 'jobicy':
        raw, cursor = [], None
        # One Canada/US query and one all-region query for global listings.
        # Source permits sequential cursor pages; cap each query at 10 pages.
        for geo in ('usa,canada', ''):
            cursor = None
            for _ in range(10):
                params = {'count':100,'industry':'engineering','tag':'java,spring boot,kafka,microservices,kubernetes'}
                if geo: params['geo'] = geo
                if cursor: params['cursor'] = cursor
                page = get_json('https://jobicy.com/api/jobs?' + urllib.parse.urlencode(params))
                if page.get('success') is False: raise ValueError('Jobicy returned an error')
                raw.extend(page['jobs'])
                cursor = page.get('nextCursor')
                if not cursor: break
                time.sleep(0.4)
            else: print(f'Jobicy {geo}: reached scan page cap; additional results may exist')
            time.sleep(0.4)
    else: raise ValueError('Unsupported provider')
    if not isinstance(raw, list): raise ValueError('Invalid job list')
    return [job for item in raw if isinstance(item,dict) and (job := make_job(provider,board,item)) is not None]

TELEGRAM_MESSAGE_DELAY = 2
TELEGRAM_MAX_RATE_RETRIES = 2
TELEGRAM_MAX_RETRY_WAIT = 90


class TelegramDeliveryError(RuntimeError):
    """Contains only safe, controlled diagnostics, never request URLs or secrets."""


def telegram_retry_delay(payload, headers=None):
    # Honor Telegram's retry_after and Retry-After when provided. Do not
    # shorten a long server-requested wait; defer to the next monitor run.
    values = []
    if isinstance(payload, dict) and isinstance(payload.get('parameters'), dict):
        values.append(payload['parameters'].get('retry_after'))
    if headers is not None:
        values.append(headers.get('Retry-After'))
    seconds = []
    for value in values:
        if type(value) is int and value >= 0:
            seconds.append(value)
        elif isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 9:
            seconds.append(int(value))
    return max(seconds, default=30) + 1


def telegram_send(message):
    token, chat = os.getenv('TELEGRAM_BOT_TOKEN'), os.getenv('TELEGRAM_CHAT_ID')
    if not token or not chat:
        raise TelegramDeliveryError('Telegram secrets missing: configure TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID')
    request = urllib.request.Request(
        'https://api.telegram.org/bot' + token + '/sendMessage',
        data=json.dumps({'chat_id':chat,'text':message,'disable_web_page_preview':True}).encode(),
        headers={'Content-Type':'application/json'}, method='POST'
    )
    for attempt in range(TELEGRAM_MAX_RATE_RETRIES + 1):
        headers = None
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                payload = json.load(response)
            if not isinstance(payload, dict):
                raise TelegramDeliveryError('Telegram returned an invalid response')
            if payload.get('ok') is True:
                return
            code = payload.get('error_code')
            if type(code) is not int or not 100 <= code <= 599:
                raise TelegramDeliveryError('Telegram API rejected the message')
        except urllib.error.HTTPError as exc:
            code = exc.code
            headers = exc.headers
            try:
                payload = json.loads(exc.read(65536))
            except (ValueError, OSError):
                payload = {}
            finally:
                exc.close()
        except (OSError, ValueError):
            # A connection failure can leave delivery uncertain. Avoid
            # resending immediately; the next scheduled run can retry.
            raise TelegramDeliveryError('Telegram connection or response error; notification remains pending') from None

        if code == 429:
            delay = telegram_retry_delay(payload, headers)
            if attempt >= TELEGRAM_MAX_RATE_RETRIES or delay > TELEGRAM_MAX_RETRY_WAIT:
                raise TelegramDeliveryError('Telegram HTTP 429 rate limit; remaining notifications will retry on the next run') from None
            print(f'Telegram HTTP 429 rate limit; waiting {delay}s before retry {attempt + 1}/{TELEGRAM_MAX_RATE_RETRIES}', flush=True)
            time.sleep(delay)
            continue

        hints = {400:'check the chat ID or message format', 401:'check the bot token', 403:'check whether the bot can message this chat'}
        hint = hints.get(code, 'check Telegram service availability')
        raise TelegramDeliveryError(f'Telegram HTTP/API {code}: {hint}; notification remains pending') from None


def alert_text(key, job):
    salary = job['salary'] or 'Not listed'
    return (f'🚀 REMOTE JOB MATCH — {job["score"]}/100 keyword score\n\n{job["title"]}\n{job["company"]}\nLocation: {job["location"]}\nSalary: {salary}\nSkills: {", ".join(job["skills"])}\nSource: {job["source"]}\nID: {key}\nReview & apply: {job["url"]}')

def generate_report(state, profile, path=REPORT):
    path.parent.mkdir(parents=True,exist_ok=True)
    esc = lambda v: html.escape(str(v),quote=True)
    data=[]
    for key,job in sorted(state['jobs'].items(),key=lambda kv:(kv[1]['status']!='pending',-kv[1]['score'],kv[0])):
        matches_active = 1 if not state.get('active_profile_id') or job.get('match_profile_id') == state['active_profile_id'] else 0
        data.append(f'<tr data-matched="{matches_active}" data-status="{esc(job["status"])}"><td><strong>{esc(job["title"])}</strong><br><small>{esc(job["company"])}</small></td><td>{esc(job["location"])}</td><td>{job["score"]}/100<br><small>{esc(", ".join(job["skills"]))}</small></td><td>{esc(job["salary"] or "Not listed")}</td><td>{esc(job["status"])}</td><td><small>{esc(job["last_seen"][:10])}<br>{esc(job["source"])}</small></td><td><a href="{esc(job["url"])}" target="_blank" rel="noopener noreferrer">Review &amp; apply ↗</a><br><code>{esc(key)}</code></td></tr>')
    path.write_text('''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Remote Job Finder</title><style>body{font:15px system-ui;color:#172b35;background:#f4f7f7;margin:0}main{max-width:1240px;padding:32px 24px;margin:auto}h1{margin:0 0 10px;font-size:29px}p{line-height:1.5;color:#49616b}section{background:white;padding:20px;border:1px solid #dde5e7;border-radius:12px;margin:18px 0}input,select{font:inherit;padding:11px;border:1px solid #b9ccce;border-radius:7px}input{width:min(400px,85%)}table{border-collapse:collapse;width:100%;text-align:left}td,th{padding:14px 10px;border-bottom:1px solid #e5ebec;vertical-align:top}th{color:#49616b}a{color:#00685f;font-weight:600}small{color:#5d7680}code{font-size:11px}.scroll{overflow-x:auto}button{font:inherit;background:#00685f;color:#fff;border:0;padding:10px 14px;border-radius:6px;cursor:pointer}</style></head><body><main><h1>Remote Job Finder</h1><p>Canada &amp; USA · Keyword-matched software engineering opportunities</p><section><strong>Applicant answers (review exact wording)</strong><p>'''+esc('Canada work authorized: '+('Confirm privately')+' | US work authorized: '+('Confirm privately')+' | Future US sponsorship required: '+('Confirm privately'))+'''</p><p>Enter authorization answers only in your ignored local profile and confirm they apply to each job. Open the employer listing, verify eligibility, then complete the application. A listing may have closed since its last check. The full tracker also retains historical jobs from earlier matching profiles. Use the local application assistant for reviewed submissions; the scheduled monitor never submits applications.</p></section><section><input id="query" placeholder="Search title, company, skills or location"> <select id="filter"><option value="pending">Pending</option><option value="all">All tracked</option><option value="applied">Applied</option><option value="skipped">Skipped</option><option value="review">Needs confirmation</option></select><p id="count"></p><div class="scroll"><table><thead><tr><th>Role</th><th>Location</th><th>Match</th><th>Salary</th><th>Status</th><th>Last observed</th><th>Application</th></tr></thead><tbody>'''+''.join(data)+'''</tbody></table></div></section><p>To record an application after submission, run <code>python monitor.py mark JOB_ID applied</code> in the project. Jobicy rows link to and credit Jobicy. This is a local snapshot, not a guarantee of openings or eligibility.</p></main><script>const q=document.querySelector('#query'),f=document.querySelector('#filter');function filter(){let n=0;document.querySelectorAll('tbody tr').forEach(r=>{let ok=(f.value==='all'||(r.dataset.status===f.value&&(f.value!=='pending'||r.dataset.matched==='1')))&&r.textContent.toLowerCase().includes(q.value.toLowerCase());r.hidden=!ok;if(ok)n++});document.querySelector('#count').textContent=n+' matching tracked jobs'}q.addEventListener('input',filter);f.addEventListener('change',filter);filter()</script></body></html>''',encoding='utf-8')

def scan(config,state,notify=False,save=True,now=None,fresh_run_id=None):
    now = now or utc_now()
    profile_id=matching_profile_id(config['profile'])
    state['active_profile_id']=profile_id
    if fresh_run_id:
        if not notify or not save:
            raise ValueError('Fresh run requires a live notification run')
        if begin_fresh_run(state,fresh_run_id):
            save_state(state)
    boards = list(config['boards'])
    if config.get('jobicy_enabled') and jobicy_due(state,config,now):
        boards.append({'company':'Jobicy','provider':'jobicy','board':'public'})
        state['last_jobicy_attempt'] = now.isoformat()
        if save: save_state(state)
    failures, successes = [], 0
    for board in boards:
        try:
            jobs = fetch_board(board)
            successes += 1
            print(f'{board["company"]}: fetched {len(jobs)} postings')
            for job in jobs:
                m = match(job,config['profile'])
                if not m: continue
                key = fingerprint(m)
                previous = state['jobs'].get(key,{})
                # Prefer employer-hosted application pages over aggregator duplicates.
                if previous and previous['source']!='jobicy' and m['source']=='jobicy' and previous.get('match_profile_id') == profile_id and now - datetime.fromisoformat(previous['last_seen']) <= timedelta(days=1): continue
                m.update(status=previous.get('status','pending'), alerted=previous.get('alerted',False), first_seen=previous.get('first_seen',now.isoformat()), last_seen=now.isoformat(), match_profile_id=profile_id)
                state['jobs'][key] = m
        except (OSError,ValueError,KeyError,TypeError) as exc:
            failures.append(board['company']); print(f'{board["company"]}: fetch failed ({type(exc).__name__}); will retry later')
        finally:
            time.sleep(0.3)
    if save: save_state(state)
    pending = sorted([(k,j) for k,j in state['jobs'].items() if j['status']=='pending' and not j['alerted'] and j.get('match_profile_id')==profile_id and now - datetime.fromisoformat(j['last_seen']) <= timedelta(days=1)],key=lambda kv:-kv[1]['score'])
    batch = pending[:config['max_alerts_per_run']]
    if notify:
        print(f'{len(pending)} pending notifications; sending up to {len(batch)} this run', flush=True)
    for index,(key,job) in enumerate(batch):
        if notify:
            if index:
                time.sleep(TELEGRAM_MESSAGE_DELAY)
            telegram_send(alert_text(key,job)); job['alerted']=True
            if save: save_state(state)
            print(f'Telegram notification {index + 1}/{len(batch)} confirmed (job {key})', flush=True)
        else: print(alert_text(key,job)+'\n')
    print(f'{successes} feeds succeeded; {len(failures)} failed; {len(pending)} pending notifications; {len(state["jobs"])} tracked jobs')
    return 1 if failures or not successes else 0

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    s=sub.add_parser('scan');s.add_argument('--notify',action='store_true');s.add_argument('--dry-run',action='store_true');s.add_argument('--fresh-run',action='store_true',help='Resend pending matches once; requires --notify')
    sub.add_parser('report'); sub.add_parser('open-report')
    m=sub.add_parser('mark');m.add_argument('job_id');m.add_argument('status',choices=['pending','applied','skipped','review'])
    a=sub.add_parser('open');a.add_argument('job_id')
    d=sub.add_parser('prepare');d.add_argument('job_id')
    args=parser.parse_args();config=read_json(CONFIG);config['profile']=load_matching_profile(config['profile']);state=load_state()
    if args.command=='scan':
        if args.dry_run and args.notify: parser.error('Dry-run cannot send Telegram messages')
        if args.fresh_run and (not args.notify or args.dry_run): parser.error('Fresh run requires --notify without --dry-run')
        # GitHub retries of the same run ID must not reset flags again.
        request_id = None
        if args.fresh_run:
            request_id = 'github:' + os.environ['GITHUB_RUN_ID'] if os.getenv('GITHUB_RUN_ID') else 'local:' + uuid.uuid4().hex
        try:
            return scan(config,state,notify=args.notify,save=not args.dry_run,fresh_run_id=request_id)
        except TelegramDeliveryError as exc:
            print(f'Monitor stopped: {exc}', file=sys.stderr, flush=True)
            return 1
        finally:
            # Keep the report available even if Telegram delivery fails.
            generate_report(state,config['profile'])
    if args.command in ('mark','open','prepare'):
        job=state['jobs'].get(args.job_id)
        if not job: parser.error('Unknown job ID')
        if args.command=='mark': job['status']=args.status;save_state(state)
        elif args.command=='open': webbrowser.open(checked_url(job['url'],job['source']))
        else:
            profile=config['profile']; print('REVIEW DRAFT — not submitted\n')
            print(f'Dear {job["company"]} Hiring Team,\n\nI am interested in the {job["title"]} opportunity. My background in backend software engineering includes {", ".join(job["skills"][:6])}. I would welcome the chance to discuss how my experience could contribute to your team.\n\nThank you for your consideration.\n')
            print('Canada work authorization:', 'Confirm privately')
            print('US work authorization:', 'Confirm privately')
            print('Future US sponsorship required:', 'Confirm privately')
            print('Verify these answers for the specific job and attach your current resume before submission.')
    generate_report(state,config['profile'])
    if args.command=='open-report':webbrowser.open(REPORT.as_uri())
    print('Report:',REPORT)
    return 0

if __name__=='__main__':
    try: raise SystemExit(main())
    except MatchingProfileError as exc:
        print(f'Monitor stopped: {exc}',file=sys.stderr);raise SystemExit(1)
    except (RuntimeError,ValueError,OSError,KeyError) as exc:
        print(f'Monitor stopped: {type(exc).__name__}',file=sys.stderr);raise SystemExit(1)
