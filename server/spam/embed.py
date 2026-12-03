"""MailHub-Spam: MailHub's models on the GPU.

POST /embed {"texts": [...]} -> {"vectors": [[384 floats], ...]} (L2-normalised, multilingual-e5-small; always loaded)
POST /generate {"messages": [{"role", "content"}], "max_new_tokens": 600}
     -> {"text": "...", "load_s": 0.0, "gen_s": 1.2}
     A small instruction model (LLM_MODEL, 4-bit) for reading meetings and reservations out of mail.
     Loaded on the first request, unloaded after LLM_IDLE_S without use. Refuses with 503 when the GPU
     has less than LLM_MIN_FREE_MB free (Plex, Tdarr, Ollama come first); MailHub retries later.
GET  /health -> {"ok": true, "device": "cuda", "llm": "unloaded|downloading|loaded"}
Listens on 8794; publish it only on the Docker network (172.17.0.1).
"""
import asyncio
import gc
import os
import threading
import time

import torch
from aiohttp import web
from transformers import AutoModel, AutoTokenizer

MODEL = os.environ.get("MODEL", "intfloat/multilingual-e5-small")
LLM_MODEL = os.environ.get("LLM_MODEL", "Qwen/Qwen3-4B-Instruct-2507")
LLM_DIR = os.environ.get("LLM_DIR", "/llm")
LLM_IDLE_S = int(os.environ.get("LLM_IDLE_S", "300"))
LLM_MIN_FREE_MB = int(os.environ.get("LLM_MIN_FREE_MB", "3500"))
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


# ---------------------------------------------------------------- the on-demand text model
class LLM:
    def __init__(self):
        self.model = None
        self.tok = None
        self.last_used = 0.0
        self.state = "unloaded"
        self.path = None
        self.lock = threading.Lock()

    def download(self) -> None:
        """Fetch the weights once into LLM_DIR (in the background at start, so the first request is quick)."""
        from huggingface_hub import snapshot_download
        try:
            self.state = "downloading"
            self.path = snapshot_download(LLM_MODEL, cache_dir=LLM_DIR,
                                          allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model", "*.jinja"])
            print(f"text model ready on disk: {LLM_MODEL}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"text model download failed: {e}", flush=True)
        finally:
            if self.state == "downloading":
                self.state = "unloaded"

    def _load(self) -> float:
        from transformers import AutoModelForCausalLM, BitsAndBytesConfig
        if self.path is None:
            raise RuntimeError("the text model is still downloading")
        free = torch.cuda.mem_get_info()[0] // (1024 * 1024)
        if free < LLM_MIN_FREE_MB:
            raise MemoryError(f"only {free} MB of GPU memory free")
        t = time.time()
        self.tok = AutoTokenizer.from_pretrained(self.path)
        q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.float16,
                               bnb_4bit_use_double_quant=True)
        self.model = AutoModelForCausalLM.from_pretrained(self.path, quantization_config=q, device_map={"": 0},
                                                          torch_dtype=torch.float16).eval()
        self.state = "loaded"
        took = time.time() - t
        print(f"text model loaded in {took:.0f}s ({torch.cuda.memory_allocated() // 2**20} MB on the GPU)", flush=True)
        return took

    def unload(self) -> None:
        with self.lock:
            if self.model is None:
                return
            self.model = None
            self.tok = None
            gc.collect()
            torch.cuda.empty_cache()
            self.state = "unloaded"
            print("text model unloaded (idle)", flush=True)

    @torch.inference_mode()
    def generate(self, messages, max_new_tokens: int) -> dict:
        with self.lock:
            load_s = 0.0
            if self.model is None:
                load_s = self._load()
            self.last_used = time.time()
            prompt = self.tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            ids = self.tok(prompt, return_tensors="pt", truncation=True, max_length=6000).to(0)
            t = time.time()
            out = self.model.generate(**ids, max_new_tokens=max_new_tokens, do_sample=False,
                                      pad_token_id=self.tok.eos_token_id)
            text = self.tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)
            self.last_used = time.time()
            return {"text": text, "load_s": round(load_s, 1), "gen_s": round(time.time() - t, 1)}

    def idle_loop(self) -> None:
        while True:
            time.sleep(30)
            if self.model is not None and time.time() - self.last_used > LLM_IDLE_S:
                self.unload()


llm = LLM()


async def handle_embed(request):
    body = await request.json()
    texts = [str(t)[:6000] for t in body.get("texts", [])][:256]
    async with lock:
        vecs = await asyncio.to_thread(embed, texts)
    return web.json_response({"vectors": vecs})


async def handle_generate(request):
    if DEVICE != "cuda":
        return web.json_response({"error": "no GPU"}, status=503)
    body = await request.json()
    messages = [{"role": str(m.get("role")), "content": str(m.get("content"))[:24000]}
                for m in body.get("messages", [])][:8]
    try:
        res = await asyncio.to_thread(llm.generate, messages, min(int(body.get("max_new_tokens", 600)), 1500))
    except (MemoryError, RuntimeError) as e:  # torch.cuda.OutOfMemoryError is a RuntimeError
        if isinstance(e, torch.cuda.OutOfMemoryError):
            await asyncio.to_thread(llm.unload)
        return web.json_response({"error": f"text model unavailable: {e}"}, status=503)
    except Exception as e:  # noqa: BLE001
        print(f"text model failed: {type(e).__name__}: {e}", flush=True)
        await asyncio.to_thread(llm.unload)
        return web.json_response({"error": f"text model failed: {type(e).__name__}"}, status=500)
    return web.json_response(res)


async def handle_health(request):
    return web.json_response({"ok": True, "device": DEVICE, "model": MODEL, "llm": llm.state, "llm_model": LLM_MODEL})


threading.Thread(target=llm.download, daemon=True).start()
threading.Thread(target=llm.idle_loop, daemon=True).start()
app = web.Application(client_max_size=8 * 1024 * 1024)
app.add_routes([web.post("/embed", handle_embed), web.post("/generate", handle_generate),
                web.get("/health", handle_health)])
print(f"MailHub-Spam ready on {DEVICE} with {MODEL}", flush=True)
web.run_app(app, host="0.0.0.0", port=8794, access_log=None)
