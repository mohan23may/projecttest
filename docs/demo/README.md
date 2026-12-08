# Browser demo

`console-demo.html` is a click-through version of the console that runs in a browser. Training and evaluation scores
are simulated. The playground chat runs the real Qwen2.5-0.5B-Instruct in the browser, with transformers.js and
`lib/qwen.js`.

The chat needs these files next to the page. They are not in the repository because of their size:

| File | Where to get it |
|---|---|
| `lib/transformers.min.js`, `lib/ort-wasm-simd-threaded.jsep.mjs`, `lib/ort-wasm-simd-threaded.jsep.wasm` | `dist/` of `npm pack @huggingface/transformers@3.8.1` |
| `models/qwen/config.json`, `generation_config.json`, `tokenizer.json`, `tokenizer_config.json` | huggingface.co/onnx-community/Qwen2.5-0.5B-Instruct |
| `models/qwen/onnx/model_quantized.onnx.part00` … `part15` | that repository's `onnx/model_quantized.onnx` (512 MB), cut into 31 MB parts: `split -b 31M -d -a 2 model_quantized.onnx model_quantized.onnx.part` |

To try it, serve the folder (for example `python -m http.server`) and open `console-demo.html`. Without these files,
every screen works except the chat, which reports that the model could not load.

The complete app, with real fine-tuning, is `docs/RUN-LOCALLY.md`.
