"""MailHub-Spam: MailHub's embedding model, on the CPU.

POST /embed {"texts": [...]} -> {"vectors": [[384 floats], ...]} (L2-normalised, multilingual-e5-small)
GET  /health -> {"ok": true, "device": "cpu", "model": ...}
Listens on 8794; publish it only on the Docker network (172.17.0.1).

Since 2026-12-06 it runs on the CPU (EMBED_THREADS threads): MailHub embeds only new mail, a few at a
time, and the GPU is kept for the household assistant (the `Assistant` container, which replaced the
on-demand Qwen3-4B that lived here), Plex/Tdarr and Sakura.
"""
import asyncio
import os

import torch
from aiohttp import web
from transformers import AutoModel, AutoTokenizer

MODEL = os.environ.get("MODEL", "intfloat/multilingual-e5-small")
torch.set_num_threads(int(os.environ.get("EMBED_THREADS", "2")))

tok = AutoTokenizer.from_pretrained(MODEL)
model = AutoModel.from_pretrained(MODEL).eval()
lock = asyncio.Lock()


@torch.inference_mode()
def embed(texts):
    out = []
    for i in range(0, len(texts), 16):
        batch = tok(texts[i:i + 16], max_length=512, padding=True, truncation=True, return_tensors="pt")
        h = model(**batch).last_hidden_state
        mask = batch["attention_mask"].unsqueeze(-1).to(h.dtype)
        v = (h * mask).sum(1) / mask.sum(1).clamp(min=1)
        v = torch.nn.functional.normalize(v.float(), dim=-1)
        out += v.tolist()
    return out


async def handle_embed(request):
    body = await request.json()
    texts = [str(t)[:6000] for t in body.get("texts", [])][:256]
    async with lock:
        vecs = await asyncio.to_thread(embed, texts)
    return web.json_response({"vectors": vecs})


async def handle_health(request):
    return web.json_response({"ok": True, "device": "cpu", "model": MODEL})


app = web.Application(client_max_size=8 * 1024 * 1024)
app.add_routes([web.post("/embed", handle_embed), web.get("/health", handle_health)])
print(f"MailHub-Spam ready on cpu with {MODEL}", flush=True)
web.run_app(app, host="0.0.0.0", port=8794, access_log=None)
