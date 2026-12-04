"""Allow ``python -m pipewire_default_plus_speaker``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
