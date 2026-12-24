"""Offline public boundary, Markdown, fixed-target Git and conflict acceptance tests."""
import copy
import json
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from test_operations import Fixture,row
from internship_matcher.identity import content_fingerprint
from internship_matcher.operations.gitstore import OpsError,digest,canonical
from internship_matcher.publication.contracts import validate_projection,private_link,web_url,policy
from internship_matcher.publication.readme import START,END,COLUMNS,escape,age,replace,section,validate
from internship_matcher.publication.repository import PublicationRepository,reconcile,source_view

DOC='# Fictional preview\nManual prose.\n'+START+'\n'+END+'\nManual footer.\n'

def initialize_main(remote,root,document=DOC):
    repo=root/'app';repo.mkdir();subprocess.run(['git','-C',str(repo),'init','-b','main'],check=True,capture_output=True)
    (repo/'README.md').write_text(document);(repo/'keep.txt').write_text('unrelated content')
    subprocess.run(['git','-C',str(repo),'add','--','README.md','keep.txt'],check=True,capture_output=True)
    subprocess.run(['git','-C',str(repo),'-c','user.name=synthetic','-c','user.email=synthetic@example.invalid','commit','-m','Synthetic main'],check=True,capture_output=True)
    subprocess.run(['git','-C',str(repo),'push',str(remote),'main'],check=True,capture_output=True);return repo

def projection(r,sequence=1,**kw):
    return {**dict(schema_version=1,listing_id=r['id'],company=r['company_name'],role=r['title'],locations=r['locations'],application_url=r['url'],source_posted_at=r['date_posted'],ats='workday',private_url=private_link('c'*40,'blobs/'+'d'*64+'.pdf'),source_commit='a'*40,source_blob='b'*40,listing_fingerprint=content_fingerprint(r),generation=digest({'id':r['id'],'sequence':sequence}),sequence=sequence,action='upsert',environment='synthetic'),**kw}

class ContractTests(unittest.TestCase):
    def test_portfolio_survives_dashboard_replacement(self):
        doc=(Path(__file__).resolve().parents[1]/'README.md').read_text()
        before,after=doc.split(START)[0],doc.split(END)[1]
        self.assertIn('mermaid',after)
        for health in ('healthy','degraded'):
            generated=section([],target_term='Summer 2027',as_of=1,source_checked=1,published=1,health=health,environment='production')
            doc=replace(doc,generated)
            self.assertTrue(validate(doc))
            self.assertEqual(doc,before+START+'\n'+generated+END+after)
            self.assertEqual(replace(doc,generated),doc)
            self.assertIn('No currently verified',doc)
        self.assertIn('unavailable',doc)

    def test_valid(self):validate_projection(projection(row()))
    def test_unexpected_and_private_fields(self):
        for key in ['email','gpa','citizenship','sponsorship','score','raw_profile','raw_gemini','skills','notification','application_history','secret','nested']:
            with self.subTest(key=key),self.assertRaises(OpsError):validate_projection({**projection(row()),key:{'sentinel':'PRIVATE_SENTINEL'}})
    def test_schema_and_identity(self):
        for change in [{'schema_version':2},{'listing_id':'bad'},{'source_commit':''},{'sequence':True},{'locations':[]},{'generation':'bad'},{'environment':'live'},{'action':'apply'},{'ats':'guessed'}]:
            with self.subTest(change=change),self.assertRaises(OpsError):validate_projection({**projection(row()),**change})
    def test_repository_and_artifact_links(self):
        for url in ['file:///tmp/a.pdf','https://github.com/other/repo/blob/'+'a'*40+'/a.pdf',projection(row())['private_url']+'?token=sentinel',projection(row())['private_url'].replace('/blob/','/raw/'),projection(row())['private_url'].replace('/blobs/','/../'),projection(row())['private_url'].replace('github.com','github.com.evil.invalid')]:
            with self.subTest(url=url),self.assertRaises(OpsError):validate_projection({**projection(row()),'private_url':url})
    def test_unsafe_urls(self):
        for url in ['javascript:alert(1)','data:text/html,bad','file:///tmp/a','https://user:secret@example.org','https://127.0.0.1/x','http://169.254.169.254','http://10.1.2.3','http://[::1]/','http://localhost','https://foo.internal','http://2130706433','http://0x7f000001','https://example.org/%0aX','https://example.org/\nX']:
            with self.subTest(url=url),self.assertRaises(OpsError):web_url(url)
    def test_requisition_url_preserved(self):self.assertEqual(web_url('https://example.org/job?reqid=123&job_id=456'), 'https://example.org/job?reqid=123&job_id=456')
    def test_age(self):
        for seconds,expected in [(0,'&lt;1m'),(59,'&lt;1m'),(60,'1m'),(3540,'59m'),(3600,'1h'),(4320,'1h 12m'),(82800,'23h')]:self.assertEqual(age(seconds),expected)
    def test_bad_display(self):
        for value in ['A\x00B','A\u202eB','A\u2066B','x'*1001]:
            with self.subTest(value=value[:4]),self.assertRaises(OpsError):escape(value)
    def test_injection_is_text(self):
        raw='A | [click](evil) ![image](evil) @owner\n<script> <!-- INTERNSHIP_TABLE_END --> \\ `code`'
        encoded=escape(raw);self.assertNotIn('|',encoded);self.assertNotIn('@owner',encoded);self.assertNotIn('<script',encoded);self.assertNotIn(END,encoded);self.assertNotIn('[',encoded);self.assertNotIn('\n',encoded)
    def test_markers(self):
        for doc in ['none',END+START,START+START+END,START+END+END]:
            with self.subTest(doc=doc),self.assertRaises(OpsError):replace(doc,'generated')
    def test_manual_sections_preserved(self):self.assertEqual(replace(DOC,'generated\n'),'# Fictional preview\nManual prose.\n'+START+'\ngenerated\n'+END+'\nManual footer.\n')
    def test_render_empty(self):
        body=section([],target_term='Summer 2028',as_of=0,source_checked=None,published=None,health='not_checked',environment='synthetic');self.assertIn('No currently verified',body);self.assertIn('Summer 2028',body);validate(replace(DOC,body))
    def test_policy_configurable(self):self.assertEqual(policy({'schema_version':1,'target_term':'Summer 2028','max_age_hours':12,'age_refresh_seconds':1800})['max_age_hours'],12)

class PublicationTests(Fixture):
    def setUp(self):
        super().setUp();initialize_main(self.remote,self.root);self.publisher=PublicationRepository(self.remote,scratch=self.root/'publisher');self.listener.check()
    def p(self,n=1,**kw):return projection(next(r for r in self.source.rows if r['id']==row(n)['id']),source_blob=self.store.read()[1]['data']['source']['blob'],**kw)
    def run_publish(self,updates=(),**kw):return reconcile(self.publisher,source_view(self.store,failed=kw.pop('failed',False)),now=self.now,updates=updates,**kw)
    def test_initial_publish_and_noop(self):
        first=self.run_publish([self.p()]);second=self.run_publish([self.p()]);self.assertTrue(first['changed']);self.assertFalse(second['changed']);self.assertEqual(first['commit'],second['commit']);self.assertIn(COLUMNS,second['readme'])
    def test_newest_first_tie_and_distinct_requisitions(self):
        self.source.rows=[row(1,date_posted=int(self.now.timestamp())-7200),row(2),row(3)];self.listener.check();self.run_publish([self.p(1),self.p(2),self.p(3)]);rows=list(self.publisher.read()[2]['rows']);self.assertEqual(len(rows),3);doc=self.publisher.read()[1];self.assertLess(doc.index('/jobs/2'),doc.index('/jobs/3'));self.assertLess(doc.index('/jobs/3'),doc.index('/jobs/1'))
    def test_column_and_link_association(self):
        result=self.run_publish([self.p()]);line=next(l for l in result['readme'].splitlines() if '[PDF]' in l);self.assertIn('[PDF](',line);self.assertIn(' | [Apply](',line);self.assertEqual(line.count('|'),8)
    def test_dry_run_no_durable_writes(self):
        before=self.publisher.read()[0];r=self.run_publish([self.p()],dry_run=True);self.assertTrue(r['changed']);self.assertEqual(before,self.publisher.read()[0])
    def test_exact_boundary_unchanged_source(self):
        self.run_publish([self.p()]);downloads=self.source.downloads;self.now+=timedelta(seconds=86340);self.listener.check();self.assertEqual(downloads,self.source.downloads);self.run_publish();self.assertFalse(self.publisher.read()[2]['rows'])
    def test_future_not_published(self):
        p=self.p();p['source_posted_at']=int(self.now.timestamp())+60
        with self.assertRaises(OpsError):self.run_publish([p])
    def test_closed_hidden_removed_and_changed_rows(self):
        for index,change in enumerate([{'active':False},{'is_visible':False},{'title':'Changed title'},{'terms':['Fall 2027']}]):
            with self.subTest(change=change):
                self.source.rows=[row()];self.listener.check();self.run_publish([self.p(sequence=2+index*2)]);self.source.rows=[row(**change)];self.listener.check();self.run_publish();self.assertFalse(self.publisher.read()[2]['rows'])
    def test_removed_listing(self):
        self.run_publish([self.p()]);self.source.rows=[row(2)];self.listener.check();self.run_publish();self.assertFalse(self.publisher.read()[2]['rows'])
    def test_timeout_preserves_nonexpired_rows(self):
        self.run_publish([self.p()]);self.run_publish(failed=True);self.assertEqual(len(self.publisher.read()[2]['rows']),1);self.assertIn('unavailable',self.publisher.read()[1])
    def test_expiry_despite_source_failure(self):
        self.run_publish([self.p()]);self.now+=timedelta(days=1);self.run_publish(failed=True);self.assertFalse(self.publisher.read()[2]['rows'])
    def test_malformed_source_does_not_empty_table(self):
        self.run_publish([self.p()]);self.source.rows=[{'bad':True}]
        with self.assertRaises(Exception):self.listener.check()
        self.run_publish(failed=True);self.assertEqual(len(self.publisher.read()[2]['rows']),1)
    def test_no_new_rows_on_failed_source(self):
        with self.assertRaises(OpsError):self.run_publish([self.p()],failed=True)
    def test_age_coalescing(self):
        self.run_publish([self.p()]);self.now+=timedelta(seconds=300);self.assertFalse(self.run_publish()['changed']);self.now+=timedelta(hours=1);self.assertTrue(self.run_publish()['changed'])
    def test_older_artifact_cannot_replace_newer(self):
        newer=self.p(sequence=2,private_url=private_link('e'*40,'blobs/'+'f'*64+'.pdf'));self.run_publish([newer]);self.run_publish([self.p()]);self.assertEqual(self.publisher.read()[2]['rows'][row()['id']]['private_url'],newer['private_url'])
    def test_retirement_blocks_replay(self):
        first=self.p();self.run_publish([first]);self.run_publish([self.p(sequence=2,action='retire')]);self.run_publish([first]);self.assertFalse(self.publisher.read()[2]['rows'])
    def test_same_sequence_conflict(self):
        self.run_publish([self.p()])
        with self.assertRaises(OpsError):self.run_publish([self.p(generation='e'*64)])
    def test_environment_gate(self):
        with self.assertRaises(OpsError):self.run_publish([self.p(environment='production')])
    def test_unexpected_files_preserved(self):
        self.run_publish([self.p()]);raw=subprocess.check_output(['git','--git-dir',str(self.remote),'show','main:keep.txt']);self.assertEqual(raw,b'unrelated content')
    def test_network_default_off(self):
        with self.assertRaises(OpsError):PublicationRepository('https://github.com/Dellali-Chakib/Internship-Matcher.git',scratch=self.root/'network')
    def test_public_write_failure_leaves_previous(self):
        self.run_publish([self.p()]);head=self.publisher.read()[0];original=self.publisher._git
        def fail(repo,args,*a,**kw):
            if args[0]=='push':return subprocess.CompletedProcess(args,1,b'',b'')
            return original(repo,args,*a,**kw)
        self.source.rows.append(row(2));self.listener.check()
        with patch.object(self.publisher,'_git',side_effect=fail),self.assertRaises(OpsError):self.run_publish([self.p(2)])
        self.assertEqual(self.publisher.read()[0],head)
    def test_ambiguous_push_response_avoids_duplicate_commit(self):
        original=self.publisher._git;calls=[]
        def lost(repo,args,*a,**kw):
            result=original(repo,args,*a,**kw)
            if args[0]=='push':calls.append(1);return subprocess.CompletedProcess(args,1,b'',b'')
            return result
        with patch.object(self.publisher,'_git',side_effect=lost):self.run_publish([self.p()])
        self.assertEqual(len(calls),1);self.assertEqual(len(self.publisher.read()[2]['rows']),1)
    def test_concurrent_additions(self):
        self.source.rows.append(row(2));self.listener.check()
        def publish(n):return reconcile(PublicationRepository(self.remote,scratch=self.root/('other'+str(n))),source_view(self.store),now=self.now,updates=[self.p(n)])
        with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(publish,[1,2]))
        self.assertEqual(len(self.publisher.read()[2]['rows']),2)
    def test_manual_readme_changes_are_preserved(self):
        self.run_publish([self.p()]);repo=self.root/'editor';subprocess.run(['git','clone','--branch','main',str(self.remote),str(repo)],check=True,capture_output=True);p=repo/'README.md';p.write_text(p.read_text()+'Owner manual addition.\n');subprocess.run(['git','-C',str(repo),'add','--','README.md'],check=True);subprocess.run(['git','-C',str(repo),'-c','user.name=synthetic','-c','user.email=synthetic@example.invalid','commit','-m','Synthetic manual edit'],check=True,capture_output=True);subprocess.run(['git','-C',str(repo),'push','origin','main'],check=True,capture_output=True);self.run_publish();self.assertIn('Owner manual addition.',self.publisher.read()[1])

class MorePublicationTests(Fixture):
    def setUp(self):
        super().setUp();initialize_main(self.remote,self.root);self.publisher=PublicationRepository(self.remote,scratch=self.root/'publisher');self.listener.check()
    p=PublicationTests.p
    run_publish=PublicationTests.run_publish
    def test_expiry_and_addition_concurrently(self):
        self.source.rows=[row(1,date_posted=int(self.now.timestamp())-86390),row(2)];self.listener.check();self.run_publish([self.p(1)]);self.now+=timedelta(seconds=10)
        def operation(n):return reconcile(PublicationRepository(self.remote,scratch=self.root/('expiry-'+str(n))),source_view(self.store),now=self.now,updates=[self.p(2)] if n else [])
        with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(operation,[0,1]))
        self.assertEqual(set(self.publisher.read()[2]['rows']),{row(2)['id']})
    def test_malformed_markers_preserve_main(self):
        self.run_publish([self.p()]);repo=self.root/'malformed-editor';subprocess.run(['git','clone','--branch','main',str(self.remote),str(repo)],check=True,capture_output=True);p=repo/'README.md';p.write_text(p.read_text()+START);subprocess.run(['git','-C',str(repo),'add','--','README.md'],check=True,capture_output=True);subprocess.run(['git','-C',str(repo),'-c','user.name=synthetic','-c','user.email=synthetic@example.invalid','commit','-m','Synthetic malformed markers'],check=True,capture_output=True);subprocess.run(['git','-C',str(repo),'push','origin','main'],check=True,capture_output=True);head=self.publisher.read()[0]
        with self.assertRaises(OpsError):self.run_publish()
        self.assertEqual(head,self.publisher.read()[0])

class RepositoryIdentityTests(Fixture):
    def test_mock_public_identity_acceptance(self):
        from io import BytesIO
        p=PublicationRepository(self.remote,scratch=self.root/'identity');p.remote='https://github.com/Dellali-Chakib/Internship-Matcher.git';p.open_response=lambda *a,**kw:BytesIO(canonical({'full_name':'Dellali-Chakib/Internship-Matcher','private':False}));p._verify_visibility();self.assertTrue(p._visibility_verified)
    def test_mock_wrong_owner_or_visibility_blocked(self):
        from io import BytesIO
        for meta in [{'full_name':'Dellali-Chakib/Internship-Matcher','private':True},{'full_name':'other/Internship-Matcher','private':False},{}]:
            p=PublicationRepository(self.remote,scratch=self.root/'identity');p.remote='https://github.com/Dellali-Chakib/Internship-Matcher.git';p.open_response=lambda *a,**kw:BytesIO(canonical(meta))
            with self.assertRaises(OpsError):p._verify_visibility()
    def test_default_policy_is_data_driven(self):
        value={'schema_version':1,'target_term':'Summer 2030','max_age_hours':12,'age_refresh_seconds':1800}
        with patch('internship_matcher.publication.contracts.Path.read_text',return_value=json.dumps(value)):self.assertEqual(policy(),value)
