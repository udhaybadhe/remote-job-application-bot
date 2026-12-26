import tempfile
import unittest
import json
from pathlib import Path
from unittest.mock import patch
import apply_assistant as a
import monitor as m

PROFILE={'canadian_work_authorized':True,'us_work_authorized':True,'future_us_sponsorship_required':False}  # synthetic test fixture

class ApplicationTests(unittest.TestCase):
    def test_us_auth_yes(self):self.assertEqual(a.authorization_answer('Are you currently authorized to work in the United States?',PROFILE),'Yes')
    def test_us_sponsor_no(self):self.assertEqual(a.authorization_answer('Will you require future employer sponsorship to work in the USA?',PROFILE),'No')
    def test_combined_sponsorship_review(self):self.assertIsNone(a.authorization_answer('Will you now or in the future require employer sponsorship to work in the USA?',PROFILE))
    def test_eligibility_not_authorization(self):self.assertIsNone(a.authorization_answer('Are you eligible to work in the USA?',PROFILE))
    def test_canada_auth_yes(self):self.assertEqual(a.authorization_answer('Are you legally authorized to work in Canada?',PROFILE),'Yes')
    def test_unconfigured_authorization(self):self.assertIsNone(a.authorization_answer('Are you currently authorized to work in the USA?',{}))
    def test_generic_sponsor_review(self):self.assertIsNone(a.authorization_answer('Do you need sponsorship?',PROFILE))
    def test_citizen_not_inferred(self):self.assertIsNone(a.authorization_answer('Are you a US citizen?',PROFILE))
    def test_restriction_not_inferred(self):self.assertIsNone(a.authorization_answer('Are you authorized to work in the US without restriction?',PROFILE))
    def test_negative_question_review(self):self.assertIsNone(a.authorization_answer('Are you not authorized to work in the USA?',PROFILE))
    def test_both_locations_review(self):self.assertIsNone(a.authorization_answer('Are you authorized to work in the US and Canada?',PROFILE))
    def test_conflicting_question_review(self):self.assertIsNone(a.authorization_answer('Are you authorized to work in the US without sponsorship?',PROFILE))
    def test_exact_option(self):self.assertEqual(a.matching_option([{'label':'No','value':'0'},{'label':'Yes','value':'1'}],'No'),'0')
    def test_dont_guess_option(self):self.assertIsNone(a.matching_option([{'label':'No, I am a US citizen','value':'0'}],'No'))
    def test_host(self):self.assertEqual(a.employer_host('https://jobs.lever.co/abc'),'jobs.lever.co')
    def test_reject_non_https(self):
        for bad in ('http://jobs.lever.co/abc','javascript:alert(1)','https://x:secret@jobs.lever.co/abc'):
            with self.subTest(bad=bad),self.assertRaises(ValueError):a.employer_host(bad)
    def test_ambiguous_submit_rejected(self):
        self.assertIsNone(a.SUBMIT_LABEL.fullmatch('Apply Now'));self.assertIsNone(a.SUBMIT_LABEL.fullmatch('Continue'));self.assertIsNotNone(a.SUBMIT_LABEL.fullmatch('Submit Application'))
    def test_signup_specific_button(self):self.assertIsNotNone(a.CREATE_LABEL.fullmatch('Create Account'));self.assertIsNone(a.CREATE_LABEL.fullmatch('Log in'))
    def test_no_application_without_receipt(self):self.assertIsNone(a.SUCCESS.search('Your application is incomplete.'))
    def test_receipt(self):self.assertIsNotNone(a.SUCCESS.search('Thank you for applying!'))
    def test_automation_restriction(self):self.assertIsNotNone(a.NO_AUTOMATION.search('Automated applications are not permitted.'))
    def test_pending_batch(self):
        state={'jobs':{'a':{'status':'pending','score':90},'b':{'status':'applied','score':100},'c':{'status':'pending','score':80},'d':{'status':'review','score':99}}}
        self.assertEqual([k for k,j in a.choose_jobs(state,None,1)],['a'])
        with self.assertRaises(ValueError):a.choose_jobs(state,'b',1)
    def test_pending_batch_filters_old_matching_profile(self):
        state={'active_profile_id':'current','jobs':{'old':{'status':'pending','score':99,'match_profile_id':'old'},'new':{'status':'pending','score':60,'match_profile_id':'current'}}}
        self.assertEqual([k for k,v in a.choose_jobs(state,None,10)],['new'])
        with self.assertRaises(ValueError):a.choose_jobs(state,'old',1)
    def test_validate_private_profile(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'profile.private.json';resume=Path(d)/'resume.pdf';resume.write_bytes(b'fixture')
            p.write_text(json.dumps({'first_name':'Test','last_name':'Applicant','email':'test@example.com','resume_path':'resume.pdf'}))
            self.assertEqual(a.validate_profile(p)['resume_path'],str(resume))
    def test_reject_password_in_profile(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'profile.private.json';p.write_text(json.dumps({'password':'placeholder'}))
            with self.assertRaisesRegex(ValueError,'do not store passwords'):a.validate_profile(p)
    @patch.object(m,'save_state')
    @patch.object(m,'load_state',return_value={'jobs':{'x':{'status':'pending'}}})
    def test_record_application(self,load,save):
        a.record_application('x');self.assertEqual(save.call_args.args[0]['jobs']['x']['status'],'applied')

    @patch.object(m,'save_state')
    @patch.object(m,'load_state',return_value={'jobs':{'x':{'status':'pending'}}})
    def test_uncertain_submission_needs_review(self,load,save):
        a.record_application('x','review');self.assertEqual(save.call_args.args[0]['jobs']['x']['status'],'review')

if __name__=='__main__':unittest.main()
