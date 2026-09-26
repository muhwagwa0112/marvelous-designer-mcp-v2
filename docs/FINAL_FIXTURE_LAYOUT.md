# Final fixture authority layout

New final seals use a task-owned broker directory below their execution-inputs root:

```
execution-inputs/
  bindings.json, domain-profiles.json, fixture-declaration.json, ...
  fixture-authority/                 # broker authority_root
    jobs.sqlite3, secret.bin, installation_policy.json, ...
    fixtures/<ref>/manifest.json     # broker-owned registration, not SDK output
    outputs/                        # only SDK artifact root
      fixtures/                     # prepared, hash-bound source assets
        cdwo-source/staging/        # registered source and future fixture outputs
```

Plugin state/keys, deployment records and bundle code remain under the separate private
deployment root. Neither that private tree nor the broker directory may be an output root.
The installer derives the layout from its trusted sealed-inputs location, compares the
entire declared layout exactly, refuses reparse paths/overlap, and verifies generated source
hashes against both the prepared files and the deterministic sealed-source generator.
Native prepare verifies the generated staging file set against those admitted hashes before
calling the real broker-owned registration API.

This resolves the contradiction without an external-staging exception: the staging directory
is now inside authority_root, while broker metadata is outside the SDK artifact root. Existing
record_owned_fixture, resolve_execution_policy and revalidate_policy_grant containment,
registered-manifest and actual-file-hash checks remain unchanged. A client still supplies only
an owned fixture reference, not an external root or a replacement authority declaration.

Prepare and seal fresh inputs and install a fresh candidate from the new source. Old seals
without this layout are refused; do not move a live broker, retarget live bindings, rewrite old
signed receipts or change a previous run's registration. New files created by the broker are
runtime state, not new sealed inputs. Capture the source/external-input manifest at preparation,
before starting that broker. This offline layout fix does not claim native fixture success.
For later packaging, copy the pinned sealed-input files and approved output artifacts; do not
recursively publish the live fixture-authority directory, which also owns broker keys/database.
