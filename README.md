# Prismura

Prismura is a local-first owner profile runtime for AI-native builders.

It runs Prismura's existing local behavioral profiling layer against AI tool history from Claude Code, OpenClaw, Codex CLI, and user-configured local data sources.

Raw AI-tool history stays on your machine by default. The generated owner profile is written locally under `~/.prismura/profiles/`. This public repository does not include Prismura's hosted network or commercial service layer.

## Install

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

## Check Providers

```bash
python -m prismura providers
```

## Generate Your Local Owner Profile

Configure an LLM provider with one of these:

```bash
export ANTHROPIC_API_KEY="..."
# or
export OPENAI_API_KEY="..."
```

Then run:

```bash
python -m prismura analyze --output self.md
```

If you omit `--output`, Prismura prints the profile and also stores it in `~/.prismura/profiles/self.md`.

## View the Profile

Start the local profile UI:

```bash
python -m prismura serve
```

Then open:

- `http://127.0.0.1:8765/profiles` for the owner profile
- `http://127.0.0.1:8765/match` for local quick matching
- `http://127.0.0.1:8765/reports` for saved quick-match reports

## Privacy Boundary

- Reads only local AI tool history for selected sources.
- Does not upload raw history to a Prismura server.
- Sends selected local evidence to the LLM provider you configure.
- Generates local files under `~/.prismura/`.
- Does not include hosted network services or automatic social matching.
- Quick matching runs locally and saves reports under `~/.prismura/reports/`.

## Public/Open-Core Boundary

This public runtime contains:

- platform discovery for local AI tool data
- agentic local behavioral profiling
- local owner profile report generation
- local LLM provider discovery
- local quick matching from uploaded target material
- local report viewing

It does not contain private hosted-service code, private internal specs, or commercial operating material.

See `docs/public-boundary.md`.

## License

Apache License 2.0. See `LICENSE`.
