# GRIDMIND Bridge — Cloud Docker Bundle

Minimal headless runtime for the real GRIDMIND M1–M5 Python/ONNX engine. The container exposes the gridmind HTTP API on `PORT` (default `7860`), binds `0.0.0.0`, runs as non-root `appuser`, and serves the 3D playground plus `GET /healthz`.

## Local Docker smoke test

Run from the repository root:

```bash
docker build -f deploy/gridmind-bridge/Dockerfile -t gridmind-bridge .
docker run --rm -p 7860:7860 -e PORT=7860 gridmind-bridge
curl http://127.0.0.1:7860/healthz
```

## Hugging Face Spaces (Docker, free 16 GB RAM / 2 vCPU)

1. Create a new Space with **SDK: Docker** and the free **CPU basic** hardware (`2 vCPU`, `16 GB RAM`).
2. Push this repository to the Space and copy the bundle Dockerfile to the Space repository root so Hugging Face builds it with the repo root as context:
   ```bash
   cp deploy/gridmind-bridge/Dockerfile ./Dockerfile
   ```
3. Commit and push. Hugging Face injects `PORT=7860`; the container binds `0.0.0.0:${PORT}` and health-checks `/healthz`.
4. Open the Space URL, e.g. `https://<owner>-<space>.hf.space`. Free Spaces sleep when idle; the first request can take 30–60 s to wake. The playground shows `WAKING...` during the 15 s cloud health probe.

## Render Web Service (Docker)

1. Create a new **Web Service** from this repository with **Runtime: Docker**.
2. Set **Dockerfile Path** to `deploy/gridmind-bridge/Dockerfile`, leave the root directory at the repo root, and set **Health Check Path** to `/healthz`.
3. Render injects `PORT` automatically; the container binds `0.0.0.0:${PORT}`. Free instances sleep after idle and show `WAKING...` on cold start.
4. Use the Render URL, e.g. `https://<service>.onrender.com`.

## cloudflared quick tunnel

Run the bridge locally and expose it through a temporary Cloudflare tunnel:

```bash
.venv/bin/python scripts/playground_gridmind_bridge.py --port 8765
cloudflared tunnel --url http://127.0.0.1:8765
```

Copy the generated `https://<random>.trycloudflare.com` URL, then open the playground with `?bridge=https://<random>.trycloudflare.com` or paste it into the offline popover and press **Connect**. Quick-tunnel URLs are ephemeral and change on restart.

## Wiring the cloud URL into the playground

Edit `website/playground/gridmind_client.js`:

```js
const CLOUD_BRIDGE_URL = "https://your-space.hf.space";
```

Leave `CLOUD_BRIDGE_URL = ""` to disable cloud fallback. You can also set it at runtime from the browser console with `window.GRIDMIND_BRIDGE.setCloudUrl(url)`. Discovery is local-first (`http://127.0.0.1:8765`, fast 900 ms probe) then cloud fallback with the 15 s waking probe. A `?bridge=<url>` query parameter overrides discovery for the tab and is remembered in `sessionStorage`; a URL entered in the offline popover is saved in `localStorage`.
