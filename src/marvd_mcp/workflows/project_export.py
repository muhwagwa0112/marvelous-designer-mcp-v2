"""Native project copy through common fresh staging and explicit archive verification."""

from pathlib import Path

from ..artifacts.paths import relative_name
from ..presets.export_profiles import ExportError
from .export import ExportRunner


class ProjectBundleRunner:
    def __init__(self, session, *, output_root, filename, required_level='structure'):
        filename = relative_name(filename)
        if Path(filename).suffix.lower() != '.zprj' or required_level not in {
            'presence',
            'structure',
        }:
            raise ExportError('PROJECT_EXPORT_PROFILE_UNQUALIFIED')
        self.session, self.output_root = session, Path(output_root).resolve()
        if self.output_root not in tuple(
            Path(root).resolve() for root in session.bridge.output_roots
        ):
            raise ExportError('PROJECT_EXPORT_ROOT_NOT_APPROVED')
        self.filename, self.required_level = filename, required_level

    def run(self, *, timeout=120):
        with self.session.writer():
            snapshot = self.session.inspect().value
            original = Path(self.session.original_path)
            runner = ExportRunner(
                self.session, output_root=self.output_root, protected_paths=(original,)
            )
            result = runner.run_bundle(
                filename=self.filename,
                format='zprj',
                expected_files=(self.filename,),
                required_level=self.required_level,
                operation_factory=lambda path: self.session.operation(
                    'save_project', {'path': str(path)}
                ),
                metadata={
                    'kind': 'native_project_archive',
                    'source_document_id': snapshot['document_id'],
                    'source_snapshot_scope': snapshot['level'],
                    'project_reopen_verified': False,
                    'embedded_reference_closure_verified': False,
                    'scope': 'native project archive; auxiliary global fabric catalog not captured',
                },
                timeout=timeout,
            )
            native = result.get('native_result')
            if (
                native
                and native.get('api_outcome') == 'success'
                and native.get('postcondition_state') == 'passed'
            ):
                self.session._accept_native_project_path(native)
            return {
                **result,
                'project_reopen_verified': False,
                'embedded_reference_closure_verified': False,
            }
