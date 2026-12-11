"""Inference optimiser (docs/INFERENCE-OPTIMISER.md): workload presets, KV-cache and sizing maths, engine flags,
quantisation recipes and the lm-eval gate, each value traced to a pinned source (facts/*.json), a paper, a benchmark
or a labelled platform choice. Stateless: nothing is stored except what apply creates through the deploy routes."""
from .routes import router  # noqa: F401  (mounted by products.register_all)
