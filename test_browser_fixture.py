"""Optional local-only browser integration test; no network or real applications."""
import shutil
import os
import tempfile
import unittest
from pathlib import Path
import apply_assistant as a
import monitor as m

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright=None

@unittest.skipUnless(sync_playwright and os.getenv('RUN_BROWSER_FIXTURE')=='1','Optional: set RUN_BROWSER_FIXTURE=1 after installing Playwright Chromium')
class LocalBrowserFixtureTest(unittest.TestCase):
    def test_fill_known_fields_and_submit_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            resume=Path(d)/'fixture.pdf';resume.write_bytes(b'%PDF synthetic fixture only')
            private={'first_name':'Example','last_name':'Applicant','email':'test@example.com','resume_path':str(resume)}
            cfg={'canadian_work_authorized':True,'us_work_authorized':True,'future_us_sponsorship_required':False}  # synthetic fixture
            with sync_playwright() as p:
                browser=p.chromium.launch(headless=True)
                try:
                    page=browser.new_page()
                    # The entire page is a local synthetic fixture and never uses a real origin or the network.
                    page.set_content('''<form id="app"><label for="first">First Name</label><input id="first"><label for="last">Last Name</label><input id="last"><label for="email">Email address</label><input id="email" type="email"><label for="pwd">Password</label><input id="pwd" type="password"><label for="auth">Are you currently authorized to work in the USA?</label><select id="auth"><option value="">Select</option><option value="y">Yes</option><option value="n">No</option></select><fieldset><legend>Will you need future sponsorship to work in the USA?</legend><label><input type="radio" name="sponsorship" value="y">Yes</label><label><input type="radio" name="sponsorship" value="n">No</label></fieldset><label for="unspecified">Do you need sponsorship?</label><select id="unspecified"><option value="">Select</option><option value="y">Yes</option><option value="n">No</option></select><label for="resume">Resume</label><input id="resume" type="file"><button type="submit">Submit Application</button></form><script>document.querySelector('form').addEventListener('submit',e=>{e.preventDefault();document.body.textContent='Thank you for applying!';})</script>''')
                    self.assertEqual(set(a.fill_text_fields(page,private)),{'first_name','last_name','email'})
                    self.assertEqual(page.locator('#pwd').input_value(),'')
                    self.assertEqual(len(a.fill_auth_fields(page,cfg)),2)
                    self.assertEqual(page.locator('#auth').input_value(),'y')
                    self.assertTrue(page.locator('input[name="sponsorship"][value="n"]').is_checked())
                    self.assertEqual(page.locator('#unspecified').input_value(),'')
                    self.assertTrue(a.upload_resume(page,private))
                    self.assertEqual(page.locator('#resume').evaluate('el=>el.files[0].name'),'fixture.pdf')
                    page.get_by_role('button',name=a.SUBMIT_LABEL).click()
                    self.assertIsNotNone(a.SUCCESS.search(page.locator('body').inner_text()))
                finally:browser.close()

if __name__=='__main__':unittest.main()
