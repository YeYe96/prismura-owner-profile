"""Public Prismura CLI: existing local owner-profile layer only."""

from __future__ import annotations

import argparse
import sys


def _build_parser() -> argparse.ArgumentParser:
    from prismura import __version__

    parser = argparse.ArgumentParser(
        prog="prismura",
        description="Prismura local-first owner profile runtime.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"prismura {__version__}",
    )

    sub = parser.add_subparsers(dest="command")

    analyze_p = sub.add_parser(
        "analyze",
        help="Run behavioral profiling from local AI tool data.",
    )
    analyze_p.add_argument(
        "--model",
        help="Model to use. Defaults to the profiler's provider-specific recommendation.",
    )
    analyze_p.add_argument(
        "--provider",
        help="Optional provider id from local Prismura settings.",
    )
    analyze_p.add_argument(
        "--output",
        "-o",
        help="Output path for the generated owner profile Markdown.",
    )
    analyze_p.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="Suppress progress output.",
    )
    analyze_p.add_argument(
        "--fresh",
        action="store_true",
        help="Start fresh, ignoring any saved checkpoint.",
    )

    sub.add_parser(
        "providers",
        help="List locally discovered LLM providers without printing secrets.",
    )

    serve_p = sub.add_parser(
        "serve",
        help="Start the local owner profile web UI.",
    )
    serve_p.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind. Default: 127.0.0.1.",
    )
    serve_p.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port to bind. Default: 8765.",
    )

    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()

    if args.command == "providers":
        from prismura.llm import scan_providers

        providers = scan_providers(force=True)
        if not providers:
            print("No LLM providers found.")
            return 0
        for provider in providers:
            marker = " *" if provider.get("is_default") else ""
            print(
                f"{provider['id']}{marker} | {provider['name']} | "
                f"{provider['api_type']} | {provider['model_id']}"
            )
        return 0

    if args.command == "serve":
        from prismura.web.app import create_app

        app = create_app()
        print(f"\n  Prismura owner profile UI -> http://{args.host}:{args.port}\n", file=sys.stderr)
        app.run(host=args.host, port=args.port)
        return 0

    if args.command == "analyze":
        from prismura.profiler.agent import run_profiler

        provider_config = None
        if args.provider:
            from prismura.llm import scan_providers

            providers = scan_providers()
            provider_config = next(
                (item for item in providers if item["id"] == args.provider),
                None,
            )
            if not provider_config:
                print(f"\n  Provider '{args.provider}' not found.\n", file=sys.stderr)
                return 1

        try:
            report = run_profiler(
                provider_config=provider_config,
                model=args.model,
                output_path=args.output,
                verbose=not args.quiet,
                resume=not args.fresh,
            )
            if not args.output:
                print(report)
            return 0
        except Exception as exc:
            print(f"\n  Profiler error: {exc}\n", file=sys.stderr)
            return 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
