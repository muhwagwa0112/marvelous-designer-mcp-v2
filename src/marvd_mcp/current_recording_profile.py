"""Install a current-document cloth cache using reviewed native USD options."""

from copy import deepcopy

from .contracts import runtime_fingerprint
from .shared.codec import digest

# Signed .263 RunAnimationRecording receipt 6f4f3366-fb05-4433-96d3-f12a68b4630c
# and USD export ed99d4a4-1dfc-4ee5-8a8f-2acc8d99ef54. Both meshes changed on
# every frame 0..3 in OpenUSD and independent Blender 4.5.8 imports.
_MEASURED_RUNTIME = 'dc82c540412f7914be8357143fef7daea0adc0c2042acc70d5071e63f0cd0ac3'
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


def install_recording_profile(runtime, bindings, profiles, *, measured_only=False):
    measured = runtime_fingerprint(runtime) == _MEASURED_RUNTIME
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
        if not (
            measured
            and digest(contracts)
            == 'e8dcd01fea50fdd08aaebf27129fb1defa811c070ab8e3eedefeddebdc00210f'
            and digest({key: value for key, value in base.items() if key != 'output_root'})
            == '8dbd70ad7aee3b58416063975b69c1f0e47824e6ff6d22b398f67824508b61f0'
        ):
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
