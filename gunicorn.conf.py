# Allow Render health checks while Telegram requests perform CPU/network work.
# Use one worker so the in-memory conversation state remains shared.
worker_class = "gthread"
threads = 4
