"""Visible local-browser application assistant for user-reviewed submissions.

No credential storage, CAPTCHA solving, unattended submission or secret logging.
Signup form assistance is optional; credentials, OTP and ambiguous required questions are user steps.
"""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
import monitor

AUTH_FIELDS = {'canadian_work_authorized', 'us_work_authorized', 'future_us_sponsorship_required'}
ROOT = Path(__file__).resolve().parent
PROFILE = ROOT / 'profile.private.json'
BROWSER_PROFILE = ROOT / '.browser-profile'

# Only explicit, narrowly scoped field labels. Never fill password, SSN,
# birthdate, demographics, EEO, consent, compensation, or legal attestations.
FIELD_PATTERNS = {
    'first_name': r'^\s*(?:legal\s+)?first\s+name\s*\*?\s*$',
    'last_name': r'^\s*(?:legal\s+)?(?:last|family)\s+name\s*\*?\s*$',
    'email': r'^\s*(?:email(?:\s+address)?|e-mail(?:\s+address)?)\s*\*?\s*$',
    'phone': r'^\s*(?:phone(?:\s+number)?|telephone(?:\s+number)?|mobile\s+number)\s*\*?\s*$',
    'city': r'^\s*(?:current\s+)?city\s*\*?\s*$',
    'linkedin': r'^\s*linkedin(?:\s+(?:profile|url|profile url))?\s*\*?\s*$',
    'portfolio': r'^\s*(?:portfolio(?:\s+url)?|personal\s+website|website)\s*\*?\s*$',
}
RESUME_LABEL = re.compile(r'^\s*(?:upload\s+)?(?:resume(?:\s*/\s*cv)?|résumé|cv|curriculum vitae)(?:\s+file)?\s*\*?\s*$',re.I)
CREATE_LABEL = re.compile(r'^\s*(?:create (?:my |your |an )?account|sign up|register)\s*$',re.I)
SUBMIT_LABEL = re.compile(r'^\s*(?:submit(?: my| your)? application|send application|submit my job application)\s*$',re.I)
SUCCESS = re.compile(r'\b(?:thank you for (?:applying|your application)|your application (?:has been|was|is) (?:successfully )?(?:submitted|received)|application successfully submitted)\b',re.I)
NO_AUTOMATION = re.compile(r'\b(?:automated (?:job )?applications (?:are )?(?:not permitted|prohibited|not accepted)|do not use (?:bots|automated tools) to apply|no automated applications)\b',re.I)

def validate_profile(profile_path=PROFILE):
    data=json.loads(profile_path.read_text(encoding='utf-8'))
    if not isinstance(data,dict): raise ValueError('Private profile must be a JSON object')
    # Avoid accepting a password, token or unrelated credential in this file.
    allowed=set(FIELD_PATTERNS)|{'resume_path'}|AUTH_FIELDS
    if set(data)-allowed: raise ValueError('Unsupported private profile fields; do not store passwords or tokens here')
    for key in ('first_name','last_name','email','resume_path'):
        if not isinstance(data.get(key),str) or not data[key].strip() or data[key].startswith(('YOUR_','PATH_TO_')):
            raise ValueError(f'Complete {key} in profile.private.json first')
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',data['email']): raise ValueError('Invalid email format')
    for key in set(FIELD_PATTERNS):
        if key in data and not isinstance(data[key],str): raise ValueError('Profile values must be strings')
    for key in AUTH_FIELDS:
        if data.get(key) is not None and type(data[key]) is not bool:
            raise ValueError(f'{key} must be true, false or null; null leaves the question for review')
    resume=Path(data['resume_path']).expanduser()
    if not resume.is_absolute(): resume=profile_path.parent/resume
    resume=resume.resolve()
    if not resume.is_file() or resume.suffix.lower() not in ('.pdf','.docx','.doc'):
        raise ValueError('Resume must be an existing PDF or Word document')
    data['resume_path']=str(resume)
    return data

def employer_host(url):
    p=urlsplit(url)
    if p.scheme!='https' or not p.hostname or p.username or p.password:
        raise ValueError('Application form must use a verified HTTPS website')
    return p.hostname

def authorization_answer(question,profile):
    """Return only unambiguous Yes/No answers to the confirmed country-specific questions."""
    q=' '.join(str(question).lower().split())
    us=bool(re.search(r'\b(?:united states|u\.?s\.?a?\.?|us work)\b',q))
    ca=bool(re.search(r'\b(?:canada|canadian)\b',q))
    if us and ca: return None
    # Exclude specific immigration categories, citizenship, and employer restrictions.
    if re.search(r'\b(?:citizen(?:ship)?|permanent resident|green card|tn visa|h-?1b|security clearance|export control|unrestricted|without restriction)\b',q): return None
    if re.search(r'\b(?:not|never|cannot|unable)\b',q): return None
    if us and re.search(r'\b(?:require|need)\b',q) and 'sponsor' in q and 'future' in q and not re.search(r'\b(?:now|current|currently|today|present)\b',q):
        return 'Yes' if profile.get('future_us_sponsorship_required') is True else 'No' if profile.get('future_us_sponsorship_required') is False else None
    if re.search(r'\b(?:authorized|authorised|authorization|authorisation)\b',q) and re.search(r'\bwork\b',q) and 'sponsor' not in q:
        if us:return 'Yes' if profile.get('us_work_authorized') is True else 'No' if profile.get('us_work_authorized') is False else None
        if ca:return 'Yes' if profile.get('canadian_work_authorized') is True else 'No' if profile.get('canadian_work_authorized') is False else None
    return None

def matching_option(options,answer):
    """Do not infer answers from a long select label or a yes/no variant."""
    return next((x['value'] for x in options if x.get('label','').strip().casefold()==answer.casefold() and x.get('value') not in (None,'')),None)

def fill_text_fields(page,profile):
    filled=[]
    for key,pattern in FIELD_PATTERNS.items():
        if not profile.get(key):continue
        field=page.get_by_label(re.compile(pattern,re.I))
        if field.count()!=1:continue
        try:
            tag=field.evaluate('(el) => el.tagName.toLowerCase()')
            typ=(field.get_attribute('type') or 'text').lower()
            if tag!='input' or typ not in ('text','email','tel','url','search'):continue
            if field.is_visible() and field.is_enabled() and field.input_value()=='' and field.is_editable():
                field.fill(profile[key]);filled.append(key)
        except Exception:continue # unsupported/custom element: leave for human review
    return filled

def question_label(locator):
    # DOM-backed, visible form labels only; never inspect unrelated page content.
    return locator.evaluate('''el => Array.from(el.labels || []).map(x=>x.innerText).join(' ') || el.getAttribute('aria-label') || '' ''')

def fill_auth_fields(page,applicant):
    filled=[]
    for field in page.locator('select').all():
        try:
            if not field.is_visible() or not field.is_enabled():continue
            q=question_label(field);answer=authorization_answer(q,applicant)
            if answer is None:continue
            opts=field.evaluate('el => Array.from(el.options).map(o=>({value:o.value,label:o.textContent}))')
            current=field.input_value()
            # Preserve answers already selected, even if they differ.
            if current and any(o['value']==current and o['label'].strip().casefold() in ('yes','no') for o in opts):continue
            value=matching_option(opts,answer)
            if value is not None:field.select_option(value=value);filled.append(q)
        except Exception:continue
    for group in page.locator('fieldset').all():
        try:
            legend=group.locator('legend')
            if legend.count()!=1 or not legend.is_visible():continue
            q=legend.inner_text();answer=authorization_answer(q,applicant)
            if answer is None or group.locator('input[type="radio"]:checked').count():continue
            radio=group.get_by_role('radio',name=re.compile(r'^\s*'+answer+r'\s*$',re.I))
            if radio.count()==1 and radio.is_visible() and radio.is_enabled():radio.check();filled.append(q)
        except Exception:continue
    return filled

def upload_resume(page,profile):
    file=page.get_by_label(RESUME_LABEL)
    if file.count()!=1:return False
    try:
        if (file.get_attribute('type') or '').lower()!='file':return False
        if file.evaluate('el => el.files && el.files.length'):
            return False  # preserve a previously attached document
        file.set_input_files(profile['resume_path']);return True
    except Exception:return False

def is_login_or_signup(page):
    # Password inputs on the actual visible screen imply account steps,
    # not permission to type or create credentials.
    return page.locator('input[type="password"]:visible').count()>0

def assist_signup(page,profile):
    """Optional, interactive account signup. User enters & stores unique credentials."""
    host=employer_host(page.url)
    if NO_AUTOMATION.search(page.locator('body').inner_text()):
        print('Automation restriction visible. Complete signup/manual application yourself.');return
    button=page.get_by_role('button',name=CREATE_LABEL)
    if button.count()!=1 or not button.is_visible():
        print('This does not look like a recognized signup form. Navigate to the official Create Account page yourself.')
        return
    print(f'Account registration destination: {host}. Only your name and email will be filled; credentials and verification remain private.')
    if input(f'Type FILL SIGNUP {host} to fill registration details, or Enter to cancel: ').strip()!=f'FILL SIGNUP {host}':return
    if employer_host(page.url)!=host:print('Destination changed; signup stopped.');return
    selected={k:profile[k] for k in ('first_name','last_name','email') if k in profile}
    print('Registration details filled:', ', '.join(fill_text_fields(page,selected)) or 'none')
    print('In the browser, generate a unique password with your password manager, complete required fields, and review any applicable terms. Never use a work password.')
    if input(f'Type CREATE ACCOUNT {host} after reviewing to submit registration, or Enter to do it yourself: ').strip()!=f'CREATE ACCOUNT {host}':return
    if employer_host(page.url)!=host:print('Destination changed; account request stopped.');return
    button=page.get_by_role('button',name=CREATE_LABEL)
    if button.count()!=1 or not button.is_visible() or not button.is_enabled():print('No unique enabled registration button. Complete signup manually.');return
    try:button.click(timeout=15000)
    except Exception:print('Registration result uncertain. Check the page before retrying.');return
    print('Registration form submitted, but account creation is not confirmed. Complete any email/OTP verification and verify login in the visible browser.')


def record_application(job_id,status='applied'):
    current=monitor.load_state()
    if job_id not in current['jobs']:raise ValueError('Job was removed from local state; do not mark automatically')
    current['jobs'][job_id]['status']=status
    monitor.save_state(current)

def choose_jobs(state,selected,limit):
    active=state.get('active_profile_id')
    eligible=lambda job: job.get('status')=='pending' and (not active or job.get('match_profile_id')==active)
    if selected:
        job=state['jobs'].get(selected)
        if not job:raise ValueError('Unknown job ID')
        if not eligible(job):raise ValueError('Job is not pending under the active matching profile; check the latest scan and status')
        return [(selected,job)]
    return sorted([(i,j) for i,j in state['jobs'].items() if eligible(j)],key=lambda kv:-kv[1]['score'])[:limit]

def active_page(context,previous):
    # If user opened another tab, use newest, but require explicit destination approval.
    pages=context.pages
    return pages[-1] if pages else previous

def handle_job(context,job_id,job,profile,applicant):
    page=context.new_page()
    try:
        url=monitor.checked_url(job['url'],job['source'])
        page.goto(url,wait_until='domcontentloaded',timeout=45000)
    except Exception:
        print('Could not load the listing. No submission attempted.');return 'skip'
    print(f'\nJOB {job_id}: {job["title"]} — {job["company"]}\n{job["location"]}\n')
    print('Open the actual employer application form. If an account is required, choose Create Account / Sign Up, use a unique password in your password manager and finish verification yourself. Do not share credentials with this script.')
    while True:
        choice=input('Press Enter when the application form is ready, A for account signup assistance, S to skip, Q to quit: ').strip().lower()
        if choice in ('s','q'):return 'quit' if choice=='q' else 'skip'
        page=active_page(context,page)
        try: host=employer_host(page.url)
        except ValueError:
            print('Form is not on a valid HTTPS destination. Navigate to the official application page.');continue
        if choice=='a':
            assist_signup(page,profile);continue
        if is_login_or_signup(page):
            print('Account sign-up/sign-in is still visible. Finish it securely in the browser, then continue.');continue
        if NO_AUTOMATION.search(page.locator('body').inner_text()):
            print('This site says not to use application automation. Complete the application manually.');return 'skip'
        print(f'Destination: {host}. Review this is the correct employer application page. The assistant will provide your private profile, authorization answers and resume to this destination if matching fields exist.')
        if input(f'Type FILL {host} to authorize form filling, or press Enter to skip: ').strip()!=f'FILL {host}':return 'skip'
        if employer_host(page.url)!=host:print('Destination changed; form filling stopped.');return 'skip'
        filled=fill_text_fields(page,profile);answers=fill_auth_fields(page,applicant);resume=upload_resume(page,profile)
        print('Auto-filled fields:',', '.join(filled) or 'none')
        print('Country-specific authorization fields filled:',len(answers))
        print('Resume attached:' ,'yes' if resume else 'No — attach manually if required')
        print('Review every answer. Complete missing, ambiguous or custom questions, check legal terms, and verify resume and destination in the browser. No consent boxes are filled automatically.')
        break
    action=input(f'Type SUBMIT {job_id} after reviewing to click a recognized submission button, M to submit manually, or Enter to leave pending: ').strip()
    if action==f'SUBMIT {job_id}':
        try:
            if employer_host(page.url)!=host:print('Destination changed. Reopen and reauthorize before filling/submitting.');return 'skip'
            if NO_AUTOMATION.search(page.locator('body').inner_text()):print('Automation restriction visible. Submit manually if appropriate.');return 'skip'
            button=page.get_by_role('button',name=SUBMIT_LABEL)
            if button.count()!=1 or not button.is_visible() or not button.is_enabled():
                print('No unique recognized Submit Application button. Submit manually.');action='M'
            else:
                before=page.locator('body').inner_text()
                record_application(job_id,'review')
                button.click(timeout=15000)
                # A server response / validation error may take time. Never loop/retry submit.
                try:page.get_by_text(SUCCESS).first.wait_for(state='visible',timeout=15000)
                except Exception:pass
                after=page.locator('body').inner_text()
                if SUCCESS.search(after) and not SUCCESS.search(before):
                    record_application(job_id);print('Visible application receipt detected. Marked applied.');return 'applied'
                print('No unambiguous new receipt detected; check the browser. Do not resubmit blindly.')
                action='M'
        except Exception:
            print('Submission result uncertain. Review the employer site before trying again.');action='M'
    if action.upper()=='M':
        record_application(job_id,'review')
        if input(f'After you have actually submitted and seen the receipt, type APPLIED {job_id}: ').strip()==f'APPLIED {job_id}':
            record_application(job_id);print('User-confirmed application recorded.');return 'applied'
    print('No successful submission recorded. An attempted submission remains in review until you resolve it.');return 'skip'

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--job',help='Apply to one tracked job ID')
    mode.add_argument('--batch',type=int,help='Review a batch of 1–20 pending jobs')
    parser.add_argument('--profile',type=Path,default=PROFILE)
    args=parser.parse_args()
    if args.batch is not None and not 1<=args.batch<=20:parser.error('--batch must be 1 to 20')
    profile=validate_profile(args.profile);state=monitor.load_state();config=monitor.read_json(monitor.CONFIG)
    jobs=choose_jobs(state,args.job,args.batch or 1)
    if not jobs:print('No pending applications. Run monitor.py scan first.');return 0
    try:from playwright.sync_api import sync_playwright
    except ImportError:raise RuntimeError('Install optional requirements-apply.txt and Playwright Chromium first') from None
    print('The application assistant runs in a visible local browser. Review each employer and authorize each submission. No passwords are stored or uploaded by this script.')
    with sync_playwright() as p:
        context=p.chromium.launch_persistent_context(str(BROWSER_PROFILE),headless=False)
        try:
            for job_id,job in jobs:
                if handle_job(context,job_id,job,profile,profile)=='quit':break
        finally:context.close()
    monitor.generate_report(monitor.load_state(),config['profile'])
    return 0

if __name__=='__main__':
    try:raise SystemExit(main())
    except (ValueError,RuntimeError,OSError) as exc:
        print(str(exc),file=sys.stderr);raise SystemExit(1)
