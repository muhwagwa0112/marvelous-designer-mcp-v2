"""Install a current-document cloth cache using reviewed native USD options."""

from copy import deepcopy

from .contracts import runtime_fingerprint
from .shared.codec import digest

# Signed .263 RunAnimationRecording receipt 6f4f3366-fb05-4433-96d3-f12a68b4630c
# and USD export ed99d4a4-1dfc-4ee5-8a8f-2acc8d99ef54. Both meshes changed on
# every frame 0..3 in OpenUSD and independent Blender 4.5.8 imports.
_MEASURED_CONTRACTS = {
    'dc82c540412f7914be8357143fef7daea0adc0c2042acc70d5071e63f0cd0ac3': (
        'e8dcd01fea50fdd08aaebf27129fb1defa811c070ab8e3eedefeddebdc00210f',
        '8dbd70ad7aee3b58416063975b69c1f0e47824e6ff6d22b398f67824508b61f0',
    ),
    # Native recorder bf02a39e-c138-494f-acad-e85c448f48d9 and USD export
    # 428a7a7d-63e7-43f5-9e7c-12a09e8280eb with the corrected transport.
    '4aa2e6b818d9a928f3cc7b06b07cf6800397818744878a99ce830d67c94c3902': (
        '0a0152fd17c68f8f0359df0a2a01d71ce429b7e1d8258c7564797239e139f991',
        '7acb69f17a66558fc985fb03803ca1eefa25bc6b411d0739ecdc30cfdcb7fc46',
    ),
}
_BINDING_IDS = (
    'workflow.qt_animation_state',
    'workflow.checkpoint',
    'api.utility_api.SetStartAnimationFrame',
    'api.utility_api.SetEndAnimationFrame',
    'api.utility_api.MoveAnimationFrame',
    'api.utility_api.RunAnimationRecording',
    'api.utility_api.SetAnimationRecording',
    'api.export_api.ExportUSDW',
)

_FRAME_ROLE_PARAMETERS = {
    'MoveAnimationFrame': ('_frame: double', 'arg0: float'),
    'SetStartAnimationFrame': ('_frame: double', 'arg0: float'),
    'SetEndAnimationFrame': ('_frame: double', 'arg0: float'),
    'SetAnimationRecording': ('_bStart: bool', 'arg0: bool'),
    'RunAnimationRecording': ('_startFrame: double, _endFrame: double', 'arg0: float, arg1: float'),
}


def measured_recording_roles(runtime, bindings):
    """Frame controls exercised by the recorded .263 SDK and post-event measurements."""
    if (
        runtime.get('python_abi') != 'cpython-311'
        or runtime_fingerprint(runtime) not in _MEASURED_CONTRACTS
    ):
        return {}
    contracts = {}
    for name in _FRAME_ROLE_PARAMETERS:
        binding = bindings.get('api.utility_api.' + name, {})
        checksum = digest({k: v for k, v in binding.items() if k != 'contract_sha256'})
        if checksum != binding.get('contract_sha256'):
            return {}
        contracts[name] = checksum
    if digest(contracts) not in {
        'f2733d0bbdebf78748c07d2b81353faa09f7fc0bae1bfe0b56874fa704b63315',
        '851661cf6a68804dcde1473ad8ff185a584fa974e564576b522adc2352bcaa53',
    }:
        return {}
    return {
        'api.utility_api.' + name: (f'{name}({documented}) -> None', f'{name}({observed}) -> None')
        for name, (documented, observed) in _FRAME_ROLE_PARAMETERS.items()
    }


def install_recording_profile(runtime, bindings, profiles, *, measured_only=False):
    measured = _MEASURED_CONTRACTS.get(runtime_fingerprint(runtime))
    if measured_only or runtime.get('md_build') == '2026.1.263.59265':
        base = profiles['export'].get('usd_export', {})
        contracts = {
            key: digest(
                {
                    field: value
                    for field, value in bindings.get(key, {}).items()
                    if field != 'contract_sha256'
                }
            )
            for key in _BINDING_IDS
        }
        observed = (
            digest(contracts),
            digest({key: value for key, value in base.items() if key != 'output_root'}),
        )
        if observed != measured:
            return
    cloth_cache_fields = [
        field
        for option in runtime.get('option_types', [])
        if option.get('name') == 'ImportExportOption'
        for field in option.get('fields', [])
        if field.get('name') == 'bCreateClothCacheAnimation'
        and field.get('default_observed') is True
        and field.get('runtime_type') == 'bool'
    ]
    if 'usd_export' not in profiles['export'] or len(cloth_cache_fields) != 1:
        return
    # A distinct current-document cache profile. The original fixed
    # calibration consumer and its expected geometry stay unchanged.
    cache = deepcopy(profiles['export']['usd_export'])
    cache['profile'].update(
        id='usd_animation_cache',
        animation_scope='cloth_cache',
        expected_files=['current_animation.usd'],
        required_level='dependency_closure',
    )
    cache['profile'].pop('consumer_id', None)
    cache['profile'].pop('consumer_expectation', None)
    cache.pop('consumer', None)
    cache['profile']['options']['bCreateClothCacheAnimation'] = True
    # This profile observes recorded geometry; material exports remain
    # the separate static profiles. Do not ask MD to add a shader graph
    # to the local authored-mesh cache.
    cache['profile']['options']['bExportFabric'] = False
    cache['binding']['option_fields']['ImportExportOption']['bCreateClothCacheAnimation'] = 'bool'

    usd_binding = bindings['api.export_api.ExportUSDW']
    usd_binding['option_fields']['ImportExportOption']['bCreateClothCacheAnimation'] = 'bool'
    usd_binding['contract_sha256'] = digest(
        {key: value for key, value in usd_binding.items() if key != 'contract_sha256'}
    )
    # MD's simulation-data option adds a static SimMesh with CLO cloth
    # properties. Recorded points are controlled independently by the
    # cloth-cache flag; request only those animation meshes here.
    cache['profile']['usd_options'].update(
        m_bExportSimulationData=False,
        m_bAssignAvatar=False,
        m_bAssignGarment=True,
        m_bAssignSceneNProp=False,
    )
    profiles['export']['usd_animation_cache'] = cache
    profiles['animation']['record_current'] = {
        'kind': 'native_current_animation',
        'export_profile_id': 'usd_animation_cache',
    }
    if measured:
        profiles['animation']['record_current']['qualified_fps'] = 30
