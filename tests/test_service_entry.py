from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest

from parkrenew.desk import RenewDesk
from parkrenew.fixtures import follow_changes, load_scenario, load_settings, stage_initial
from parkrenew.server import ROOT_ROUTE, Service


@contextmanager
def running(desk):
    with Service(('127.0.0.1', 0), desk, 'terminal-operator', {'staff':'staff-roster-demo'}) as service:
        thread = Thread(target=service.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:' + str(service.server_port)
        finally:
            service.shutdown()
            thread.join(timeout=2)


def ask(site, route, body=None, token=None):
    headers = {'Content-Type':'application/json'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    request = Request(site+route, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=5) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class TestBusinessEntry(unittest.TestCase):
    def setUp(self):
        self.sample = load_scenario()
        self.modified = load_scenario(True)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = self.sample['query']['at']
        self.desk = RenewDesk(Path(temp.name)/'live.sqlite3', load_settings(), lambda: self.now)
        self.assertTrue(stage_initial(self.desk, self.sample))

    def test_http_normal_and_dirty_version_lifecycle(self):
        with running(self.desk) as site:
            self.assertEqual(ask(site,'/healthz')[1]['status'],'ok')
            self.assertIn(f'POST {ROOT_ROUTE}',ask(site,'/routes')[1]['routes'])
            status, ordinary = ask(site, ROOT_ROUTE, self.sample['query'])
            self.assertEqual(status,200)
            self.assertEqual(ordinary['outcome'],'routed')
            self.assertGreater(len(ordinary['renewal_entry']),0)
            self.assertEqual(ask(site,'/api/admin/editions')[0],401)
            self.assertEqual(ask(site,'/api/admin/editions',token='terminal-operator')[0],200)
            report = follow_changes(self.desk, self.modified)
            self.assertGreaterEqual(sum(len(report[role]['rejected']) for role in ('feed','observations','lexicon')), 7)
            self.now = self.modified['query']['at']
            modified_status, modified = ask(site, ROOT_ROUTE, self.modified['query'])
            self.assertEqual(modified_status,200)
            self.assertEqual(modified['binding']['query_editions']['catalog']['generation'],2)
            self.assertNotEqual(ordinary['binding']['retrieval_key'], modified['binding']['retrieval_key'])
            self.assertEqual(ask(site, ROOT_ROUTE+'/receipt?request_id=first-look')[0],409)
            self.assertEqual(ask(site, ROOT_ROUTE+'/receipt?request_id=after-feed')[1],modified)

    def test_cli_walkthrough_runs_the_same_path(self):
        command = [sys.executable,'-m','parkrenew','demo','--dirty']
        env = os.environ | {'PYTHONPATH': str(Path(__file__).resolve().parents[1]/'src')}
        proc = subprocess.run(command, capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data['initial']['outcome'],'routed')
        self.assertEqual(data['current']['binding']['query_editions']['observations']['generation'], 2)

    def test_simultaneous_retries_return_a_single_receipt(self):
        with running(self.desk) as site, ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(lambda work: ask(site, ROOT_ROUTE,self.sample['query']), range(3)))
        self.assertEqual(replies[0],replies[-1])
        self.assertTrue(all(status == 200 for status, _ in replies))
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM receipts').fetchone()[0],1)

    def test_rollback_must_not_resurrect_suspended_result(self):
        # TRAP-35
        follow_changes(self.desk, self.modified)
        self.now = self.modified['query']['at'] + 1
        self.desk.manage('restore', {'target_generation':1,'expected_generation':2,'effective_at': self.now})
        suspend = [{'kind':'suspend','selector':'category','subject':item['category'],
                    'opens':self.now,'closes':self.now+100,'reason':'site_suspended'}
                   for item in self.sample['catalog']['changes']]
        self.desk.manage('restrictions', {'expected_generation':2,'effective_at':self.now,'rules':suspend})
        result = self.desk.search(self.modified['query'] | {'request_id':'after-restore','at':self.now},'reader')
        self.assertEqual(result['binding']['query_editions']['catalog']['generation'],3)
        self.assertEqual(result['retrieval']['fallback'],'all_candidates_filtered')
        self.assertEqual(result['renewal_entry'],[])


from parkrenew.renewal_trials.trials import Experiments, partition, srm
from parkrenew.permit_scope.contracts import PermitScopeDemand


class TestLiveAllocation(unittest.TestCase):
    def setUp(self):
        store = TemporaryDirectory()
        self.addCleanup(store.cleanup)
        sample = load_scenario()
        self.version = sample['experiment']
        self.rule = self.version['trials'][0]
        self.clock = sample['query']['at']
        self.engine = RenewDesk(Path(store.name)/'trials.sqlite3',load_settings(),lambda:self.clock)
        stage_initial(self.engine,sample)
        self.query = sample['query']

    def test_overlapping_experiment_never_creates_second_exposure(self):
        hostile = self.query | {'request_id':'sibling','experiment':'secondary-entry'}
        only = self.engine.search(hostile,'reader')
        self.assertEqual(only['details']['routing']['reason'],'other_trial_owns_lane')
        self.assertEqual(only['details']['routing']['variant'],'control')
        initial = self.engine.search(self.query,'reader')
        again = self.engine.search(self.query | {'request_id':'sticky'},'reader')
        self.assertEqual(initial['details']['routing'],again['details']['routing'])
        with self.engine.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT count(*) FROM exposures').fetchone()[0],1)

    def test_traffic_mismatch_opens_the_breaker(self):
        self.assertEqual(srm(25,25,5000),0)
        self.assertAlmostEqual(srm(30,0,5000),30)
        with self.engine.ledger.transaction(writing=True) as tx:
            layer, name = self.rule['layer'], self.rule['name']
            rows = [(layer,f'bucket-{i}',name,'control',i,1,5000,self.clock-10) for i in range(30)]
            tx.sql.executemany('INSERT INTO exposures VALUES (?,?,?,?,?,?,?,?)',rows)
        result = self.engine.search(self.query,'reader')['details']['routing']
        self.assertEqual(result['reason'],'circuit_open')
        self.assertEqual(result['variant'],'control')
        self.assertEqual(result['diagnostics']['counts'],{'control':30,'treatment':0})

    def test_attributed_failure_can_trip_even_with_balanced_traffic(self):
        layer, name, salt = (self.rule[field] for field in ('layer','name','salt'))
        inputs = [f'case-{n}' for n in range(400)]
        groups = {group:[subject for subject in inputs if (partition(layer,salt,'reader',subject,'variant')<5000) == group][:16]
                  for group in (False,True)}
        for i,(control,treatment) in enumerate(zip(groups[False],groups[True])):
            for subject in (control,treatment):
                self.engine.search(self.query | {'request_id':subject,'subject':subject},'reader')
        for subject in groups[True][:5]:
            receipt = self.engine.receipt('reader',subject)
            self.assertEqual(receipt['details']['routing']['variant'],'treatment')
            self.engine.feedback('reader',{'kind':'route_failed','request_id':subject,'action_id':'fail-'+subject,
                                           'item_id':receipt['renewal_entry'][0]['identifier']})
        probe = self.engine.search(self.query | {'request_id':'new-assignment','subject':'external'},'reader')
        self.assertEqual(probe['details']['routing']['reason'],'circuit_open')
        self.assertEqual(probe['details']['routing']['diagnostics']['chi_square'],0)
        self.assertGreater(probe['details']['routing']['diagnostics']['failure_pct'],20)
