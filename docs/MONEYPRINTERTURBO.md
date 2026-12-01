# MoneyPrinterTurbo integration

Upstream: https://github.com/harry0703/MoneyPrinterTurbo

## Local configuration

The current upstream `config.example.toml` supports an OpenAI Codex device-code provider and a separate Codex image model selection. It also defaults `listen_host` to `0.0.0.0`. For a single-PC workflow, use the partial overlay at `config/moneyprinterturbo.local.example.toml` and merge the values into your existing `config.toml`; do not replace the full upstream config.

Keep `config.toml`, `storage/auth`, OAuth tokens, API keys and generated files out of Git. The overlay intentionally contains no credentials.

## Runtime data directory

Money-Geta honors the upstream `MPT_HOME` environment variable. When it is set, Money-Geta reads the active `config.toml` from that runtime directory and only registers generated MP4 files from its `storage/tasks` subtree. When it is not set, the source checkout directory is used as the runtime root. Keep the runtime directory outside Git.

## Text and image generation

- Authenticate the Codex provider through the supported device-code flow in the installed MoneyPrinterTurbo version.
- Choose a text model from the models actually offered by the installed version.
- Configure the separate Codex image model only if the selected model exposes the required image tool.
- Do not assume ChatGPT subscription access means API Platform credits, or that every Codex model supports image generation.
- Keep rendering, stock/media retrieval and TTS as separately configured subsystems. A working text provider does not prove the entire video pipeline works.

## Pexels fallback

If Pexels key issuance is unavailable, do not make Pexels a required dependency. Select an available source supported by the installed MoneyPrinterTurbo build, or use locally licensed media. Record source and rights for every asset.

## Network exposure

Use `127.0.0.1` for a local single-user installation. Only bind to `0.0.0.0` when LAN exposure is intentional and the API is protected. Never expose the service publicly without authentication and a security review.

## Narrating an approved script (default path)

`money-geta render` no longer lets MoneyPrinterTurbo write narration silently. Pass the hash-bound approved script:

```powershell
money-geta render --mpt-dir C:\MPT --campaign <projects>\<project>\campaigns\<campaign>\campaign.json `
  --script-id script-... --script-sha256 <sha256> --materials clip1.mp4 clip2.mp4 --voice es-AR-TomasNeural-Male
```

- The script must be registered and approved with `money-geta script-review` and unchanged since approval; the `narration` field is sent verbatim through `--video-script`, so MPT skips LLM script generation. With `--video-source local` MPT also skips LLM search terms, so this path needs no LLM credentials.
- `--bgm-type none` is always sent: bundled/random MPT music has no rights record in Money-Geta.
- Subtitles are requested with `--subtitle-enabled` (`--no-subtitles` disables them).
- `--allow-mpt-script --subject "..."` keeps the old behaviour (MPT's LLM writes an unreviewed script) and is recorded as `script_source: mpt_unreviewed`. It is blocked for profiles with `factual_claims_required` (News, Education).
- Edge TTS (the MPT default voice provider) is free but needs internet access to Microsoft's speech endpoint.
