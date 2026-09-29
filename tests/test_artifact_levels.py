"""Structure availability does not imply reference closure, or erase a measured failure."""

from uuid import uuid4

from marvd_mcp.artifacts.formats import FormatInspection
from marvd_mcp.artifacts.staging import create_staging_dir
from marvd_mcp.artifacts.verification import verify_bundle


def test_unavailable_references_keep_structure_separate(tmp_path):
    area = create_staging_dir(tmp_path, str(uuid4()), profile_digest='a' * 64)
    path = area.path / 'data.bin'
    path.write_bytes(b'synthetic container')

    def parser(p, limits):
        return FormatInspection(
            'passed', reference_state='unavailable', reason_code='OPAQUE_REFERENCES'
        )

    args = dict(format='opaque', expected_files=('data.bin',), inspectors={'opaque': parser})
    structure = verify_bundle(area, [str(path)], required_level='structure', **args)
    assert structure['levels']['structure'] == 'passed'
    assert structure['levels']['dependency_closure'] == 'unavailable'
    assert structure['complete'] is True
    closure = verify_bundle(area, [str(path)], required_level='dependency_closure', **args)
    assert closure['complete'] is False


def test_measured_reference_failure_still_prevents_lower_level_completion(tmp_path):
    area = create_staging_dir(tmp_path, str(uuid4()), profile_digest='a' * 64)
    path = area.path / 'data.bin'
    path.write_bytes(b'synthetic broken reference')

    def parser(p, limits):
        return FormatInspection('passed', reference_state='failed', reason_code='BROKEN_REFERENCE')

    result = verify_bundle(
        area,
        [str(path)],
        format='opaque',
        expected_files=('data.bin',),
        required_level='structure',
        inspectors={'opaque': parser},
    )
    assert result['complete'] is False
    assert result['levels']['dependency_closure'] == 'failed'
