"""Pinned local MiniLM encoder. Download explicitly with python -m app.embeddings."""
from functools import lru_cache
from hashlib import sha1, sha256
from pathlib import Path

REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
DIRECTORY = Path(__file__).resolve().parents[1] / ".models" / REVISION
FILES = {
    "tokenizer.json": "c17ed520ed8438736732a54957a69306b8822215",
    "onnx/model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
}


def download():
    import requests
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        url = f"https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/{REVISION}/{name}"
        path = DIRECTORY / Path(name).name
        if path.is_file():
            data = path.read_bytes()
        else:
            response = requests.get(url, timeout=90)
            response.raise_for_status()
            data = response.content
        # Hugging Face publishes a Git blob ID for the tokenizer and SHA256 for LFS.
        digest = (sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
                  if name == "tokenizer.json" else sha256(data).hexdigest())
        if digest != expected:
            raise ValueError(f"Integrity check failed for {name}")
        if not path.is_file():
            path.write_bytes(data)
        print("Verified", name, len(data))


@lru_cache(maxsize=1)
def encoder():
    from tokenizers import Tokenizer
    import onnxruntime as ort
    if not all((DIRECTORY / Path(f).name).is_file() for f in FILES):
        raise FileNotFoundError("Run python -m app.embeddings")
    try:
        tokenizer = Tokenizer.from_file(str(DIRECTORY / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=256)
        config = ort.SessionOptions()
        config.intra_op_num_threads = 2
        model = ort.InferenceSession(str(DIRECTORY / "model_quantized.onnx"), config,
                                     providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise RuntimeError("Could not load the local embedding model") from exc
    return tokenizer, model


@lru_cache(maxsize=512)
def encode(text):
    import numpy as np
    tokenizer, model = encoder()
    tokens = tokenizer.encode(text)
    inputs = {"input_ids": tokens.ids, "attention_mask": tokens.attention_mask,
              "token_type_ids": tokens.type_ids}
    features = {k.name: np.array([inputs[k.name]], dtype=np.int64) for k in model.get_inputs()}
    hidden = model.run(None, features)[0][0]
    vector = hidden[np.array(tokens.attention_mask, dtype=bool)].mean(axis=0)
    return (vector / np.linalg.norm(vector)).tolist()


if __name__ == "__main__":
    download()
    print("Embedding dimensions:", len(encode("portable power bank")))
