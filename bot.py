"""Compatibility entrypoint for the hotel concierge bot runtime."""

from ai_hotel_concierge.runtime import bot, run_bot

__all__ = ["bot", "run_bot"]


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
