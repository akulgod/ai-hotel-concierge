"""
Minimal FastAPI app for the hotel concierge prototype.

For Daily.co WebRTC: run the voice agent with `uv run bot.py` and open the URL it prints
(e.g. http://localhost:7860/client).

This server can later be extended for Plivo (GET / for Answer XML, WebSocket /ws for stream).
"""

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

app = FastAPI(
    title="Hotel Concierge Voice Agent",
    description="Prototype AI voice concierge using Sarvam STT/TTS, OpenAI LLM, and Daily.co",
)


@app.get("/", response_class=HTMLResponse)
async def root():
    """Instructions to run the voice agent."""
    return """
    <!DOCTYPE html>
    <html>
    <head><title>Hotel Concierge Voice Agent</title></head>
    <body>
    <h1>Hotel Concierge Voice Agent</h1>
    <p>To talk to the concierge, run the voice agent and open the client URL:</p>
    <pre>uv run bot.py</pre>
    <p>Then open the URL shown (e.g. <code>http://localhost:7860/client</code>)
    in your browser and click Connect.</p>
    <p>Requires <code>SARVAM_API_KEY</code> and <code>OPENAI_API_KEY</code>
    in <code>.env</code>.</p>
    </body>
    </html>
    """
