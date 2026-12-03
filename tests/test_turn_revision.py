from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest

from parkrenew.desk import RenewDesk
from parkrenew.fixtures import load_scenario, load_settings, stage_initial
from parkrenew.server import ROOT_ROUTE, Service
from parkrenew.storage import Problem


@contextmanager
def running(desk):
    with Service(('127.0.0.1', 0), desk, 'terminal-operator', {'staff': 'staff-roster-demo'}) as service:
        thread = Thread(target=service.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:' + str(service.server_port)
        finally:
            service.shutdown()
            thread.join(timeout=2)


def ask(site, route, body=None):
    request = Request(site + route, data=json.dumps(body).encode() if body is not None else None,
                      headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=5) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class TurnRevisionHTTP(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = load_scenario()
        self.now = self.data['query']['at']
        self.subject = self.data['query']['subject']
        self.desk = RenewDesk(Path(folder.name) / 'http.sqlite3', load_settings(), lambda: self.now)
        stage_initial(self.desk, self.data)

    def test_amend_route_redirects_followup_over_http(self):
        with running(self.desk) as site:
            self.assertIn(f'POST {ROOT_ROUTE}/amend', ask(site, '/routes')[1]['routes'])
            status, first = ask(site, ROOT_ROUTE,
                                self.data['query'] | {'request_id': 'turn-one', 'district': '北区'})
            self.assertEqual(status, 200)
            status, changed = ask(site, ROOT_ROUTE + '/amend',
                                  {'amend_id': 'fix-1', 'subject': self.subject,
                                   'origin_request': 'turn-one', 'district': '中区',
                                   'expected_revision': 0})
            self.assertEqual(status, 200)
            self.assertEqual(changed['revision'], 1)
            # Idempotent retry over HTTP returns the same correction once.
            status, retry = ask(site, ROOT_ROUTE + '/amend',
                                {'amend_id': 'fix-1', 'subject': self.subject,
                                 'origin_request': 'turn-one', 'district': '中区',
                                 'expected_revision': 0})
            self.assertEqual(status, 200)
            self.assertTrue(retry['duplicate'])
            follow_body = {'request_id': 'turn-two', 'subject': self.subject, 'text': '那个',
                           'from_request': 'turn-one', 'at': self.now, 'amount': 1, 'limit': 4}
            status, follow = ask(site, ROOT_ROUTE, follow_body)
            self.assertEqual(status, 200)
            self.assertEqual(follow['conversation']['district'], '中区')
            self.assertEqual(follow['conversation']['district_source'], 'amendment')


if __name__ == '__main__':
    unittest.main()


class TurnRevisionCase(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'turns.sqlite3'
        self.actor = 'reader'
        self.data = load_scenario()
        self.now = self.data['query']['at']
        self.desk = RenewDesk(self.path, load_settings(), lambda: self.now)
        stage_initial(self.desk, self.data)
        self.subject = self.data['query']['subject']

    def assert_all_in_district(self, receipt, district):
        self.assertTrue(receipt['renewal_entry'])
        self.assertTrue(all(line['district'] == district for line in receipt['renewal_entry']))

    def base_query(self, request_id, **extra):
        return self.data['query'] | {'request_id': request_id, 'subject': self.subject} | extra

    def followup(self, request_id, origin, **extra):
        # A follow-up that only references the prior turn sends no filters of its own.
        body = {'request_id': request_id, 'subject': self.subject, 'text': '那个',
                'from_request': origin, 'at': self.now, 'amount': 1, 'limit': 4}
        return body | extra

    def amend(self, amend_id, origin, district, expected_revision=0, at=None):
        body = {'amend_id': amend_id, 'subject': self.subject, 'origin_request': origin,
                'district': district, 'expected_revision': expected_revision}
        if at is not None:
            body['at'] = at
        return self.desk.amend(body, self.actor)

    def test_continuation_inherits_district_and_shift_hours(self):
        north = self.base_query('turn-one', district='北区')
        first = self.desk.search(north, self.actor)
        self.assertEqual(first['conversation']['district'], '北区')
        self.assertEqual(first['conversation']['district_source'], 'current')
        follow = self.desk.search(self.followup('turn-two', 'turn-one'), self.actor)
        # No explicit district this turn, but the prior turn's filters carry forward.
        self.assertEqual(follow['conversation']['district'], '北区')
        self.assertEqual(follow['conversation']['district_source'], 'prior_turn')
        self.assertEqual(follow['conversation']['shift_hours'], 6.0)
        self.assertEqual(follow['conversation']['shift_hours_source'], 'prior_turn')
        self.assert_all_in_district(follow, '北区')

    def test_amendment_redirects_later_followup_away_from_disavowed_district(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        changed = self.amend('fix-1', 'turn-one', '中区')
        self.assertEqual(changed['revision'], 1)
        self.assertFalse(changed['duplicate'])
        follow = self.desk.search(self.followup('turn-two', 'turn-one'), self.actor)
        # The old receipt must not drag the follow-up back to the disavowed 北区.
        self.assertEqual(follow['conversation']['district'], '中区')
        self.assertEqual(follow['conversation']['district_source'], 'amendment')
        self.assertEqual(follow['conversation']['revision'], 1)
        self.assert_all_in_district(follow, '中区')
        # The naming/lexical context still rides along from the previous turn (per-character tokens).
        self.assertIn('续', follow['context_terms'])
        self.assertIn('租', follow['context_terms'])

    def test_explicit_followup_district_overrides_even_when_it_matches_old_one(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        self.amend('fix-1', 'turn-one', '中区')
        # This follow-up itself reports a district — even the old one — and must be honoured.
        follow = self.desk.search(self.followup('turn-two', 'turn-one', district='北区'), self.actor)
        self.assertEqual(follow['conversation']['district'], '北区')
        self.assertEqual(follow['conversation']['district_source'], 'current')
        self.assert_all_in_district(follow, '北区')

    def test_inherited_shift_hours_are_rejudged_against_new_district(self):
        self.desk.search(self.base_query('turn-one', district='北区', shift_hours=7.0), self.actor)
        # 中区 only offers 6.0 share hours; the carried 7.0 demand must be re-evaluated there.
        self.amend('fix-1', 'turn-one', '中区')
        follow = self.desk.search(self.followup('turn-two', 'turn-one'), self.actor)
        self.assertEqual(follow['conversation']['district'], '中区')
        self.assertEqual(follow['conversation']['shift_hours'], 7.0)
        self.assertEqual(follow['renewal_entry'], [])
        self.assertIn('shared_hours_mismatch', follow['rejected'])

    def test_second_correction_cannot_be_rolled_back_by_an_old_order(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        self.amend('fix-1', 'turn-one', '中区')
        again = self.amend('fix-2', 'turn-one', '东区', expected_revision=1)
        self.assertEqual(again['revision'], 2)
        self.assertEqual(again['district'], '东区')
        follow = self.desk.search(self.followup('turn-two', 'turn-one'), self.actor)
        self.assertEqual(follow['conversation']['district'], '东区')
        self.assertEqual(follow['conversation']['revision'], 2)
        # Replaying the first correction after the head moved does not change the district back.
        replay = self.amend('fix-1', 'turn-one', '中区')
        self.assertTrue(replay['duplicate'])
        self.assertEqual(replay['revision'], 1)
        later = self.desk.search(self.followup('turn-three', 'turn-two'), self.actor)
        self.assertEqual(later['conversation']['district'], '东区')
        self.assertEqual(later['conversation']['revision'], 2)

    def test_same_amendment_retry_applies_once_and_rejects_mutation(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        first = self.amend('fix-1', 'turn-one', '中区')
        second = self.amend('fix-1', 'turn-one', '中区')
        self.assertTrue(second['duplicate'])
        self.assertEqual({k: v for k, v in second.items() if k != 'duplicate'},
                         {k: v for k, v in first.items() if k != 'duplicate'})
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM turn_revisions').fetchone()[0], 1)
        with self.assertRaises(Problem) as conflict:
            self.desk.amend({'amend_id': 'fix-1', 'subject': self.subject,
                             'origin_request': 'turn-one', 'district': '东区',
                             'expected_revision': 0}, self.actor)
        self.assertEqual(conflict.exception.code, 'action_conflict')

    def test_stale_expected_revision_loses_the_concurrent_race(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        self.amend('fix-1', 'turn-one', '中区')
        with self.assertRaises(Problem) as stale:
            self.amend('fix-2', 'turn-one', '东区', expected_revision=0)
        self.assertEqual(stale.exception.code, 'stale_conversation_revision')

    def test_noop_correction_is_rejected(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        with self.assertRaises(Problem) as noop:
            self.amend('fix-1', 'turn-one', '北区')
        self.assertEqual(noop.exception.code, 'amendment_without_change')

    def test_amendment_requires_own_receipt_and_matching_subject(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        with self.assertRaises(Problem) as missing:
            self.amend('fix-1', 'never-existed', '中区')
        self.assertEqual(missing.exception.code, 'receipt_missing')
        with self.assertRaises(Problem) as foreign:
            self.desk.amend({'amend_id': 'fix-2', 'subject': 'other-subject',
                             'origin_request': 'turn-one', 'district': '中区',
                             'expected_revision': 0}, self.actor)
        self.assertEqual(foreign.exception.code, 'invalid_conversation')

    def test_correction_effective_after_query_time_does_not_rewrite_history(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)
        self.now += 50
        future = self.now
        self.amend('fix-1', 'turn-one', '中区', at=future)
        earlier = self.desk.search(
            self.followup('turn-two', 'turn-one', at=future - 40), self.actor)
        self.assertEqual(earlier['conversation']['district'], '北区')
        self.now += 1
        after = self.desk.search(
            self.followup('turn-three', 'turn-two', at=future + 1), self.actor)
        self.assertEqual(after['conversation']['district'], '中区')
        self.assertEqual(after['conversation']['revision'], 1)

    def test_concurrent_amendment_and_followup_serialize_through_one_revision(self):
        self.desk.search(self.base_query('turn-one', district='北区'), self.actor)

        def amend():
            return self.desk.amend({'amend_id': 'fix-race', 'subject': self.subject,
                                    'origin_request': 'turn-one', 'district': '中区',
                                    'expected_revision': 0}, self.actor)

        def follow():
            return self.desk.search(self.followup('turn-two', 'turn-one'), self.actor)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda work: work(), [amend, follow]))
        amendment = next(item for item in results if 'revision' in item)
        receipt = next(item for item in results if 'conversation' in item)
        self.assertEqual(amendment['revision'], 1)
        # Whichever order the two landed, the follow-up is consistent with the committed head.
        if receipt['conversation']['revision'] == 1:
            self.assertEqual(receipt['conversation']['district'], '中区')
        else:
            self.assertEqual(receipt['conversation']['district'], '北区')
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM turn_revisions').fetchone()[0], 1)
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM receipts').fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
