"""R6 concurrent dispatch acquisition; real files, scripted external controller."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from marvd_mcp.atomic import sha256_file
from scripts.closeout_release import release


def test_two_callers_dispatch_once_and_observe_same_immutable_intent(tmp_path):
    submission = tmp_path / 'submission.json'
    submission.write_text('{"evidence": []}', encoding='utf-8')
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    args = SimpleNamespace(
        submission=submission, evidence_root=evidence, output_root=tmp_path / 'out'
    )
    barrier, lock = Barrier(2), Lock()
    dispatched, observed, snapshots = [], [], []
    authorizations = [[], []]

    def durable(request):
        paths = list((args.output_root / 'release-intents').glob('*.json'))
        assert len(paths) == 1
        raw = paths[0].read_bytes()
        value = json.loads(raw)
        assert value['request'] == asdict(request)
        assert request.submission_sha256 == sha256_file(submission)
        assert request.evidence_root == str(evidence.resolve())
        snapshots.append(raw)

    class Controller:
        def dispatch_release(self, request):
            with lock:
                durable(request)  # Intent must exist BEFORE the first external effect.
                dispatched.append(request)
            return 'tracking-only-not-approval'

        def observe_release(self, request):
            with lock:
                durable(request)
                observed.append(request)
            return 'tracking-only-not-approval'

    controller = Controller()

    def caller(index):
        def authorize(port, request):
            assert port is controller
            first = not authorizations[index]
            authorizations[index].append(request)
            if first:
                # Both callers have read missing intent before either can create.
                # Product releases its read/creation lock before this callback.
                assert not list((args.output_root / 'release-intents').glob('*.json'))
                barrier.wait(timeout=5)
            # The losing caller must reauthorize the winner's stored request;
            # that second call must never wait on a barrier whose peer has left.
            return True

        return release(args, controller=controller, authorize_controller=authorize)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(caller, index) for index in range(2)]
        codes = [future.result(timeout=15) for future in futures]
    assert codes == [3, 3]
    assert len(dispatched) == len(observed) == 1
    assert observed[0] == dispatched[0]
    assert authorizations[0][0].request_id != authorizations[1][0].request_id
    assert sorted(map(len, authorizations)) == [1, 2]
    assert all(calls[-1] == dispatched[0] for calls in authorizations)
    intent = next((args.output_root / 'release-intents').glob('*.json'))
    assert snapshots[0] == snapshots[1] == intent.read_bytes()
    original = dispatched[0]
    # A subsequent observer must still use exactly the initial durable intent.
    assert (
        release(args, controller=controller, authorize_controller=lambda port, request: True) == 3
    )
    assert len(dispatched) == 1 and observed == [original, original]
    assert all(raw == snapshots[0] for raw in snapshots)
    assert intent.read_bytes() == snapshots[0]
    receipt = json.loads(
        (args.output_root / ('release-dispatch-' + original.request_id + '.json')).read_bytes()
    )
    assert receipt['goal_status'] == 'ACTIVE' and receipt['product_ready'] is False
