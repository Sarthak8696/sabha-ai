# Run the Sabha AI workspace demo

Download and extract the release archive, then run these commands inside the `sabha-ai` folder. Python 3.11 or newer is required.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-web.txt
python -m uvicorn sabha.demo:app --host 127.0.0.1 --port 8001
```

On Windows PowerShell, activate the environment with `.\.venv\Scripts\Activate.ps1` and run the same Python commands.

Open [the workspace dashboard](http://127.0.0.1:8001/admin). The demo opens with fictional tickets, blockers, and meeting notes. **Open demo room** opens the browser meeting. To see a dependency change, mark **Staging access** resolved, then check the Checkout ticket and the follow-up in the **Launch review** meeting record.

For typed and spoken questions, set `SARVAM_API_KEY` in the server environment, then start Uvicorn with `SABHA_DEMO_VOICE=1`. Open **Ask Sabha AI** and ask what changed in the Checkout rollout. See `docs/local-operations.md` and `docs/demo-deployment.md` in the archive for configuration and deployment.
