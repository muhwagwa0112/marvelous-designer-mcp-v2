"""Guarded native arrangement-point selection, independent of fit verification."""

from .fabric_checkpoint import returned
from .shared.arrangement import arrangement_catalog
from .shared.codec import digest
from .simulation_inspection import simulation_observation_bindings


def arrangement_binding(runtime, *, profile_id):
    # The arrangement setter's same-call postcondition was measured on this build.
    if runtime.get('md_build') not in {'2026.1.149.58486', '2026.1.263.59265'}:
        raise ValueError('ARRANGEMENT_SET_RUNTIME_UNQUALIFIED')
    reads = simulation_observation_bindings(runtime, profile_id=profile_id)
    signature = 'SetArrangement(arg0: int, arg1: int) -> None'
    entries = [
        row
        for row in runtime['modules']['pattern_api']['functions']
        if row['name'] == 'SetArrangement'
    ]
    if len(entries) != 1 or entries[0].get('signatures') != [signature]:
        raise ValueError('ARRANGEMENT_SET_SIGNATURE_CHANGED')
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'pattern_api',
        'function': 'SetArrangement',
        'workflow': None,
        'signature': signature,
        'effects': ['scene_read', 'scene_write'],
        'return_rule': 'VoidReadback',
        'paths': [],
        'preconditions': ['target_resolved', 'arrangement_point_observed'],
        'required_postconditions': ['arrangement_selection_observed'],
        'runtime_fingerprint': reads['api.pattern_api.GetArrangementList']['runtime_fingerprint'],
        'validators': [
            {'argument': name, 'minimum': 0, 'maximum': 16383} for name in ('arg0', 'arg1')
        ],
        'source': 'https://developer.marvelousdesigner.com/list.html',
        'scope': 'selected native arrangement name; no world-position, collision or fit guarantee',
    }
    binding['contract_sha256'] = digest(binding)
    return binding


def arrangement_guard(session, pattern, snapshot, point_index):
    def read(function, args):
        return returned(
            session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.pattern_api.' + function,
                    'module': 'pattern_api',
                    'function': function,
                    'workflow': None,
                    'args': args,
                    'kwargs': {},
                },
                observed_preconditions=('scene_observed',),
            )
        )

    catalog = read('GetArrangementList', [])
    rows = arrangement_catalog(catalog)
    if type(point_index) is not int or point_index not in rows:
        raise ValueError('ARRANGEMENT_POINT_UNOBSERVED')
    before = read('GetArrangementOfPattern', [pattern['index']])
    return {
        **session.target_guard(pattern, snapshot),
        'arrangement': {
            'index': point_index,
            'name': rows[point_index]['ArrangementName'],
            'catalog_sha256': digest(catalog),
            'pattern_before_sha256': digest(before),
        },
    }
