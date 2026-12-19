"""Allow running the CLI via `python -m xhs_apify`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
