import hashlib
from pathlib import Path
from urllib.request import urlopen
from time import sleep

FILES = {
    "model.onnx": (
        "Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78/onnx/model_quantized.onnx",
        "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"),
    "tokenizer.model": (
        "intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/sentencepiece.bpe.model",
        "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865"),
}

for name, (path, expected) in FILES.items():
    for attempt in range(3):
        try:
            digest = hashlib.sha256()
            with urlopen("https://huggingface.co/" + path, timeout=90) as response, open(name, "wb") as target:
                while chunk := response.read(1024 * 1024):
                    target.write(chunk)
                    digest.update(chunk)
            if digest.hexdigest() != expected:
                raise ValueError(f"Invalid digest for {name}")
            break
        except OSError:
            if attempt == 2:
                raise
            sleep(2)
