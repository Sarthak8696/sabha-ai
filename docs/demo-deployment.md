# Deploy the Sabha AI workspace demo

Use a standalone Railway service for the workspace demo. Railway can supply the public HTTPS address immediately. A custom name can be attached to the same service later. Microphone capture in a public browser requires a secure origin. [Railway public networking](https://docs.railway.com/networking/public-networking) · [Browser microphone requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)

1. Deploy the GitHub branch that contains `sabha/demo.py` as one Python service. Set the build command to `python -m pip install -r requirements-web.txt` and the start command to the command below. Use Python 3.11 or a newer version verified in the release. [Railway start commands](https://docs.railway.com/deployments/start-command)
2. Attach a persistent volume at `/data`. Set `SABHA_DATA_DIR=/data` so runs and follow-ups survive a restart. Set `HF_HOME=/data/huggingface` to retain the Smart Turn model cache. Keep one replica for SQLite. [Railway volumes](https://docs.railway.com/volumes)
3. Set `SABHA_DEMO_VOICE=1`, a dedicated `SARVAM_API_KEY`, and `SABHA_DEMO_VOICE_DAILY_LIMIT=300` in the service environment. The daily limit counts reserved provider calls across all runs in UTC. A spoken question reserves two calls for transcription and reasoning. A typed question or playback reserves one call. The visual workflow remains usable if voice reaches the cap. The demo service needs no workspace database or admin credentials.
4. Generate the Railway domain and test in a fresh browser over HTTPS. Verify the dashboard is the entry point. Open **Ask Sabha AI**, ask a launch question, and confirm a voice reply. Use **Open demo room** to confirm the meeting loads. Close it, resolve staging access on the dashboard, then ask about Checkout again and open its citation. Restart the deployment and reopen the same run. [Railway domain settings](https://docs.railway.com/networking/domains/working-with-domains)

```sh
python -m uvicorn sabha.demo:app --host 0.0.0.0 --port "$PORT"
```

The public service should start `sabha.demo:app`. It uses the shared dashboard interface with isolated fictional data and no operator access. The private dashboard is served by `sabha.web:app` and uses its own database and admin access. The local demo can also run with voice disabled for a rehearsal without provider calls.
