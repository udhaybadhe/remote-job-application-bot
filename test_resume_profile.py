import copy
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import monitor as m
import resume_profile as r
from test_monitor import job, NOW, CONFIG

class ResumeProfileTests(unittest.TestCase):
    def test_resume_extracts_skills_not_private_details(self):
        result=r.derive_profile('Sample Applicant, secret@example.com. Java Spring Boot Kafka and Kubernetes.',CONFIG['profile'])
        self.assertIn('Java',result['skills'])
        self.assertIn('Kafka',result['skills'])
        self.assertNotIn('Redis',result['skills'])
        self.assertNotIn('secret@example.com',json.dumps(result))
        self.assertEqual(set(result),{'roles','skills','minimum_skill_matches','countries'})

    def test_java_not_javascript(self):
        result=r.derive_profile('JavaScript TypeScript',CONFIG['profile'])
        self.assertNotIn('Java',result['skills'])
        self.assertIn('JavaScript',result['skills'])

    def test_user_supplied_role(self):
        result=r.derive_profile('Java Kafka',CONFIG['profile'],roles=['Senior Java Engineer'])
        self.assertEqual(result['roles'],['Senior Java Engineer'])

    def test_no_matching_skills_fails(self):
        with self.assertRaises(ValueError):
            r.derive_profile('A sample with no known technologies',CONFIG['profile'])

    def test_text_and_docx(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fixture.txt';p.write_text('Java Kafka',encoding='utf-8')
            self.assertEqual(r.resume_text(p),'Java Kafka')
            p=Path(d)/'fixture.docx'
            with zipfile.ZipFile(p,'w') as z:
                z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Java Kafka</w:t></w:r></w:p></w:body></w:document>')
            self.assertEqual(r.resume_text(p),'Java Kafka')

    def test_pdf_if_dependency_installed(self):
        try:
            from pypdf import PdfWriter
            from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        except ImportError:
            self.skipTest('Optional pypdf dependency not installed')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fixture.pdf'
            writer=PdfWriter()
            page=writer.add_blank_page(width=300,height=300)
            font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
            page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
            stream=DecodedStreamObject()
            stream.set_data(b'BT /F1 12 Tf 20 100 Td (Java Kafka) Tj ET')
            page[NameObject('/Contents')]=stream
            with p.open('wb') as f: writer.write(f)
            self.assertIn('Java Kafka',r.resume_text(p))

    def test_secret_overrides_local(self):
        profile=r.derive_profile('Java Kafka',CONFIG['profile'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'profile.match.private.json';p.write_text('{}')
            with patch.dict(os.environ,{'JOB_PROFILE_JSON':json.dumps(profile)}):
                self.assertEqual(m.load_matching_profile(CONFIG['profile'],p),profile)

    def test_invalid_secret_does_not_fall_back(self):
        with patch.dict(os.environ,{'JOB_PROFILE_JSON':'not-json-private-content'}):
            with self.assertRaisesRegex(m.MatchingProfileError,'not valid JSON') as cm:
                m.load_matching_profile(CONFIG['profile'])
        self.assertNotIn('not-json-private-content',str(cm.exception))

    def test_reject_private_details_in_matching_profile(self):
        value=copy.deepcopy(CONFIG['profile']);value['email']='example@example.com'
        with self.assertRaises(m.MatchingProfileError):m.validate_matching_profile(value)

    def test_profile_skill_dedup_and_validation(self):
        value=copy.deepcopy(CONFIG['profile']);value.update(skills=['Java','java','Kafka'],minimum_skill_matches=2)
        self.assertEqual(m.validate_matching_profile(value)['skills'],['Java','Kafka'])
        value['minimum_skill_matches']=3
        with self.assertRaises(m.MatchingProfileError):m.validate_matching_profile(value)

class FreshRunTests(unittest.TestCase):
    @staticmethod
    def config():
        cfg=copy.deepcopy(CONFIG);cfg['boards']=cfg['boards'][:1];cfg['jobicy_enabled']=False
        return cfg

    @patch.object(m.time,'sleep')
    @patch.object(m,'save_state')
    @patch.object(m,'telegram_send')
    @patch.object(m,'fetch_board',return_value=[job(),job(company='Other Example')])
    def test_fresh_run_resends_once_and_preserves_application_status(self,fetch,send,save,sleep):
        cfg=self.config();state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        m.scan(cfg,state,notify=True,now=NOW);self.assertEqual(send.call_count,2)
        key=next(iter(state['jobs']));state['jobs'][key]['status']='applied'
        m.scan(cfg,state,notify=True,now=NOW,fresh_run_id='github:100')
        self.assertEqual(send.call_count,3)
        self.assertEqual(state['jobs'][key]['status'],'applied')
        m.scan(cfg,state,notify=True,now=NOW,fresh_run_id='github:100')
        self.assertEqual(send.call_count,3)
        m.scan(cfg,state,notify=True,now=NOW)
        self.assertEqual(send.call_count,3)

    @patch.object(m.time,'sleep')
    @patch.object(m,'save_state')
    @patch.object(m,'telegram_send')
    @patch.object(m,'fetch_board')
    def test_new_profile_does_not_alert_old_nonmatching_job(self,fetch,send,save,sleep):
        cfg=self.config();state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        fetch.return_value=[job()]
        m.scan(cfg,state,notify=False,now=NOW)
        cfg['profile']['skills']=['Python','Django'];fetch.return_value=[job(),job(company='Python Example',description='Python Django')]
        m.scan(cfg,state,notify=True,now=NOW,fresh_run_id='github:101')
        self.assertEqual(send.call_count,1)
        self.assertIn('Python Example',send.call_args.args[0])
        self.assertEqual(len(state['jobs']),2)

    def test_fresh_dry_run_rejected(self):
        state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        with self.assertRaises(ValueError):
            m.scan(self.config(),state,notify=False,save=False,now=NOW,fresh_run_id='dry-run')
        self.assertNotIn('fresh_run_ids',state)

if __name__=='__main__':unittest.main()
