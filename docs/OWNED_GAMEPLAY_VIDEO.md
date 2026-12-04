# Owned gameplay video intake

This feature provides a local-only intake path for video files already on the operator's computer. It copies the source into the selected campaign library; it never moves or deletes the source.

## Supported files

MP4, MOV, M4V, MKV, WebM and AVI. Imports are limited to 20 GiB per file. The importer hashes the complete file with SHA-256 and stores it under a content-addressed path in media_assets/owned_video/. Re-importing identical bytes is idempotent.

## CLI

```powershell
money-geta owned-video import --project gta-vi --campaign launch --file ".\captures\gameplay.mp4" --rights-basis self_recorded --rights-evidence "Grabación propia realizada por el operador" --reviewer "Operator" --confirm-rights
money-geta owned-video list --project gta-vi --campaign launch
money-geta owned-video verify --project gta-vi --campaign launch
money-geta owned-video probe --project gta-vi --campaign launch
```

For third-party material, use licensed or permission_granted and describe the evidence. The confirmation and evidence are operator attestations, not legal certification. Do not import material unless you have the right to use it.

## Safety boundaries

- The source is copied, never moved, deleted or overwritten.
- Import requires explicit --confirm-rights and a declared rights basis.
- The append-only owned_video_ledger.jsonl records SHA-256, original filename, evidence, reviewer, attribution and timestamp.
- Repeated imports of the same bytes do not create duplicate records.
- Symlinks, unsupported extensions, empty files and files above 20 GiB are rejected.
- verify checks the stored bytes against the recorded hash.
- probe runs local FFprobe against integrity-verified imports and requires a decodable video stream, positive duration, codec and dimensions. It reports metadata but does not change the rights ledger.
- probe requires FFprobe on PATH. A missing FFprobe executable, corrupt file, or invalid video stream is reported as BLOCKED.
- Imported videos are catalogued but are NOT yet usable for rendering. Timeline selection, frame/scene extraction, QC and render integration are a separate follow-up; the current code intentionally reports usable_for_render: false.
- No network access, external provider, API key, paid service or publishing action is used.
