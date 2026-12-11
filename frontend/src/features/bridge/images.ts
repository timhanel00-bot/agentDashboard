/** The image presets of every form and of the Compute view's shelf. */

/** Images with apt, which computeMCP needs; each brings its vendor's compiler. */
export const IMAGES = [
  { value: 'ubuntu:24.04', label: 'Ubuntu 24.04 (plain)', gpu: '', short: 'Ubuntu' },
  { value: 'nvidia/cuda:13.5.1-devel-ubuntu24.04', label: 'NVIDIA CUDA 13.5.1', gpu: 'nvidia', short: 'CUDA' },
  { value: 'rocm/dev-ubuntu-24.04:7.2.4-complete', label: 'AMD ROCm 7.2.4', gpu: 'amd', short: 'ROCm' },
  { value: 'intel/oneapi-basekit:2025.3.2-0-devel-ubuntu24.04', label: 'Intel oneAPI 2025.3.2', gpu: 'intel', short: 'oneAPI' },
  { value: '', label: 'Other image…', gpu: '', short: 'Custom' },
];
