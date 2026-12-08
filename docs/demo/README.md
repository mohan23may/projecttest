# Browser demo

`console-demo.html` is a click-through version of the console that runs in a browser. Training and evaluation scores
are simulated. The playground chat runs the real Qwen2.5-0.5B-Instruct in the browser. It uses transformers.js 3.8.1,
which `lib/qwen.js` loads from the jsDelivr CDN.

## Files the chat needs

The three small configuration files sit next to the page as `models/qwen/config.json`, `generation_config.json` and
`tokenizer_config.json`. They come from huggingface.co/onnx-community/Qwen2.5-0.5B-Instruct.

The three large files are not in the repository. In the Playground, the viewer downloads them once and chooses all
three together:

| File | Size | Download |
|---|---|---|
| `model_quantized.onnx` | 512 MB | https://huggingface.co/onnx-community/Qwen2.5-0.5B-Instruct/resolve/main/onnx/model_quantized.onnx |
| `tokenizer.json` | 7 MB | https://huggingface.co/onnx-community/Qwen2.5-0.5B-Instruct/resolve/main/tokenizer.json |
| `ort-wasm-simd-threaded.jsep.wasm` | 21 MB | https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/ort-wasm-simd-threaded.jsep.wasm |

The runtime `.wasm` is chosen from disk rather than fetched because the artifact viewer's security policy allows a page
to import scripts from the CDN but not to fetch other files from it. Nothing is uploaded: the files are read in the
browser, and prompts and replies stay there.

## Serving it yourself

Serve the folder (for example `python -m http.server`) and open `console-demo.html`. Then choose the three files.
Alternatively, put the model next to the page as `models/qwen/onnx/model_quantized.onnx.part00` … `part15` (cut with
`split -b 31M -d -a 2 model_quantized.onnx model_quantized.onnx.part`) and `models/qwen/tokenizer.json`. Then press
"load it from the site". Outside the artifact viewer, the runtime loads from the CDN by itself.

Without the model, every screen works except the chat, which asks for the files.

The complete app, with real fine-tuning, is described in `docs/RUN-LOCALLY.md`.
