import copy
import io
import os
import urllib.error
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, MagicMock
import monitor as m

CONFIG=m.read_json(m.CONFIG)
PROFILE=CONFIG['profile']
NOW=datetime(2026,12,25,15,0,tzinfo=timezone.utc)

def job(**changes):
    base=dict(id='greenhouse:test:1', company='Example Bank', title='Senior Backend Engineer',location='Remote Canada',work='remote',type='Full-time',description='Java Spring Boot Kafka Kubernetes',source='greenhouse',url='https://job-boards.greenhouse.io/example/jobs/1',posted='',salary='')
    base.update(changes);return base

class FilterTests(unittest.TestCase):
    def test_canada(self): self.assertEqual(m.match(job(),PROFILE)['regions'],['Canada'])
    def test_usa(self): self.assertEqual(m.match(job(location='Remote United States'),PROFILE)['regions'],['USA'])
    def test_both(self): self.assertEqual(m.match(job(location='Remote North America'),PROFILE)['regions'],['Canada','USA'])
    def test_worldwide(self): self.assertEqual(m.match(job(location='Worldwide'),PROFILE)['regions'],['Canada','USA'])
    def test_no_location_guess(self): self.assertIsNone(m.match(job(location='Remote'),PROFILE))
    def test_uk_filtered(self): self.assertIsNone(m.match(job(location='Remote UK'),PROFILE))
    def test_hybrid(self): self.assertIsNone(m.match(job(work='hybrid'),PROFILE))
    def test_onsite(self): self.assertIsNone(m.match(job(location='Remote or on-site Canada'),PROFILE))
    def test_citizenship(self): self.assertIsNone(m.match(job(description='Java Kafka; US citizenship required'),PROFILE))
    def test_junior(self): self.assertIsNone(m.match(job(title='Junior Software Engineer'),PROFILE))
    def test_unrelated(self): self.assertIsNone(m.match(job(title='Product Manager'),PROFILE))
    def test_java_not_javascript(self): self.assertIsNone(m.match(job(description='Javascript Kafka'),PROFILE))
    def test_minimum_match(self): self.assertIsNone(m.match(job(description='Java'),PROFILE))
    def test_keyword_score(self): self.assertEqual(m.match(job(),PROFILE)['score'],70)
    def test_duplicate_fingerprint(self):
        a=m.match(job(),PROFILE);b=m.match(job(source='jobicy',id='jobicy:public:1',url='https://jobicy.com/jobs/1'),PROFILE)
        self.assertEqual(m.fingerprint(a),m.fingerprint(b))
    def test_other_location_distinct(self):self.assertNotEqual(m.fingerprint(m.match(job(),PROFILE)),m.fingerprint(m.match(job(location='Remote USA'),PROFILE)))

class SourceTests(unittest.TestCase):
    def test_greenhouse(self):
        row={'id':1,'title':'Senior Backend Engineer','absolute_url':'https://job-boards.greenhouse.io/example/jobs/1?gh_src=x','location':{'name':'Remote Canada'},'content':'<p>Java &amp; Kafka</p>'}
        j=m.make_job('greenhouse',{'board':'example','company':'Example'},row)
        self.assertEqual(j['description'],'Java & Kafka');self.assertEqual(j['url'],'https://job-boards.greenhouse.io/example/jobs/1');self.assertIsNotNone(m.match(j,PROFILE))
    def test_lever(self):
        row={'id':'1','text':'Senior Backend Engineer','applyUrl':'https://jobs.lever.co/example/1/apply','categories':{'location':'US','commitment':'Full-time'},'workplaceType':'remote','descriptionPlain':'Java Kafka'}
        j=m.make_job('lever',{'board':'example','company':'Example'},row);self.assertEqual(m.match(j,PROFILE)['regions'],['USA'])
    def test_ashby(self):
        row={'title':'Senior Software Engineer','jobUrl':'https://jobs.ashbyhq.com/example/1','applyUrl':'https://jobs.ashbyhq.com/example/1/application','location':'Canada','isRemote':True,'isListed':True,'descriptionPlain':'Java Kafka','compensation':{'compensationTierSummary':'CAD 120K–180K'}}
        j=m.make_job('ashby',{'board':'example','company':'Example'},row);self.assertEqual(j['salary'],'CAD 120K–180K');self.assertIsNotNone(m.match(j,PROFILE))
        row['isListed']=False;self.assertIsNone(m.make_job('ashby',{'board':'example','company':'Example'},row))
    def test_jobicy(self):
        row={'id':1,'jobTitle':'Senior Backend Engineer','companyName':'Example','jobGeo':'Anywhere','jobDescription':'Java Kafka','url':'https://jobicy.com/jobs/example','salaryMin':150000,'salaryMax':190000,'salaryCurrency':'USD','salaryPeriod':'yearly'}
        j=m.make_job('jobicy',{'board':'public'},row);self.assertEqual(j['salary'],'USD 150,000–190,000 / yearly');self.assertEqual(m.match(j,PROFILE)['regions'],['Canada','USA'])
    def test_unsafe_url(self):
        for url in ('javascript:alert(1)','http://jobs.lever.co/x','https://jobs.lever.co.evil.example/x','https://alice:secret@jobs.lever.co/x'):
            with self.subTest(url=url),self.assertRaises(ValueError):m.checked_url(url,'lever')
    def test_jobicy_cadence(self):
        state={'last_jobicy_attempt':(NOW-timedelta(minutes=50)).isoformat()};self.assertFalse(m.jobicy_due(state,CONFIG,NOW));self.assertTrue(m.jobicy_due(state,CONFIG,NOW+timedelta(minutes=16)))
    @patch.object(m,'get_json',side_effect=[{'jobs':[],'nextCursor':'a'},{'jobs':[],'nextCursor':None},{'jobs':[],'nextCursor':None}])
    @patch.object(m.time,'sleep')
    def test_cursor(self,sleep,get):
        self.assertEqual(m.fetch_board({'provider':'jobicy','board':'public','company':'Jobicy'}),[]);self.assertEqual(get.call_count,3);self.assertIn('cursor=a',get.call_args_list[1].args[0])

class StateTests(unittest.TestCase):
    def test_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'state.json';m.save_state({'version':1,'jobs':{},'last_jobicy_attempt':''},p);self.assertEqual(m.load_state(p)['jobs'],{})
    def test_corrupt_state(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'state.json';p.write_text('{')
            with self.assertRaises(ValueError):m.load_state(p)
            self.assertEqual(p.read_text(),'{')
    def test_report_escapes_html(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'report.html';j=m.match(job(),PROFILE);j.update(title='<script>alert(1)</script>',status='pending',last_seen=NOW.isoformat(),alerted=False)
            m.generate_report({'jobs':{'abc':j}},PROFILE,p);s=p.read_text();self.assertIn('&lt;script&gt;',s);self.assertIn('US work authorized: Confirm privately',s);self.assertIn('Future US sponsorship required: Confirm privately',s)
    @patch.object(m.time,'sleep')
    @patch.object(m,'save_state')
    @patch.object(m,'telegram_send')
    @patch.object(m,'fetch_board',return_value=[job()])
    def test_no_duplicate_notifications(self,fetch,send,save,sleep):
        config=copy.deepcopy(CONFIG);config['boards']=config['boards'][:1];config['jobicy_enabled']=False
        state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        self.assertEqual(m.scan(config,state,notify=True,now=NOW),0);self.assertEqual(send.call_count,1)
        m.scan(config,state,notify=True,now=NOW+timedelta(minutes=30));self.assertEqual(send.call_count,1)
        key=next(iter(state['jobs']));state['jobs'][key]['status']='applied'
        m.scan(config,state,notify=True,now=NOW+timedelta(minutes=60));self.assertEqual(state['jobs'][key]['status'],'applied');self.assertEqual(send.call_count,1)
    @patch.object(m.time,'sleep')
    @patch.object(m,'save_state')
    @patch.object(m,'telegram_send')
    @patch.object(m,'fetch_board',return_value=[job()])
    def test_dry_run_no_write_no_message(self,fetch,send,save,sleep):
        config=copy.deepcopy(CONFIG);config['boards']=config['boards'][:1];config['jobicy_enabled']=False
        state={'version':1,'jobs':{},'last_jobicy_attempt':''};self.assertEqual(m.scan(config,state,notify=False,save=False,now=NOW),0);send.assert_not_called();save.assert_not_called()
    @patch.object(m.time,'sleep')
    @patch.object(m,'save_state')
    @patch.object(m,'telegram_send',side_effect=RuntimeError('Telegram delivery failed'))
    @patch.object(m,'fetch_board',return_value=[job()])
    def test_retry_failed_telegram(self,fetch,send,save,sleep):
        config=copy.deepcopy(CONFIG);config['boards']=config['boards'][:1];config['jobicy_enabled']=False;state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        with self.assertRaises(RuntimeError):m.scan(config,state,notify=True,now=NOW)
        self.assertFalse(next(iter(state['jobs'].values()))['alerted'])
    @patch.object(m.time,'sleep')
    @patch.object(m,'fetch_board',side_effect=ValueError('Unavailable'))
    def test_failure_no_reset(self,fetch,sleep):
        config=copy.deepcopy(CONFIG);config['boards']=config['boards'][:1];config['jobicy_enabled']=False;state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        self.assertEqual(m.scan(config,state,save=False,now=NOW),1)

class TelegramTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN':'fixture-token', 'TELEGRAM_CHAT_ID':'fixture-chat'})
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def response(payload):
        context = MagicMock()
        context.__enter__.return_value = io.BytesIO(json.dumps(payload).encode())
        return context

    @staticmethod
    def http_error(code, payload=None, headers=None):
        return urllib.error.HTTPError(
            'https://api.telegram.org/botfixture-token/sendMessage',
            code,'fixture error with secret-like content',headers or {},
            io.BytesIO(json.dumps(payload or {}).encode())
        )

    @patch.object(m.time,'sleep')
    @patch.object(m.urllib.request,'urlopen')
    def test_rate_limit_retries_then_succeeds(self,open_url,sleep):
        open_url.side_effect=[self.http_error(429,{'parameters':{'retry_after':3}}),self.response({'ok':True})]
        m.telegram_send('test')
        self.assertEqual(open_url.call_count,2)
        sleep.assert_called_once_with(4)

    @patch.object(m.time,'sleep')
    @patch.object(m.urllib.request,'urlopen')
    def test_rate_limit_long_wait_deferred(self,open_url,sleep):
        open_url.side_effect=self.http_error(429,{'parameters':{'retry_after':120}})
        with self.assertRaisesRegex(m.TelegramDeliveryError,'HTTP 429'):
            m.telegram_send('test')
        self.assertEqual(open_url.call_count,1)
        sleep.assert_not_called()

    @patch.object(m.time,'sleep')
    @patch.object(m.urllib.request,'urlopen')
    def test_rate_limit_bounded_retries(self,open_url,sleep):
        open_url.side_effect=[self.http_error(429,headers={'Retry-After':'2'}) for _ in range(3)]
        with self.assertRaisesRegex(m.TelegramDeliveryError,'HTTP 429'):
            m.telegram_send('test')
        self.assertEqual(open_url.call_count,3)
        self.assertEqual(sleep.call_count,2)

    @patch.object(m.urllib.request,'urlopen')
    def test_unauthorized_no_token_in_error(self,open_url):
        open_url.side_effect=self.http_error(401,{'description':'fixture-token'})
        with self.assertRaisesRegex(m.TelegramDeliveryError,'HTTP/API 401') as cm:
            m.telegram_send('test')
        self.assertNotIn('fixture-token',str(cm.exception))
        self.assertEqual(open_url.call_count,1)

    @patch.object(m.urllib.request,'urlopen',side_effect=OSError('fixture-token'))
    def test_connection_error_not_retried_immediately(self,open_url):
        with self.assertRaisesRegex(m.TelegramDeliveryError,'connection or response error') as cm:
            m.telegram_send('test')
        self.assertNotIn('fixture-token',str(cm.exception))
        self.assertEqual(open_url.call_count,1)

    @patch.object(m.urllib.request,'urlopen')
    def test_missing_secrets_safe_message(self,open_url):
        with patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'','TELEGRAM_CHAT_ID':''}):
            with self.assertRaisesRegex(m.TelegramDeliveryError,'secrets missing'):
                m.telegram_send('test')
        open_url.assert_not_called()

    @patch.object(m.time,'sleep')
    @patch.object(m,'save_state')
    @patch.object(m,'telegram_send')
    @patch.object(m,'fetch_board',return_value=[job(),job(company='Other Example')])
    def test_spacing_between_messages(self,fetch,send,save,sleep):
        config=copy.deepcopy(CONFIG);config['boards']=config['boards'][:1];config['jobicy_enabled']=False
        state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        self.assertEqual(m.scan(config,state,notify=True,now=NOW),0)
        self.assertEqual(send.call_count,2)
        sleep.assert_any_call(m.TELEGRAM_MESSAGE_DELAY)
        self.assertTrue(all(j['alerted'] for j in state['jobs'].values()))

    @patch.object(m.time,'sleep')
    @patch.object(m,'save_state')
    @patch.object(m,'telegram_send',side_effect=[None,m.TelegramDeliveryError('Telegram HTTP 429')])
    @patch.object(m,'fetch_board',return_value=[job(),job(company='Other Example')])
    def test_partial_delivery_preserves_sent_and_pending(self,fetch,send,save,sleep):
        config=copy.deepcopy(CONFIG);config['boards']=config['boards'][:1];config['jobicy_enabled']=False
        state={'version':1,'jobs':{},'last_jobicy_attempt':''}
        with self.assertRaises(m.TelegramDeliveryError):
            m.scan(config,state,notify=True,now=NOW)
        self.assertEqual(sum(j['alerted'] for j in state['jobs'].values()),1)

if __name__=='__main__':unittest.main()
