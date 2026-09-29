"""Two R1 geometry cases using signed originals and independent rectangle dimensions.

Synthetic calibrated process identity is installed before harness construction;
this is not observation of a real calibrated executable or native qualification.
"""

from copy import deepcopy

import pytest
import test_ipc_v4
from test_full_completion_fixture_resume import prepared_save
from test_ipc_v4 import SECRET, scripted_result
from test_md2026_geometry import responses

from marvd_mcp.geometry_probe import CALIBRATED_EXECUTABLE
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.shared.codec import NativeCodec, loads
from marvd_mcp.shared.command_v4 import parse_command
from marvd_mcp.shared.protocol import InstanceIdentity
from marvd_mcp.workflows.fixture_stage_evidence import StageEvidence


@pytest.fixture
def geometry_case(tmp_path, monkeypatch):
    def identity_at_creation(pid, created, executable, nonce):
        return InstanceIdentity(pid, created, CALIBRATED_EXECUTABLE, nonce)

    # Patch only the fixture's construction port, before any queues or receipts.
    with monkeypatch.context() as construction:
        construction.setattr(test_ipc_v4, 'InstanceIdentity', identity_at_creation)
        case = prepared_save(tmp_path)

    runtime = {
        'md_build': '2026.1.149.58486',
        'python_abi': 'cpython-311',
        'plugin_hash': 'b' * 64,
        'option_types': [],
        'modules': {
            'pattern_api': {
                'functions': [
                    {
                        'name': 'GetPatternLineInfo',
                        'signatures': ['GetPatternLineInfo(arg0: int) -> str'],
                    },
                    {
                        'name': 'GetLineLength',
                        'signatures': [
                            'GetLineLength(*args, **kwargs)',
                            '1. GetLineLength(arg0: int, arg1: int) -> float',
                            '2. GetLineLength(arg0: int, arg1: int, arg2: int) -> float',
                        ],
                    },
                ]
            }
        },
    }
    input_raw, line_raw = responses()
    entered = []

    def sdk(request_id, budget):
        with case.h.port.claim(request_id) as claimed:
            parsed = parse_command(
                loads(bytes(case.h.execution.command(request_id)['raw_bytes'])),
                SECRET,
                authority_root=case.h.authority,
                instance=case.h.identity,
            )
            op = parsed.request_view['operation']
            entered.append(op['capability_id'])
            if op['capability_id'] == 'workflow.runtime_manifest':
                value = runtime
            else:
                assert op['args'] == [1]
                assert op['function'] in {'GetPatternInputInformation', 'GetPatternLineInfo'}
                value = {
                    'native_return': input_raw
                    if op['function'] == 'GetPatternInputInformation'
                    else line_raw
                }
            case.h.port.write_receipt(
                claimed,
                {
                    **scripted_result(request_id),
                    'effect_state': 'none',
                    'postcondition_state': 'not_applicable',
                    'result': NativeCodec().encode(deepcopy(value)),
                },
            )

    case.h.client.trigger = sdk
    manifest = case.session.call(NativeSession.operation('runtime_manifest'))
    geometry = []
    for function in (
        'GetPatternInputInformation',
        'GetPatternLineInfo',
        'GetPatternInputInformation',
    ):
        geometry.append(
            case.session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.pattern_api.' + function,
                    'module': 'pattern_api',
                    'function': function,
                    'workflow': None,
                    'args': [1],
                    'kwargs': {},
                }
            )
        )
    originals = [manifest, *geometry]
    owner = {
        'document_id': case.session.document_id,
        'document_generation': case.session.document_generation,
        'instance': case.h.identity.to_dict(),
        'native_receipts': [case.stages._authenticate(row)[0] for row in originals],
    }
    # Known rectangle in responses(): x=200..210, y=0..20. Expected values
    # are authored independently, not obtained from the geometry/unit validators.
    pattern = {
        'index': 1,
        'name': 'Back',
        'dimensions': {
            'width_mm': 10.0,
            'height_mm': 20.0,
            'area_mm2': 200.0,
            'vertices_mm': [
                [200.0, 0.0],
                [210.0, 0.0],
                [210.0, 0.0],
                [210.0, 20.0],
                [210.0, 20.0],
                [200.0, 20.0],
                [200.0, 20.0],
                [200.0, 0.0],
            ],
            'unit_binding': {
                'unit': 'mm',
                'meters_per_native_unit': 0.001,
                'evidence_id': 'md2026-pattern-length-mm-ui-cm-20260922',
                'evidence_path': (
                    'artifacts/host-fixtures/ui-unit-calibration/length-calibration.json'
                ),
                'scope': 'pattern linear-vertex coordinates and outer edge length',
                'display_settings_observed': ['mm', 'cm'],
                'native_3d_basis_verified': False,
            },
            'native_receipts': geometry,
        },
    }
    after = next(
        e['seq'] for e in case.h.execution.events(case.saved['request_id']) if e['kind'] == 'issued'
    )
    return case, pattern, owner, after, entered


def test_signed_rectangle_geometry_verifies_with_original_runtime(geometry_case):
    case, pattern, owner, after, entered = geometry_case
    before = deepcopy(pattern)
    expected_calls = [
        'workflow.runtime_manifest',
        'api.pattern_api.GetPatternInputInformation',
        'api.pattern_api.GetPatternLineInfo',
        'api.pattern_api.GetPatternInputInformation',
    ]
    assert entered == expected_calls
    StageEvidence(case.stages).geometry(pattern, owner, after=after)
    assert pattern == before
    assert entered == expected_calls


def test_width_only_projection_tamper_rejected_against_same_native_originals(geometry_case):
    case, pattern, owner, after, entered = geometry_case
    StageEvidence(case.stages).geometry(pattern, owner, after=after)
    original_receipts = {
        pin['request_id']: deepcopy(case.h.execution.receipt(pin['request_id']))
        for pin in owner['native_receipts']
    }
    altered = deepcopy(pattern)
    altered['dimensions']['width_mm'] = 11.0
    calls = list(entered)
    with pytest.raises(ValueError, match='STAGE_GEOMETRY_PROJECTION_CHANGED'):
        StageEvidence(case.stages).geometry(altered, owner, after=after)
    assert entered == calls
    assert {rid: case.h.execution.receipt(rid) for rid in original_receipts} == original_receipts
