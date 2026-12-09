// adapters/telemetry.py GPU_SPECS: the one catalogue of per-GPU facts (memory, power, DCGM model name) and the dense
// BF16 Tensor Core peak that model FLOPs utilisation is measured against (docs/MEASUREMENTS.md), with its source and
// whether it was checked against the vendor's own text. Fleet and fine-tuning both read it.
export type GpuSpec = { memory_gb: number; tdp_w: number; idle_w: number; model: string; bf16_dense_tflops: number | null;
  peak_source: string | null; peak_verified: boolean };

export const GPU_SPECS: Record<string, GpuSpec> = {
  H100: { memory_gb: 80, tdp_w: 700, idle_w: 75, model: "NVIDIA H100 80GB HBM3", bf16_dense_tflops: 989,
    peak_source: "NVIDIA H100 datasheet: SXM BF16 Tensor Core 1,979 TFLOPS with sparsity, 1/2 without", peak_verified: true },
  H200: { memory_gb: 141, tdp_w: 700, idle_w: 80, model: "NVIDIA H200", bf16_dense_tflops: 989,
    peak_source: "NVIDIA H200 datasheet: SXM BF16 Tensor Core 1,979 TFLOPS with sparsity, 1/2 without", peak_verified: true },
  B200: { memory_gb: 180, tdp_w: 1000, idle_w: 140, model: "NVIDIA B200", bf16_dense_tflops: 2250,
    peak_source: "NVIDIA HGX B200: 36 PFLOPS FP16/BF16 per 8 GPUs (sparsity not labelled); 2.25 PFLOPS dense "
      + "per GPU from Lenovo Press LP2226, not from NVIDIA's own text", peak_verified: false },
  L40S: { memory_gb: 48, tdp_w: 350, idle_w: 35, model: "NVIDIA L40S", bf16_dense_tflops: 181,
    peak_source: "NVIDIA L40S data sheet, 362 TFLOPS with sparsity (from memory)", peak_verified: false },
};
export const DEFAULT_SPEC: GpuSpec = { memory_gb: 80, tdp_w: 700, idle_w: 75, model: "NVIDIA GPU", bf16_dense_tflops: null, peak_source: null,
  peak_verified: false };
export const gpuSpec = (gpu: string): GpuSpec => GPU_SPECS[gpu] ?? DEFAULT_SPEC;
