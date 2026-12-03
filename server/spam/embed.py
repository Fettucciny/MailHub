"""MailHub-Spam: text embeddings on the GPU for MailHub's spam filter.

POST /embed {"texts": [...]} -> {"vectors": [[384 floats], ...]} (L2-normalised, multilingual-e5-small)
GET  /health -> {"ok": true, "device": "cuda"}
Listens on 8794; publish it only on the Docker network (172.17.0.1).
"""
import asyncio
import os

import torch
from aiohttp import web
from transformers import AutoModel, AutoTokenizer

MODEL = os.environ.get("MODEL", "intfloat/multilingual-e5-small")
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

tok = AutoTokenizer.from_pretrained(MODEL)
model = AutoModel.from_pretrained(MODEL)
if DEVICE == "cuda":
    model = model.half()
model = model.to(DEVICE).eval()
lock = asyncio.Lock()


@torch.inference_mode()
def embed(texts):
    out = []
    for i in range(0, len(texts), 32):
        batch = tok(texts[i:i + 32], max_length=512, padding=True, truncation=True, return_tensors="pt").to(DEVICE)
        h = model(**batch).last_hidden_state
        mask = batch["attention_mask"].unsqueeze(-1).to(h.dtype)
        v = (h * mask).sum(1) / mask.sum(1).clamp(min=1)
        v = torch.nn.functional.normalize(v.float(), dim=-1)
        out += v.cpu().tolist()
    return out


async def handle_embed(request):
    body = await request.json()
    texts = [str(t)[:6000] for t in body.get("texts", [])][:256]
    async with lock:
        vecs = await asyncio.to_thread(embed, texts)
    return web.json_response({"vectors": vecs})


async def handle_health(request):
    return web.json_response({"ok": True, "device": DEVICE, "model": MODEL})


app = web.Application(client_max_size=8 * 1024 * 1024)
app.add_routes([web.post("/embed", handle_embed), web.get("/health", handle_health)])
print(f"MailHub-Spam ready on {DEVICE} with {MODEL}", flush=True)
web.run_app(app, host="0.0.0.0", port=8794, access_log=None)
