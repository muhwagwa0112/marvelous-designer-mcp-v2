"""Trusted session adapter for observed USD cache files, not recording-state inference."""

from pathlib import Path

from ..artifacts.paths import checked_path
from ..artifacts.usd_cache import read_usd_cache
from ..shared.protocol import strict_uuid
from .animation import CacheObservation


class UsdExportCacheReader:
    def __init__(self, session, *, mesh_paths):
        if (
            type(mesh_paths) not in (tuple, list)
            or not mesh_paths
            or any(type(p) is not str for p in mesh_paths)
        ):
            raise ValueError('USD_CACHE_MESH_SCOPE_REQUIRED')
        self.session, self.mesh_paths = session, tuple(mesh_paths)

    def __call__(self, path, recording_id, stop_request_id):
        strict_uuid(recording_id)
        strict_uuid(stop_request_id)
        source = checked_path(
            Path(path), tuple(Path(root).resolve() for root in self.session.bridge.output_roots)
        )
        value = read_usd_cache(source, mesh_paths=self.mesh_paths)
        if any(mesh["distinct_point_samples"] < 2 for mesh in value["motion"].values()):
            # R03 negative 1: a current-frame export repeated over time is not a cache animation.
            raise ValueError("USD_CACHE_ANIMATION_STATIC")
        return CacheObservation(
            self.session,
            recording_id,
            stop_request_id,
            value['evidence_id'],
            tuple(value['time_samples_seconds']),
            tuple(value['topology_hashes']),
            value['cache_sha256'],
            value['recorded_frame_count'],
        )
