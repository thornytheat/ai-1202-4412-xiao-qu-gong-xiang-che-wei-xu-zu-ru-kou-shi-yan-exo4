from dataclasses import asdict, dataclass
from hashlib import blake2b
import json

from ..storage import Problem, as_object, key, many, whole


@dataclass(frozen=True)
class Trial:
    name: str
    layer: str
    priority: int
    salt: str
    apply_from: int
    apply_until: int
    treatment: int
    limit: int
    horizon: int
    minimum: int
    max_failure: int
    ownership_class: str | None
    paused: bool

    @classmethod
    def parse(cls, raw):
        lease_record_form = as_object(raw, 'experiment')
        opts = {
            'priority': (0, 80), 'opens': (0, 9_007_199_254_740_991),
            'closes': (0, 9_007_199_254_740_991), 'treatment': (1, 9999), 'limit': (1, 10000),
            'horizon': (1, 604800), 'minimum': (10, 100000), 'max_failure': (1, 100),
        }
        parts = {label: whole(lease_record_form.get(label), label, lo, hi) for label, (lo, hi) in opts.items()}
        if parts['closes'] <= parts['opens']:
            raise Problem('invalid_trial_window', 'experiment closes must be later than opens')
        paused = lease_record_form.get('paused', False)
        if type(paused) is not bool:
            raise Problem('invalid_pause_flag', 'paused must be true or false')
        category = key(lease_record_form['category'], 'category') if 'category' in lease_record_form else None
        return cls(key(lease_record_form.get('name'), 'name'), key(lease_record_form.get('layer'), 'layer'),
                   parts['priority'], key(lease_record_form.get('salt'), 'salt'), parts['opens'], parts['closes'],
                   parts['treatment'], parts['limit'], parts['horizon'], parts['minimum'],
                   parts['max_failure'], category, paused)


def partition(layer, salt, steward, subject, separator):
    encoded = json.dumps([layer, salt, steward, subject, separator], ensure_ascii=False).encode('utf-8')
    return int.from_bytes(blake2b(encoded, digest_size=8).digest(), 'big') % 10_000


def srm(control, treatment, shared_hours_target):
    total = control + treatment
    target_b = total * shared_hours_target / 10_000
    target_a = total - target_b
    if min(target_a, target_b) < 5:
        return 0.0
    return (control - target_a)**2 / target_a + (treatment - target_b)**2 / target_b


class Experiments:
    def update(self, permit_book_transaction, lease_record_form):
        permit_book_rows = [Trial.parse(permit_book_row) for permit_book_row in many(lease_record_form.get('trials'), 'trials', 100)]
        names = {lease_window_value.name for lease_window_value in permit_book_rows}
        if len(names) != len(permit_book_rows):
            raise Problem('duplicate_trial', 'trial names must be unique')
        groups = {lease_window_value.layer for lease_window_value in permit_book_rows}
        if len(groups) > 1:
            raise Problem('multiple_layers', 'configure one mutually exclusive lane for this entry')
        block_records = sorted(permit_book_rows, key=lambda trial: (-trial.priority, trial.name))
        permit_book_version = permit_book_transaction.append('experiments', lease_record_form.get('expected_generation'), lease_record_form.get('effective_at'),
                            [asdict(lease_window_value) for lease_window_value in block_records])
        return {'edition': permit_book_version.marker, 'configured': sorted(names)}

    def assignment(self, permit_book_transaction, renewal_case, renewal_case_demand, at, now):
        state = permit_book_transaction.edition('experiments', at=now)
        routes = tuple(Trial(**permit_book_row) for permit_book_row in state.value or ())
        category = renewal_case_demand.ownership_class
        active = [trial for trial in routes if trial.apply_from <= now < trial.apply_until and not trial.paused
                  and (trial.ownership_class is None or trial.ownership_class == category)]
        if not active or at < state.starts:
            return {'variant': 'control', 'reason': 'not_in_live_experiment'}
        winner = active[0]
        asked = renewal_case.get('experiment')
        if asked and asked != winner.name:
            return {'name': winner.name, 'variant': 'control', 'reason': 'other_trial_owns_lane'}
        subject = renewal_case['subject']
        stable_id = json.dumps([renewal_case_demand.actor, subject], ensure_ascii=False)
        choice = partition(winner.layer, winner.salt, renewal_case_demand.actor, subject, 'variant')
        eligibility = partition(winner.layer, winner.salt, renewal_case_demand.actor, subject, 'admission')
        stats = self.health(permit_book_transaction, winner, state.generation, now)
        if stats['stop']:
            return {'name': winner.name, 'variant': 'control', 'reason': 'circuit_open', 'diagnostics': stats}
        if eligibility >= winner.limit:
            return {'name': winner.name, 'variant': 'control', 'reason': 'traffic_holdout'}
        permit_book_previous = permit_book_transaction.sql.execute('''SELECT * FROM exposures WHERE layer=? AND subject=? AND edition=?''',
                                  (winner.layer, stable_id, state.generation)).fetchone()
        if permit_book_previous and permit_book_previous['name'] != winner.name:
            return {'name': permit_book_previous['name'], 'variant': 'control', 'reason': 'other_trial_owns_subject'}
        branch = ('treatment' if choice < winner.treatment else 'control') if not permit_book_previous else permit_book_previous['variant']
        return {'name': winner.name, 'variant': branch, 'reason': 'assigned', 'bucket': choice,
                'layer': winner.layer, 'subject': stable_id, 'generation': state.generation, 'share': winner.treatment}

    def log_display(self, permit_book_transaction, control, delivered, now):
        if control.get('reason') != 'assigned' or delivered.get('reason') != 'assigned':
            return
        if delivered['variant'] != control['variant']:
            return
        permit_book_transaction.sql.execute('INSERT OR IGNORE INTO exposures VALUES (?,?,?,?,?,?,?,?)',
                       (control['layer'], control['subject'], control['name'], control['variant'],
                        control['bucket'], control['generation'], control['share'], now))

    def health(self, permit_book_transaction, trial, generation, now):
        since = max(0, now - trial.horizon)
        counts = dict(permit_book_transaction.sql.execute('''SELECT variant,count(*) FROM exposures
            WHERE layer=? AND name=? AND edition=? AND happened>? AND happened<=? GROUP BY variant''',
            (trial.layer, trial.name, generation, since, now)))
        frozen = (counts.get('control', 0), counts.get('treatment', 0))
        statistic = srm(*frozen, trial.treatment)
        failed_subjects = permit_book_transaction.sql.execute("""SELECT count(*) FROM exposures e
            WHERE e.layer=? AND e.name=? AND e.edition=? AND e.variant='treatment'
                AND e.happened>? AND e.happened<=? AND EXISTS (
                SELECT 1 FROM actions a JOIN receipts r ON a.request_id=r.request_id AND a.principal=r.principal
                WHERE a.happened>? AND a.happened<=? AND a.happened>=e.happened AND a.kind='route_failed'
                AND json_extract(a.extra,'$.variant')='treatment'
                AND json_extract(a.extra,'$.experiment')=e.name
                AND json_extract(r.result,'$.binding.live_editions.experiments.generation')=e.edition
                AND json_extract(e.subject,'$[0]')=a.principal
                AND json_extract(e.subject,'$[1]')=json_extract(a.extra,'$.subject'))""",
                                        (trial.layer,trial.name,generation,since,now,since,now)).fetchone()[0]
        failures = failed_subjects
        failure_pct = (100 * failures / frozen[1]) if frozen[1] else 0
        sufficient = sum(frozen) >= trial.minimum
        return {'counts': {'control': frozen[0], 'treatment': frozen[1]}, 'chi_square': round(statistic, 6),
                'failure_pct': round(failure_pct, 6),
                'stop': sufficient and (statistic >= 6.635 or failure_pct >= trial.max_failure)}
